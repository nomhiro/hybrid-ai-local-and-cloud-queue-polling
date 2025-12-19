"""
Queue Processor 状態管理モジュール

Queue Processorの起動状態、リクエスト履歴を管理し、
Streamlit UIへのリアルタイム表示をサポートする。
"""

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Callable, Optional
import threading


class ProcessorStatus(Enum):
    """Queue Processorの状態"""
    STOPPED = "stopped"
    STARTING = "starting"
    POLLING = "polling"
    PROCESSING = "processing"
    ERROR = "error"


@dataclass
class QueueRequestLog:
    """Queueリクエストのログエントリ"""
    timestamp: datetime
    request_id: str
    method: str  # "initialize", "tools/list", "tools/call"
    tool_name: Optional[str] = None
    tool_arguments: Optional[dict] = None
    response: Optional[Any] = None
    error: Optional[str] = None
    llm_input: Optional[str] = None
    llm_output: Optional[str] = None
    duration_ms: Optional[float] = None
    queue_wait_ms: Optional[float] = None  # キュー待機時間


@dataclass
class QueueState:
    """Queue Processorの状態を管理するクラス"""

    status: ProcessorStatus = ProcessorStatus.STOPPED
    connection_string_set: bool = False
    request_queue_name: str = ""
    error_message: str = ""
    messages_processed: int = 0
    last_poll_time: Optional[datetime] = None
    request_logs: list[QueueRequestLog] = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _on_update_callback: Optional[Callable[["QueueState"], None]] = field(default=None, repr=False)

    def set_callback(self, callback: Callable[["QueueState"], None]) -> None:
        """状態更新時に呼び出されるコールバックを設定"""
        self._on_update_callback = callback

    def _notify_update(self) -> None:
        """状態更新を通知"""
        if self._on_update_callback:
            self._on_update_callback(self)

    def set_status(self, status: ProcessorStatus, error_message: str = "") -> None:
        """プロセッサ状態を更新"""
        with self._lock:
            self.status = status
            self.error_message = error_message
        self._notify_update()

    def set_connection_info(self, connection_string_set: bool, queue_name: str) -> None:
        """接続情報を設定"""
        with self._lock:
            self.connection_string_set = connection_string_set
            self.request_queue_name = queue_name
        self._notify_update()

    def update_poll_time(self) -> None:
        """最終ポーリング時間を更新"""
        with self._lock:
            self.last_poll_time = datetime.now()

    def increment_processed(self) -> None:
        """処理済みメッセージ数をインクリメント"""
        with self._lock:
            self.messages_processed += 1
        self._notify_update()

    def add_request_log(self, log: QueueRequestLog) -> None:
        """リクエストログを追加"""
        print(f"[QueueState] ログ追加: request_id={log.request_id}, method={log.method}")
        with self._lock:
            self.request_logs.append(log)
            print(f"[QueueState] 現在のログ数: {len(self.request_logs)}")
            # 最大100件まで保持
            if len(self.request_logs) > 100:
                self.request_logs = self.request_logs[-100:]
        self._notify_update()

    def update_request_log(
        self,
        log: QueueRequestLog,
        response: Any = None,
        error: str = None,
        llm_input: str = None,
        llm_output: str = None,
        duration_ms: float = None,
    ) -> None:
        """既存のリクエストログを更新"""
        with self._lock:
            if response is not None:
                log.response = response
            if error is not None:
                log.error = error
            if llm_input is not None:
                log.llm_input = llm_input
            if llm_output is not None:
                log.llm_output = llm_output
            if duration_ms is not None:
                log.duration_ms = duration_ms
        self._notify_update()

    def clear_logs(self) -> None:
        """リクエストログをクリア"""
        with self._lock:
            self.request_logs.clear()
        self._notify_update()

    def get_recent_logs(self, count: int = 10) -> list[QueueRequestLog]:
        """最新のログを取得"""
        with self._lock:
            return list(self.request_logs[-count:])

    def is_running(self) -> bool:
        """プロセッサが実行中かどうか"""
        return self.status in (ProcessorStatus.POLLING, ProcessorStatus.PROCESSING)

    def get_status_display(self) -> str:
        """表示用ステータス文字列を取得"""
        status_map = {
            ProcessorStatus.STOPPED: "停止中",
            ProcessorStatus.STARTING: "起動中...",
            ProcessorStatus.POLLING: "待機中 (ポーリング)",
            ProcessorStatus.PROCESSING: "処理中",
            ProcessorStatus.ERROR: "エラー",
        }
        return status_map.get(self.status, "不明")


# グローバルインスタンス
queue_state = QueueState()
