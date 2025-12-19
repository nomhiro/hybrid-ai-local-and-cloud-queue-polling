"""
Queue Processor 設定

Azure Storage Queue 接続設定とセキュリティ設定を管理する。
"""

import os
from dataclasses import dataclass, field
from typing import Optional

from dotenv import load_dotenv

load_dotenv()


@dataclass
class QueueConfig:
    """Azure Storage Queue 設定"""

    # Azure Storage 接続
    connection_string: str = ""
    request_queue_name: str = "mcp-requests"
    response_queue_prefix: str = "mcp-response-"

    # ポーリング設定
    poll_interval_seconds: float = 1.0
    visibility_timeout_seconds: int = 60
    max_wait_time_seconds: int = 30

    # セキュリティ設定
    max_requests_per_minute: int = 30
    max_concurrent_processing: int = 1
    message_ttl_seconds: int = 300  # 5分
    max_message_size_bytes: int = 65536  # 64KB

    # 許可されるツール
    allowed_tools: list = field(default_factory=lambda: ["get_patient_background"])

    # 必須フィールド
    required_fields: list = field(default_factory=lambda: ["request_id", "method", "params"])

    @classmethod
    def from_env(cls) -> "QueueConfig":
        """環境変数から設定を読み込む"""
        return cls(
            connection_string=os.getenv("AZURE_STORAGE_CONNECTION_STRING", ""),
            request_queue_name=os.getenv("AZURE_STORAGE_QUEUE_REQUEST", "mcp-requests"),
            response_queue_prefix=os.getenv("AZURE_STORAGE_QUEUE_RESPONSE_PREFIX", "mcp-response-"),
            poll_interval_seconds=float(os.getenv("QUEUE_POLL_INTERVAL", "1.0")),
            visibility_timeout_seconds=int(os.getenv("QUEUE_VISIBILITY_TIMEOUT", "60")),
            max_wait_time_seconds=int(os.getenv("QUEUE_MAX_WAIT_TIME", "30")),
            max_requests_per_minute=int(os.getenv("QUEUE_MAX_REQUESTS_PER_MINUTE", "30")),
            message_ttl_seconds=int(os.getenv("QUEUE_MESSAGE_TTL", "300")),
        )

    def is_valid(self) -> tuple[bool, str]:
        """設定が有効かどうかを検証"""
        if not self.connection_string:
            return False, "AZURE_STORAGE_CONNECTION_STRING が設定されていません"
        if not self.request_queue_name:
            return False, "リクエストキュー名が設定されていません"
        return True, ""


# グローバル設定インスタンス
_config_instance: Optional[QueueConfig] = None


def get_queue_config() -> QueueConfig:
    """Queue設定インスタンスを取得"""
    global _config_instance
    if _config_instance is None:
        _config_instance = QueueConfig.from_env()
    return _config_instance


def reset_queue_config():
    """設定をリセット（テスト用）"""
    global _config_instance
    _config_instance = None
