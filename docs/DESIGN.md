# ハイブリッドAIエージェント設計書

## 1. 概要

本システムは、ローカルGPU上で動作するAIモデル（Microsoft Foundry Local）とクラウドベースのAIエージェント（Azure AI Agent Framework）を組み合わせた**ハイブリッド型医療トリアージ支援システム**です。

### 1.1 目的

- 非緊急医療トリアージのガイダンスを提供する
- 患者データをローカルで処理し、プライバシーを保護する
- クラウドエージェントの高度な推論能力とローカルモデルの低遅延処理を組み合わせる
- **セキュアな通信**: インバウンドポート公開なしでローカルLLMとクラウドを連携

### 1.2 システム構成図

```
┌─────────────────────────────────────────────────────────────────────┐
│                        Azure Cloud                                   │
│                                                                      │
│  ┌─────────────────────────────────────────────────────────────┐    │
│  │  Streamlit UI (app.py)                                       │    │
│  │  ┌──────────────────────────────────────────────────────┐    │    │
│  │  │ Azure AI Foundry Agent                                │    │    │
│  │  │ - @ai_function get_patient_background                │    │    │
│  │  │ - Azure Storage Queue SDK で直接通信                 │    │    │
│  │  └──────────────────────────────────────────────────────┘    │    │
│  └─────────────────────────────────────────────────────────────┘    │
│                              │                   ▲                   │
│                              ▼                   │                   │
│  ┌─────────────────────────────────────────────────────────────┐    │
│  │  Azure Storage Queue                                         │    │
│  │  ├── mcp-requests        (リクエストキュー)                 │    │
│  │  └── mcp-response-{id}   (レスポンスキュー)                 │    │
│  └─────────────────────────────────────────────────────────────┘    │
└─────────────────────────────────────────────────────────────────────┘
                               ▲
                               │ PULL (アウトバウンドのみ)
                               │
┌──────────────────────────────┼──────────────────────────────────────┐
│                    Local Machine                                     │
│                              │                                       │
│  ┌───────────────────────────▼──────────────────────────────────┐   │
│  │  Queue Processor (run_local_processor.py)                     │   │
│  │  - mcp-requests キューをポーリング                           │   │
│  │  - call_local_llm() で直接処理                               │   │
│  │  - mcp-response-{id} キューに結果を投入                      │   │
│  └───────────────────────────────────────────────────────────────┘   │
│                              │                                       │
│                              ▼                                       │
│  ┌───────────────────────────────────────────────────────────────┐   │
│  │  Foundry Local (Phi-4-mini)                                   │   │
│  │  http://127.0.0.1:5273/v1/chat/completions                   │   │
│  │  - 患者データの読み込み（ローカルファイル）                  │   │
│  │  - 匿名化サマリーの生成                                      │   │
│  └───────────────────────────────────────────────────────────────┘   │
└──────────────────────────────────────────────────────────────────────┘
```

---

## 2. コンポーネント詳細

### 2.1 クラウドチャットアプリ（app.py）

| 項目 | 内容 |
|------|------|
| **役割** | ユーザー入力を受け取り、トリアージガイダンスを生成 |
| **フレームワーク** | Azure AI Agent Framework (`agent_framework.azure`) |
| **認証** | Azure CLI Credential（非同期） |
| **エージェント名** | `hybrid-symptom-checker` |
| **ツール登録** | `@ai_function` デコレータで直接定義 |

#### システムプロンプト（SYMPTOM_CHECKER_INSTRUCTIONS）

```
機能:
1. レッドフラグ症状の検出
   - 胸痛、呼吸困難、重度の出血、脳卒中兆候
   - 片側脱力、意識混濁、失神
   → 検出時は緊急医療を勧告して終了

2. 非緊急ケースの処理
   - 主要因の要約（年齢層、期間、重症度）
   - 次のステップの提案
   - 医師連絡タイミングのガイダンス
   - セルフケアアドバイス

3. ツール使用判断
   - 患者背景情報が必要な場合
   - `get_patient_background`ツールを自動呼び出し

出力制約:
- 平易な言葉で8項目以下
- 必ず「これは医学的アドバイスではありません。」で終了
- 生JSONは非公開（要約のみ提示）
```

#### Function Call実装

```python
@ai_function(
    name="get_patient_background",
    description="患者の医療背景情報を取得します。...",
)
def get_patient_background(symptoms: str) -> Dict[str, Any]:
    """Queue経由でローカルLLMを呼び出す"""
    return _send_queue_request_and_wait("get_patient_background", {"symptoms": symptoms})
```

### 2.2 Queue Processor（ローカル - run_local_processor.py）

| 項目 | 内容 |
|------|------|
| **役割** | Azure Storage Queueからリクエストを取得し、ローカルで処理 |
| **モジュール** | `queue_processor/` |
| **通信方向** | **アウトバウンドのみ**（インバウンドポート不要） |
| **認証** | Azure Storage 接続文字列 / SAS トークン |

