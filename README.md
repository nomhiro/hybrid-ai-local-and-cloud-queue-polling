# ハイブリッドAI: ローカルLLMとクラウドLLMの融合

**Azure AI Foundry + Foundry Local + Azure Storage Queue によるハイブリッドAIアーキテクチャ**

---

## はじめに

本プロジェクトは、**ローカルで動作するLLM（Foundry Local）** と **クラウドベースのLLM（Azure AI Foundry）** を組み合わせた「ハイブリッドAI」アーキテクチャの実装例です。

従来のAIアプリケーションでは、すべてのデータをクラウドに送信して処理する必要がありました。しかし、医療記録などの機密データを扱う場合、プライバシーや規制の観点から課題がありました。

ハイブリッドAIは、この課題を解決します：

> **「機密データはユーザーのマシン上でローカル処理し、高度な推論のみクラウドで実行する」**

---

## ユースケース

本プロジェクトでは、医療診断支援のユースケースを実装しています：

| フォルダ | ユースケース | 説明 |
|---------|-------------|------|
| [medical/](./medical/) | 医療診断支援 | 患者データをローカルで匿名化し、クラウドで診断ガイダンスを生成 |

---

## アーキテクチャ概要

### システム構成図

本システムは**Azure Storage Queue**を使用したセキュアなアーキテクチャを採用しています。
クラウドアプリとローカルプロセッサは**完全に分離**されており、それぞれ独立して実行できます。

**重要なセキュリティポイント**:
- ローカルマシンへのインバウンド接続なし（ポート公開不要）
- Azure Storage Queue 経由の安全な通信
- 患者データ（アレルギー、既往歴、服用薬）はローカル内でのみ処理
- クラウドには匿名化されたサマリーのみ送信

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
│  │  - mcp-requests (リクエストキュー)                          │    │
│  │  - mcp-response-{request_id} (レスポンスキュー)             │    │
│  └─────────────────────────────────────────────────────────────┘    │
└─────────────────────────────────────────────────────────────────────┘
                               ▲ PULL (アウトバウンドのみ)
                               │
┌──────────────────────────────┼──────────────────────────────────────┐
│                    Local Machine                                     │
│                              │                                       │
│  ┌───────────────────────────▼──────────────────────────────────┐   │
│  │  Queue Processor (run_local_processor.py)                     │   │
│  │  - リクエストキューをポーリング                              │   │
│  │  - call_local_llm() で直接処理                               │   │
│  │  - レスポンスキューに結果を投入                              │   │
│  │  - HTTPサーバーなし = インバウンドポートなし                 │   │
│  └───────────────────────────────────────────────────────────────┘   │
│                              │                                       │
│  ┌───────────────────────────▼──────────────────────────────────┐   │
│  │  Foundry Local (Phi-4-mini) - localhost:5273                  │   │
│  │  患者データ処理 → 匿名化サマリー返却                         │   │
│  └───────────────────────────────────────────────────────────────┘   │
└──────────────────────────────────────────────────────────────────────┘
```

### データフロー詳細

1. **ユーザー入力**: 症状のみをStreamlit UIに入力（個人情報なし）
2. **Azure AI呼び出し**: 症状がAzure AI Foundry Agentに送信される
3. **Function Call**: Agentが`get_patient_background`関数を呼び出し、リクエストがAzure Storage Queueに投入される
4. **ローカル処理**: Queue ProcessorがリクエストをPULLし、患者データを読み込み、Foundry Localで処理
5. **匿名化サマリー**: 個人情報を含まない構造化サマリーをレスポンスキューに投入
6. **最終回答**: Agentがレスポンスを取得し、患者背景を考慮した診断ガイダンスを生成

---

## ハイブリッドAI構成の5つのメリット

### 1. プライバシー保護

```
┌─────────────────┐          ┌─────────────────┐
│   機密データ     │    ✗    │    クラウド      │
│  （医療・財務）   │ ──────→ │                 │
└─────────────────┘          └─────────────────┘
         │
         ▼ ローカル処理
┌─────────────────┐
│  構造化された     │          ┌─────────────────┐
│  匿名データのみ   │ ──────→ │    クラウド      │
└─────────────────┘    ✓     └─────────────────┘
```

- 個人識別情報（PII）がデバイスを離れない
- GDPR、HIPAA等のデータ保護規制に準拠
- 医療記録の安全な処理

### 2. コスト最適化

| 処理タイプ | 実行場所 | コスト |
|-----------|---------|--------|
| 基本的なデータ変換・抽出 | ローカル | 無料 |
| 複雑な推論・判断 | クラウド | 従量課金 |

### 3. 低遅延・高速応答

```
従来: ユーザー → クラウド → ユーザー (数秒)
ハイブリッド: ユーザー → ローカル → ユーザー (ミリ秒)
                    ↓
              必要時のみクラウド
