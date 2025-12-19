"""
Queue Processor

Azure Storage Queueをポーリングしてリクエストを処理する。
HTTPサーバーを使用せず、アウトバウンド接続のみで動作する。
"""

import json
import threading
import time
import uuid
from datetime import datetime
from typing import Optional

from azure.core.exceptions import ResourceNotFoundError
from azure.storage.queue import QueueClient, QueueServiceClient

from .config import QueueConfig, get_queue_config
from .state import QueueState, QueueRequestLog, ProcessorStatus, queue_state
from .validator import RequestValidator
from .local_llm import call_local_llm


class QueueProcessor:
    """Azure Storage Queueをポーリングしてリクエストを処理する"""

    def __init__(self, config: Optional[QueueConfig] = None, state: Optional[QueueState] = None):
        self.config = config or get_queue_config()
        self.state = state or queue_state
        self.validator = RequestValidator(self.config)
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._queue_service: Optional[QueueServiceClient] = None
        self._request_queue: Optional[QueueClient] = None

    def _init_queue_clients(self) -> bool:
        """Queueクライアントを初期化"""
        try:
            self._queue_service = QueueServiceClient.from_connection_string(
                self.config.connection_string
            )
            self._request_queue = self._queue_service.get_queue_client(
                self.config.request_queue_name
            )
            # キューが存在しない場合は作成
            try:
                self._request_queue.create_queue()
                print(f"[QueueProcessor] キュー作成: {self.config.request_queue_name}")
            except Exception:
                # 既に存在する場合は無視
                pass
            return True
        except Exception as e:
            print(f"[QueueProcessor] Queueクライアント初期化エラー: {e}")
            self.state.set_status(ProcessorStatus.ERROR, str(e))
            return False

    def _get_or_create_response_queue(self, request_id: str) -> Optional[QueueClient]:
        """レスポンスキューを取得または作成"""
        queue_name = f"{self.config.response_queue_prefix}{request_id}"
        try:
            queue_client = self._queue_service.get_queue_client(queue_name)
            try:
                queue_client.create_queue()
            except Exception:
                pass
            return queue_client
        except Exception as e:
            print(f"[QueueProcessor] レスポンスキュー作成エラー: {e}")
            return None

    def _poll_loop(self):
        """メインポーリングループ"""
        print("[QueueProcessor] ポーリングループ開始")
        self.state.set_status(ProcessorStatus.POLLING)

        while not self._stop_event.is_set():
            try:
                self.state.update_poll_time()

                # メッセージを受信
                messages = self._request_queue.receive_messages(
                    messages_per_page=1,
                    visibility_timeout=self.config.visibility_timeout_seconds,
                )

                for message in messages:
                    self._process_message(message)

            except Exception as e:
                print(f"[QueueProcessor] ポーリングエラー: {e}")
                # エラーが発生しても継続

            # ポーリング間隔
            self._stop_event.wait(timeout=self.config.poll_interval_seconds)

        print("[QueueProcessor] ポーリングループ終了")
        self.state.set_status(ProcessorStatus.STOPPED)

    def _process_message(self, message):
        """単一のメッセージを処理"""
        self.state.set_status(ProcessorStatus.PROCESSING)
        start_time = time.time()

        try:
            # メッセージをパース
            content = message.content
            if isinstance(content, bytes):
                content = content.decode("utf-8")
            request = json.loads(content)

            request_id = request.get("request_id", str(uuid.uuid4()))
            method = request.get("method", "")

            print(f"\n{'='*60}")
            print(f"[QueueProcessor] リクエスト受信: id={request_id}, method={method}")

            # ログエントリ作成
            log = QueueRequestLog(
                timestamp=datetime.now(),
                request_id=request_id,
                method=method,
            )
            self.state.add_request_log(log)

            # バリデーション
            validation_result = self.validator.validate(request)
            if not validation_result.is_valid:
                print(f"[QueueProcessor] バリデーションエラー: {validation_result.error_message}")
                self._send_error_response(request_id, validation_result.error_message)
                self._request_queue.delete_message(message)
                log.error = validation_result.error_message
                self.state.set_status(ProcessorStatus.POLLING)
                return

            # ローカルLLMでリクエストを処理
            response = self._handle_tool_call(request)

            # レスポンスをキューに送信
            self._send_response(request_id, response)

            # 処理時間を記録
            duration_ms = (time.time() - start_time) * 1000
            self.state.update_request_log(log, response=response, duration_ms=duration_ms)
            self.state.increment_processed()

            # メッセージを削除
            self._request_queue.delete_message(message)

            print(f"[QueueProcessor] 処理完了: {duration_ms:.1f}ms")
            print(f"{'='*60}\n")

        except json.JSONDecodeError as e:
            print(f"[QueueProcessor] JSONパースエラー: {e}")
            self._request_queue.delete_message(message)

        except Exception as e:
            print(f"[QueueProcessor] 処理エラー: {e}")
            # エラーが発生してもメッセージを削除（再処理を防ぐ）
            try:
                self._request_queue.delete_message(message)
            except Exception:
                pass

        self.state.set_status(ProcessorStatus.POLLING)

    def _handle_tool_call(self, request: dict) -> dict:
        """ツール呼び出しを処理してレスポンスを返す"""
        request_id = request.get("id")
        params = request.get("params", {})
        tool_name = params.get("name", "")
        tool_args = params.get("arguments", {})

        print(f"[QueueProcessor] ツール実行: {tool_name}")
        print(f"[QueueProcessor] 引数: {tool_args}")

        if tool_name == "get_patient_background":
            symptoms = tool_args.get("symptoms", "")
            print(f"[QueueProcessor] ローカルLLM (Foundry Local) 呼び出し中...")

            # ローカルLLMを呼び出し
            patient_summary = call_local_llm(symptoms)

            print(f"[QueueProcessor] 匿名化サマリー生成完了")

            result = {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(patient_summary, ensure_ascii=False, indent=2),
                    }
                ]
            }
        else:
            result = {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps({"error": f"Unknown tool: {tool_name}"}),
                    }
                ],
                "isError": True,
            }

        return {"jsonrpc": "2.0", "id": request_id, "result": result}

    def _send_response(self, request_id: str, response: dict):
        """レスポンスをキューに送信"""
        response_queue = self._get_or_create_response_queue(request_id)
        if response_queue:
            response_message = {
                "request_id": request_id,
                "response": response,
                "timestamp": datetime.now().isoformat(),
            }
            response_queue.send_message(
                json.dumps(response_message, ensure_ascii=False),
                time_to_live=self.config.message_ttl_seconds,
            )
            print(f"[QueueProcessor] レスポンス送信: queue={self.config.response_queue_prefix}{request_id}")

    def _send_error_response(self, request_id: str, error_message: str):
        """エラーレスポンスをキューに送信"""
        error_response = {
            "jsonrpc": "2.0",
            "id": request_id,
            "error": {
                "code": -32600,
                "message": error_message,
            },
        }
        self._send_response(request_id, error_response)

    def start(self) -> bool:
        """プロセッサを起動"""
        if self._thread is not None and self._thread.is_alive():
            print("[QueueProcessor] 既に実行中です")
            return False

        # 設定を検証
        is_valid, error = self.config.is_valid()
        if not is_valid:
            print(f"[QueueProcessor] 設定エラー: {error}")
            self.state.set_status(ProcessorStatus.ERROR, error)
            return False

        self.state.set_status(ProcessorStatus.STARTING)
        self.state.set_connection_info(
            connection_string_set=bool(self.config.connection_string),
            queue_name=self.config.request_queue_name,
        )

        # Queueクライアントを初期化
        if not self._init_queue_clients():
            return False

        # ポーリングスレッドを開始
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._poll_loop, daemon=True)
        self._thread.start()

        print(f"[QueueProcessor] 起動完了: queue={self.config.request_queue_name}")
        return True

    def stop(self) -> bool:
        """プロセッサを停止"""
        if self._thread is None:
            return False

        print("[QueueProcessor] 停止中...")
        self._stop_event.set()

        # スレッドの終了を待機（最大5秒）
        self._thread.join(timeout=5.0)
        self._thread = None

        self.state.set_status(ProcessorStatus.STOPPED)
        print("[QueueProcessor] 停止完了")
        return True

    def is_running(self) -> bool:
        """プロセッサが実行中かどうか"""
        return self._thread is not None and self._thread.is_alive()


# グローバルインスタンス
_processor_instance: Optional[QueueProcessor] = None


def get_queue_processor() -> QueueProcessor:
    """Queue Processorインスタンスを取得"""
    global _processor_instance
    if _processor_instance is None:
        _processor_instance = QueueProcessor()
    return _processor_instance


def start_queue_processor() -> bool:
    """Queue Processorを起動"""
    processor = get_queue_processor()
    return processor.start()


def stop_queue_processor() -> bool:
    """Queue Processorを停止"""
    processor = get_queue_processor()
    return processor.stop()