#### 主要クラス・関数

| ファイル | クラス/関数 | 説明 |
|---------|------------|------|
| `config.py` | `QueueConfig` | 設定管理（接続文字列、レート制限等） |
| `state.py` | `QueueState`, `ProcessorStatus` | 状態管理（STOPPED, POLLING, PROCESSING等） |
| `processor.py` | `QueueProcessor` | ポーリングループ、リクエスト処理 |
| `processor.py` | `_handle_tool_call()` | ツール呼び出し処理 |
| `local_llm.py` | `call_local_llm()` | Foundry Local呼び出し |
| `validator.py` | `RequestValidator` | リクエストバリデーション、レート制限 |

### 2.3 ローカルLLM処理（local_llm.py）

| 項目 | 内容 |
|------|------|
| **役割** | 患者データを読み込み、匿名化サマリーを生成 |
| **モデル** | Phi-4-mini |
| **エンドポイント** | `http://127.0.0.1:5273/v1/chat/completions` |
| **API形式** | OpenAI互換 |

#### 処理フロー

1. `build_patient_context()` で患者データを読み込み
2. システムプロンプトとユーザーメッセージを構築
3. Foundry Local API を呼び出し
4. JSONレスポンスをパースして返却

---

## 3. セキュリティ設計

### 3.1 通信セキュリティ

| 項目 | 旧方式 | 新方式 |
|------|--------|--------|
| **プロトコル** | HTTP (8081) + Dev Tunnel | HTTPS (443) のみ |
| **通信方向** | インバウンド + アウトバウンド | **アウトバウンドのみ** |
| **認証** | なし（匿名Dev Tunnel） | **Azure AD / SAS認証** |
| **CORS** | 全許可（*） | **不要** |

### 3.2 Queue Processor セキュリティ機能

| 機能 | 設定値 | 説明 |
|------|--------|------|
| レート制限 | 30リクエスト/分 | DoS攻撃対策 |
| メッセージTTL | 300秒（5分） | 古いメッセージの自動削除 |
| 許可ツール | `get_patient_background` のみ | ホワイトリスト方式 |
| リクエストバリデーション | JSON-RPC 2.0準拠チェック | 不正リクエスト拒否 |

### 3.3 プライバシー保護

- **患者データのローカル処理**: 機密性の高い医療データはFoundry Localで処理され、クラウドに送信されない
- **構造化データのみ送信**: クラウドエージェントには要約済みの構造化JSONのみが渡される
- **患者データの隔離**: `medical/data/` 内のファイルはローカルマシン内でのみ参照

---

## 4. データフロー

### 4.1 処理シーケンス

```
1. ユーザー入力受付（Streamlit UI - app.py）
   │
   ├─ 患者症例テキスト（症状のみ）
   │
   ▼
2. Azure AI Agent処理
   │
   ├─ レッドフラグ症状チェック
   │   └─ 検出時 → 緊急医療勧告 → 終了
   │
   └─ 患者背景が必要な場合
       └─ @ai_function get_patient_background 呼び出し
           │
           ▼
3. _send_queue_request_and_wait()
   │
   ├─ mcp-requests キューにリクエスト投入
   └─ mcp-response-{id} キューをポーリング
           │
           ▼
4. Queue Processor（ローカル - run_local_processor.py）
   │
   ├─ リクエストをPULL
   ├─ _handle_tool_call() で処理
   ├─ call_local_llm() でFoundry Local呼び出し
   └─ レスポンスキューに結果投入
           │
           ▼
5. 最終ガイダンス生成（Azure AI Agent）
   │
   ├─ 患者背景を考慮した診断ガイダンス
   └─ 免責事項追加
```

### 4.2 入出力データ形式

#### リクエスト（mcp-requests キュー）

```json
{
  "jsonrpc": "2.0",
  "id": "uuid-string",
  "request_id": "uuid-string",
  "method": "tools/call",
  "params": {
    "name": "get_patient_background",
    "arguments": {
      "symptoms": "頭痛と嘔吐、体温40度"
    }
  }
}
```

#### レスポンス（mcp-response-{id} キュー）

```json
{
  "request_id": "uuid-string",
  "response": {
    "jsonrpc": "2.0",
    "id": "uuid-string",
    "result": {
      "content": [
        {
          "type": "text",
          "text": "{\"patient_context\": {...}, \"recommendations\": [...]}"
        }
      ]
    }
  },
  "timestamp": "2025-12-20T10:00:00"
}
```

---

## 5. 技術仕様

### 5.1 依存関係

