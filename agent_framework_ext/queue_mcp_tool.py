"""
Queue-Based MCP Tool

Azure Storage Queueを使用してMCPリクエストを送受信するツール。
MCPStreamableHTTPToolの代替として使用する。
"""

import asyncio
import json
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Optional

from azure.core.exceptions import ResourceNotFoundError
from azure.storage.queue import QueueClient, QueueServiceClient


@dataclass
class QueueMCPToolConfig:
    """Queue MCP Tool設定"""
    connection_string: str
    request_queue_name: str = "mcp-requests"
    response_queue_prefix: str = "mcp-response-"
    timeout_seconds: int = 300  # 5分
    poll_interval_seconds: float = 0.5
    message_ttl_seconds: int = 300


class QueueBasedMCPTool:
    """
    Azure Storage Queueを使用したMCPツール

    MCPStreamableHTTPToolと同じインターフェースを提供し、
    HTTPの代わりにAzure Storage Queueを使用する。
    """

    def __init__(
        self,
        name: str,
        connection_string: str,
        request_queue_name: str = "mcp-requests",
        response_queue_prefix: str = "mcp-response-",
        timeout: int = 300,
    ):
        """
        Args:
            name: ツール名
            connection_string: Azure Storage接続文字列
            request_queue_name: リクエストキュー名
            response_queue_prefix: レスポンスキュープレフィックス
            timeout: タイムアウト秒数
        """
        self.name = name
        self.connection_string = connection_string
        self.request_queue_name = request_queue_name
        self.response_queue_prefix = response_queue_prefix
        self.timeout = timeout
        self._queue_service: Optional[QueueServiceClient] = None
        self._request_queue: Optional[QueueClient] = None
        self._initialized = False
        self._tools_cache: Optional[list] = None

    def _init_queue_clients(self):
        """Queueクライアントを初期化"""
        if self._initialized:
            return

        self._queue_service = QueueServiceClient.from_connection_string(
            self.connection_string
        )
        self._request_queue = self._queue_service.get_queue_client(
            self.request_queue_name
        )
        # キューが存在しない場合は作成
        try:
            self._request_queue.create_queue()
        except Exception:
            pass
        self._initialized = True

    def _get_response_queue(self, request_id: str) -> QueueClient:
        """レスポンスキューを取得"""
        queue_name = f"{self.response_queue_prefix}{request_id}"
        queue_client = self._queue_service.get_queue_client(queue_name)
        try:
            queue_client.create_queue()
        except Exception:
            pass
        return queue_client

    def _delete_response_queue(self, request_id: str):
        """レスポンスキューを削除（クリーンアップ）"""
        queue_name = f"{self.response_queue_prefix}{request_id}"
        try:
            queue_client = self._queue_service.get_queue_client(queue_name)
            queue_client.delete_queue()
        except Exception:
            pass

    async def _send_request_and_wait(self, request: dict) -> dict:
        """リクエストを送信してレスポンスを待機"""
        self._init_queue_clients()

        request_id = request.get("request_id", str(uuid.uuid4()))
        request["request_id"] = request_id

        print(f"[QueueMCPTool] リクエスト送信: id={request_id}, method={request.get('method')}")

        # リクエストをキューに送信
        self._request_queue.send_message(
            json.dumps(request, ensure_ascii=False),
            time_to_live=self.timeout,
        )

        # レスポンスを待機
        response_queue = self._get_response_queue(request_id)
        start_time = datetime.now()

        while True:
            elapsed = (datetime.now() - start_time).total_seconds()
            if elapsed > self.timeout:
                self._delete_response_queue(request_id)
                raise TimeoutError(f"レスポンス待機タイムアウト: {self.timeout}秒")

            # メッセージを受信
            messages = list(response_queue.receive_messages(
                messages_per_page=1,
                visibility_timeout=30,
            ))

            if messages:
                message = messages[0]
                content = message.content
                if isinstance(content, bytes):
                    content = content.decode("utf-8")

                response_data = json.loads(content)
                response = response_data.get("response", {})

                # メッセージとキューを削除
                response_queue.delete_message(message)
                self._delete_response_queue(request_id)

                print(f"[QueueMCPTool] レスポンス受信: id={request_id}, elapsed={elapsed:.1f}s")
                return response

            # 待機
            await asyncio.sleep(0.5)

    async def initialize(self) -> dict:
        """MCP initializeを実行"""
        request = {
            "jsonrpc": "2.0",
            "method": "initialize",
            "id": str(uuid.uuid4()),
            "params": {},
        }
        return await self._send_request_and_wait(request)

    async def list_tools(self) -> list:
        """利用可能なツール一覧を取得"""
        if self._tools_cache is not None:
            return self._tools_cache

        request = {
            "jsonrpc": "2.0",
            "method": "tools/list",
            "id": str(uuid.uuid4()),
            "params": {},
        }
        response = await self._send_request_and_wait(request)
        result = response.get("result", {})
        tools = result.get("tools", [])
        self._tools_cache = tools
        return tools

    async def call_tool(self, tool_name: str, arguments: dict) -> Any:
        """ツールを実行"""
        request = {
            "jsonrpc": "2.0",
            "method": "tools/call",
            "id": str(uuid.uuid4()),
            "params": {
                "name": tool_name,
                "arguments": arguments,
            },
        }
        response = await self._send_request_and_wait(request)
        result = response.get("result", {})

        # コンテンツを抽出
        contents = result.get("content", [])
        if contents:
            first_content = contents[0]
            if first_content.get("type") == "text":
                return first_content.get("text", "")
        return result

    def get_tool_definitions(self) -> list:
        """
        ツール定義を取得（同期版）

        Azure AI Agentが使用するツール定義形式で返す。
        注意: このメソッドはキャッシュを使用。事前にlist_tools()を呼び出す必要あり。
        """
        if self._tools_cache is None:
            # 同期的に初期化
            import asyncio
            loop = asyncio.new_event_loop()
            try:
                loop.run_until_complete(self.list_tools())
            finally:
                loop.close()

        return self._tools_cache or []

    async def __aenter__(self):
        """非同期コンテキストマネージャ: 開始"""
        self._init_queue_clients()
        await self.initialize()
        await self.list_tools()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        """非同期コンテキストマネージャ: 終了"""
        # クリーンアップ
        self._queue_service = None
        self._request_queue = None
        self._initialized = False
        return False