```

### 4. 柔軟なスケーラビリティ

- ユーザー数増加時もローカル処理でクラウド負荷を分散
- エッジデバイスでの分散処理が可能

### 5. 規制準拠の容易さ

- データの地理的制限（データレジデンシー）への対応
- 業界固有の規制要件を満たす設計

---

## セキュリティ改善

従来のHTTPサーバー + Dev Tunnel方式から、Azure Storage Queue方式への移行により、以下のセキュリティ改善を実現：

| 項目 | 旧方式 (HTTP + Dev Tunnel) | 新方式 (Azure Storage Queue) |
|------|---------------------------|------------------------------|
| インバウンドポート | 8081を公開 | **不要** |
| 認証 | なし（匿名アクセス） | **Azure AD / SAS認証** |
| CORS | 全許可（*） | **不要** |
| 通信方向 | インバウンド + アウトバウンド | **アウトバウンドのみ** |
| メッセージTTL | なし | **5分（設定可能）** |
| レート制限 | なし | **30リクエスト/分** |

---

## セットアップ

### 前提条件

1. **Windows 11** + **NVIDIA GPU**（CUDA対応）または **NPU**
2. **Python 3.10以上**
3. **Azure サブスクリプション**
4. **Azure Developer CLI (azd)** - インフラプロビジョニング用

### インストール手順

#### 1. Foundry Localのセットアップ

```powershell
# インストール
winget install Microsoft.FoundryLocal

# モデルのダウンロード
foundry model download phi-4-mini

# モデルのロード
foundry model load phi-4-mini

# サービス状態確認（ポート番号を確認）
foundry service status
```

#### 2. Azure CLI認証

```powershell
az login
```

#### 3. 依存パッケージのインストール

```powershell
pip install -r requirements.txt
```

#### 4. Azureリソースのプロビジョニング（azd）

Azure Storage Accountをプロビジョニングし、接続文字列を自動設定します。

```powershell
# Azure Developer CLIでログイン
azd auth login

# 環境の初期化（初回のみ）
azd init

# リソースのプロビジョニング
azd provision
```

`azd provision` を実行すると、以下が自動的に行われます：
- Azure Storage Account の作成
- `mcp-requests` キューの作成
- `.env` ファイルへの `AZURE_STORAGE_CONNECTION_STRING` の自動設定

#### 5. 環境変数の確認

`.env` ファイルに以下が設定されていることを確認：

```env
AZURE_AI_PROJECT_ENDPOINT="https://<your-endpoint>.services.ai.azure.com/api/projects/<project>"
AZURE_AI_MODEL_DEPLOYMENT_NAME="gpt-4o-mini"
FOUNDRY_LOCAL_URL="http://127.0.0.1:5273"
AZURE_STORAGE_CONNECTION_STRING="DefaultEndpointsProtocol=https;..."
```

---

## 実行方法

### 2つのサービスを別々に起動

クラウドアプリとローカルプロセッサは**独立して動作**します。

#### 1. ローカル Queue Processor を起動

```powershell
python run_local_processor.py
```

ローカルマシンでAzure Storage Queueをポーリングし、Foundry Localでリクエストを処理します。

#### 2. クラウドチャットアプリを起動

```powershell
streamlit run app.py
```

Streamlit UIが起動し、Azure AI Foundry Agentを使用したチャットが可能になります。

---

## 参考リンク

- [Hybrid AI using Foundry Local, Microsoft Foundry and the Agent Framework - Part 1](https://techcommunity.microsoft.com/blog/azure-ai-foundry-blog/hybrid-ai-using-foundry-local-microsoft-foundry-and-the-agent-framework---part-1/4470813)
- [Hybrid AI using Foundry Local, Microsoft Foundry and the Agent Framework - Part 2](https://techcommunity.microsoft.com/blog/azure-ai-foundry-blog/hybrid-ai-using-foundry-local-microsoft-foundry-and-the-agent-framework---part-2/4471983)
- [Microsoft Foundry Local](https://learn.microsoft.com/azure/ai-foundry/foundry-local/)
- [Azure AI Agent Framework](https://learn.microsoft.com/azure/ai-foundry/agent-framework/)
- [Azure Storage Queue](https://learn.microsoft.com/azure/storage/queues/)

---

## ファイル構成

```
hybrid-ai-foundry-local-and-microsoft-foundry/
├── app.py                     # クラウド用チャットアプリ（Streamlit UI）
├── run_local_processor.py     # ローカル用 Queue Processor サービス
│
├── queue_processor/           # Queue Processor モジュール
│   ├── __init__.py
│   ├── config.py              # キュー設定（接続、レート制限等）
│   ├── state.py               # プロセッサ状態管理
│   ├── processor.py           # キューポーリング・処理ロジック
│   ├── local_llm.py           # ローカルLLM呼び出し（Foundry Local）
│   └── validator.py           # リクエストバリデーション
│
├── common/                    # 共通モジュール
│   ├── __init__.py
│   └── prompt_loader.py       # プロンプト読み込み
│
├── medical/                   # 医療診断エージェント
│   ├── __init__.py
│   ├── agent.py               # エージェント設定
│   ├── data/                  # 患者データ（機密・ローカル保持）
│   ├── DESIGN.md              # 設計書
│   └── README.md              # ユースケース説明
│
├── infra/                     # Azure インフラ定義（Bicep）
│   ├── main.bicep             # メインテンプレート
│   ├── main.parameters.json   # パラメータファイル
│   ├── abbreviations.json     # リソース名略称
│   └── modules/
│       └── storage.bicep      # Storage Account モジュール
│
├── docs/                      # ドキュメント
│   └── DESIGN.md              # 全体設計書
│
├── azure.yaml                 # Azure Developer CLI 設定
├── requirements.txt           # 依存パッケージ
├── .env.example               # 環境変数サンプル
└── README.md                  # 本ドキュメント
```

---

## ライセンス

MIT License

---

## 免責事項

本プロジェクトは教育・デモンストレーション目的で作成されています。医療診断の例は、実際の医療判断に使用することを意図していません。実際の医療に関する判断は、必ず医療専門家にご相談ください。