| パッケージ | バージョン | 用途 |
|-----------|-----------|------|
| `agent-framework-azure-ai` | プレリリース | Azure AIエージェント |
| `azure-identity` | >=1.17.1 | Azure認証 |
| `azure-storage-queue` | >=12.10.0 | Azure Storage Queue |
| `python-dotenv` | >=1.0.1 | 環境変数管理 |
| `pydantic` | >=2.0.0 | データ検証 |
| `streamlit` | >=1.28.0 | UI |
| `requests` | >=2.31.0 | HTTP通信 |

### 5.2 設定パラメータ

| パラメータ | 値 | 説明 |
|-----------|-----|------|
| `FOUNDRY_LOCAL_URL` | `http://127.0.0.1:5273` | Foundry Localエンドポイント |
| `AZURE_STORAGE_CONNECTION_STRING` | 接続文字列 | Azure Storage接続 |
| `request_queue_name` | `mcp-requests` | リクエストキュー名 |
| `response_queue_prefix` | `mcp-response-` | レスポンスキュープレフィックス |
| `poll_interval_seconds` | 1.0 | ポーリング間隔 |
| `max_requests_per_minute` | 30 | レート制限 |
| `message_ttl_seconds` | 300 | メッセージ有効期限 |
| `QUEUE_TIMEOUT_SECONDS` | 600 | レスポンス待機タイムアウト |

### 5.3 エラーハンドリング

| エラー種別 | 対応 |
|-----------|------|
| Queue接続エラー | ログ出力、リトライ |
| リクエストバリデーションエラー | エラーレスポンス返却 |
| レート制限超過 | 429エラー返却 |
| Foundry Local通信エラー | エラーレスポンス返却 |
| レスポンスタイムアウト | タイムアウトエラー返却 |

---

## 6. 実行方法

### 6.1 前提条件

1. **Foundry Localのインストール・起動**
   ```powershell
   winget install Microsoft.FoundryLocal
   foundry model download phi-4-mini
   foundry model load phi-4-mini
   foundry service status  # ポート確認
   ```

2. **Azure CLIログイン**
   ```powershell
   az login
   ```

3. **Azureリソースのプロビジョニング**
   ```powershell
   azd auth login
   azd provision
   ```

4. **依存パッケージのインストール**
   ```powershell
   pip install -r requirements.txt
   ```

### 6.2 実行

**ローカルQueue Processor（別ターミナル）**
```powershell
python run_local_processor.py
```

**クラウドチャットアプリ**
```powershell
streamlit run app.py
```

### 6.3 操作手順

1. ローカルで `run_local_processor.py` を起動
2. Streamlit UIが起動 (`streamlit run app.py`)
3. 「医療診断」タブで症状を入力
4. 「送信」ボタンをクリック
5. Queue Processor経由でローカルLLMが患者背景を処理
6. クラウドAgentが診断ガイダンスを生成

---

## 7. ファイル構成

```
hybrid-ai-foundry-local-and-microsoft-foundry/
├── app.py                     # クラウド用チャットアプリ（Streamlit UI）
├── run_local_processor.py     # ローカル用 Queue Processor サービス
│
├── queue_processor/           # Queue Processor モジュール
│   ├── __init__.py
│   ├── config.py              # 設定（接続、レート制限等）
│   ├── state.py               # 状態管理
│   ├── processor.py           # ポーリング・処理ロジック
│   ├── local_llm.py           # ローカルLLM呼び出し
│   └── validator.py           # リクエストバリデーション
│
├── common/                    # 共通モジュール
├── medical/                   # 医療診断エージェント
├── infra/                     # Bicepテンプレート
└── docs/                      # ドキュメント
```

---

## 8. 拡張性

### 8.1 将来の拡張案

| 拡張項目 | 内容 |
|----------|------|
| 複数ツール追加 | 画像診断、薬剤相互作用チェック等 |
| モデル切り替え | 症状に応じた専門モデルの動的選択 |
| マネージドID対応 | 接続文字列からマネージドIDへの移行 |
| Azure Functions連携 | サーバーレスでのQueue Processor実行 |

### 8.2 ハイブリッドアーキテクチャの利点

1. **レイテンシ最適化**: 頻繁な処理はローカルで実行
2. **コスト削減**: クラウドAPI呼び出し回数の削減
3. **オフライン対応**: ローカルモデルのみでの限定稼働が可能
4. **プライバシー**: 機密データのローカル処理
5. **セキュリティ**: インバウンドポート不要でアタックサーフェス最小化

---

## 9. 改訂履歴

| 日付 | バージョン | 内容 |
|------|-----------|------|
| 2025/11/30 | 1.0 | 初版作成（日本語化完了版） |
| 2025/12/20 | 2.0 | Azure Storage Queue方式への移行、Dev Tunnel廃止 |
| 2025/12/20 | 3.0 | MCP削除、シンプルなFunction Call + Queue実装に変更、クラウド/ローカル分離 |
