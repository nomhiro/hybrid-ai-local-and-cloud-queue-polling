"""
リクエストバリデーション

Azure Storage Queueから受信したメッセージの検証を行う。
"""

import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from .config import QueueConfig


@dataclass
class ValidationResult:
    """バリデーション結果"""
    is_valid: bool
    error_message: str = ""


class RequestValidator:
    """リクエストバリデータ"""

    def __init__(self, config: QueueConfig):
        self.config = config
        self._request_timestamps: deque[float] = deque()
        self._rate_limit_window = 60.0  # 1分間

    def validate(self, request: dict) -> ValidationResult:
        """リクエストを検証"""
        # 必須フィールドチェック
        for field in self.config.required_fields:
            if field not in request:
                return ValidationResult(
                    is_valid=False,
                    error_message=f"必須フィールドが不足: {field}"
                )

        # メソッドチェック
        method = request.get("method", "")
        valid_methods = ["initialize", "tools/list", "tools/call"]
        if method not in valid_methods:
            return ValidationResult(
                is_valid=False,
                error_message=f"無効なメソッド: {method}"
            )

        # ツール呼び出しの場合、許可されたツールかチェック
        if method == "tools/call":
            params = request.get("params", {})
            tool_name = params.get("name", "")
            if tool_name not in self.config.allowed_tools:
                return ValidationResult(
                    is_valid=False,
                    error_message=f"許可されていないツール: {tool_name}"
                )

        # レート制限チェック
        if not self._check_rate_limit():
            return ValidationResult(
                is_valid=False,
                error_message="レート制限を超過しています"
            )

        return ValidationResult(is_valid=True)

    def _check_rate_limit(self) -> bool:
        """レート制限をチェック"""
        current_time = time.time()

        # 古いタイムスタンプを削除
        while self._request_timestamps and \
              current_time - self._request_timestamps[0] > self._rate_limit_window:
            self._request_timestamps.popleft()

        # レート制限チェック
        if len(self._request_timestamps) >= self.config.max_requests_per_minute:
            return False

        # 現在のリクエストを記録
        self._request_timestamps.append(current_time)
        return True

    def validate_message_age(self, message_timestamp: datetime, max_age_seconds: int) -> ValidationResult:
        """メッセージの有効期限をチェック"""
        age = (datetime.now() - message_timestamp).total_seconds()
        if age > max_age_seconds:
            return ValidationResult(
                is_valid=False,
                error_message=f"メッセージが期限切れ: {age:.0f}秒経過（上限: {max_age_seconds}秒）"
            )
        return ValidationResult(is_valid=True)

    def reset_rate_limit(self) -> None:
        """レート制限をリセット（テスト用）"""
        self._request_timestamps.clear()
