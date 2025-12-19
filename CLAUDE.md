# CLAUDE.md

このファイルはClaude Codeがこのリポジトリで作業する際のガイダンスを提供します。

## プロジェクト概要

ハイブリッドAIシステム - Azure AI Foundry（クラウド）とFoundry Local（ローカル）を組み合わせた医療診断支援アプリケーション。

**アーキテクチャ**:
- クラウド: `app.py` - Streamlit UI + Azure AI Foundry Agent
- ローカル: `run_local_processor.py` - Queue Processor + Foundry Local (Phi-4-mini)
- 通信: Azure Storage Queue（インバウンドポート不要）

## 主要コマンド

```powershell
# ローカルQueue Processorを起動（別ターミナル）
python run_local_processor.py

# クラウドチャットアプリを起動
streamlit run app.py

# Foundry Localの状態確認
foundry service status

# Azureリソースのプロビジョニング
azd provision
```

## コードベース構成

```
app.py                     # クラウド用チャットアプリ（Streamlit UI）
run_local_processor.py     # ローカル用 Queue Processor サービス

queue_processor/           # Queue Processor モジュール
├── config.py              # キュー設定
├── state.py               # 状態管理
├── processor.py           # ポーリング・処理ロジック
├── local_llm.py           # Foundry Local呼び出し
└── validator.py           # バリデーション

medical/                   # 医療診断エージェント
├── agent.py               # SYMPTOM_CHECKER_INSTRUCTIONS
└── data/                  # 患者データ（ローカル保持）

common/                    # 共通モジュール
infra/                     # Bicepテンプレート
docs/                      # ドキュメント
```

## アーキテクチャのポイント

1. **Function Call方式**: `@ai_function`デコレータでツールを定義、MCPは不使用
2. **Queue通信**: Azure Storage Queue SDKを直接使用（`_send_queue_request_and_wait()`）
3. **クラウド/ローカル分離**: 独立して実行可能な2つのサービス
4. **プライバシー保護**: 患者データはローカルでのみ処理、匿名化サマリーのみクラウドに送信

## 環境変数

`.env`ファイルに設定:

```
AZURE_AI_PROJECT_ENDPOINT=...
AZURE_AI_MODEL_DEPLOYMENT_NAME=gpt-4o-mini
FOUNDRY_LOCAL_URL=http://127.0.0.1:5273
AZURE_STORAGE_CONNECTION_STRING=...
```

## 開発時の注意

- `mcp_server/`と`agent_framework_ext/`フォルダは不要（削除可能）
- Queue名: `mcp-requests`（リクエスト）、`mcp-response-{id}`（レスポンス）
- ローカルLLM処理は`queue_processor/local_llm.py`の`call_local_llm()`
- タイムアウト: クラウド側600秒、ローカル側600秒
