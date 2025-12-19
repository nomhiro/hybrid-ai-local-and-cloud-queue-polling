"""
ローカル Queue Processor サービス

Azure Storage Queueをポーリングし、ローカルLLM（Foundry Local + Phi-4-mini）で
患者データを処理するサービス。

このスクリプトはローカルマシンで実行し、クラウドにデプロイするチャットアプリ（app.py）
とは独立して動作する。

実行方法:
    python run_local_processor.py

環境変数:
    AZURE_STORAGE_CONNECTION_STRING: Azure Storage接続文字列
    FOUNDRY_LOCAL_URL: Foundry LocalのURL（デフォルト: http://127.0.0.1:5273）
"""

import signal
import sys
import time
from datetime import datetime

from dotenv import load_dotenv

# .envファイルを読み込み
load_dotenv()

from queue_processor import (
    get_queue_processor,
    get_queue_config,
    ProcessorStatus,
    queue_state,
)


def signal_handler(signum, frame):
    """シグナルハンドラ（Ctrl+Cで停止）"""
    print("\n[LocalProcessor] 停止シグナルを受信しました...")
    processor = get_queue_processor()
    processor.stop()
    sys.exit(0)


def print_status():
    """現在の状態を表示"""
    status = queue_state.status
    status_icons = {
        ProcessorStatus.POLLING: "🟢 待機中（ポーリング）",
        ProcessorStatus.PROCESSING: "⚙️  処理中",
        ProcessorStatus.STARTING: "🟡 起動中",
        ProcessorStatus.ERROR: "🔴 エラー",
        ProcessorStatus.STOPPED: "⏹️  停止中",
    }
    icon = status_icons.get(status, str(status))

    msg = f"[{datetime.now().strftime('%H:%M:%S')}] {icon}"
    if queue_state.last_poll_time:
        msg += f" | 最終ポーリング: {queue_state.last_poll_time.strftime('%H:%M:%S')}"
    msg += f" | 処理済み: {queue_state.messages_processed}"

    print(msg, end='\r')


def main():
    print("=" * 60)
    print("ローカル Queue Processor サービス")
    print("=" * 60)
    print()

    # 設定を確認
    config = get_queue_config()
    is_valid, error = config.is_valid()

    if not is_valid:
        print(f"❌ 設定エラー: {error}")
        print()
        print("以下を確認してください:")
        print("1. .envファイルにAZURE_STORAGE_CONNECTION_STRINGを設定")
        print("2. Azure Storageへの接続が可能であること")
        sys.exit(1)

    print(f"✅ Azure Storage接続文字列: 設定済み")
    print(f"📥 リクエストキュー: {config.request_queue_name}")
    print(f"📤 レスポンスキュープレフィックス: {config.response_queue_prefix}")
    print(f"⏱️  ポーリング間隔: {config.poll_interval_seconds}秒")
    print()

    # シグナルハンドラを設定
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    # Queue Processorを起動
    processor = get_queue_processor()
    print("[LocalProcessor] Queue Processorを起動中...")

    if not processor.start():
        print("❌ Queue Processorの起動に失敗しました")
        sys.exit(1)

    print("✅ Queue Processor起動完了")
    print()
    print("Ctrl+C で停止します...")
    print("-" * 60)

    # メインループ（ステータス表示）
    try:
        while processor.is_running():
            print_status()
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        print()
        print("[LocalProcessor] 停止中...")
        processor.stop()
        print("[LocalProcessor] 停止完了")


if __name__ == "__main__":
    main()
