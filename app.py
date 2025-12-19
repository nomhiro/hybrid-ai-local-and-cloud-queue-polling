"""
Streamlit UI for Hybrid AI Agent System (クラウドデプロイ用)

Azure AI Foundry Agentを使用したチャットアプリ。
ローカルLLM（Foundry Local）との連携はAzure Storage Queue経由で行う。

実行方法:
    streamlit run app.py

注意:
    ローカルでQueue Processorを別途起動する必要があります:
    python run_local_processor.py
"""

import asyncio
import json
import os
import uuid
from datetime import datetime
from typing import Annotated, Dict, Any

import streamlit as st
from azure.identity.aio import AzureCliCredential
from azure.storage.queue import QueueServiceClient
from dotenv import load_dotenv
from pydantic import Field

from agent_framework import ChatAgent, FunctionResultContent, ai_function
from agent_framework.azure import AzureAIAgentClient

from common.prompt_loader import get_prompts_for_agent
from medical.agent import SYMPTOM_CHECKER_INSTRUCTIONS

# 環境変数読み込み
load_dotenv()

# Queue設定
AZURE_STORAGE_CONNECTION_STRING = os.getenv("AZURE_STORAGE_CONNECTION_STRING", "")
REQUEST_QUEUE_NAME = os.getenv("AZURE_STORAGE_QUEUE_REQUEST", "mcp-requests")
RESPONSE_QUEUE_PREFIX = os.getenv("AZURE_STORAGE_QUEUE_RESPONSE_PREFIX", "mcp-response-")
QUEUE_TIMEOUT_SECONDS = 600  # 10分


def _send_queue_request_and_wait(tool_name: str, arguments: dict) -> Any:
    """
    Azure Storage Queueにリクエストを送信し、レスポンスを待機する。
    シンプルなFunction Call実装（MCPラッパーなし）。
    """
    if not AZURE_STORAGE_CONNECTION_STRING:
        return {"error": "AZURE_STORAGE_CONNECTION_STRING が設定されていません"}

    # Queueクライアント初期化
    queue_service = QueueServiceClient.from_connection_string(AZURE_STORAGE_CONNECTION_STRING)
    request_queue = queue_service.get_queue_client(REQUEST_QUEUE_NAME)

    # キューが存在しない場合は作成
    try:
        request_queue.create_queue()
    except Exception:
        pass

    # リクエストID生成
    request_id = str(uuid.uuid4())

    # リクエスト送信
    request = {
        "jsonrpc": "2.0",
        "method": "tools/call",
        "id": request_id,
        "request_id": request_id,
        "params": {
            "name": tool_name,
            "arguments": arguments,
        },
    }

    print(f"[App] Queue リクエスト送信: id={request_id}, tool={tool_name}")
    request_queue.send_message(
        json.dumps(request, ensure_ascii=False),
        time_to_live=QUEUE_TIMEOUT_SECONDS,
    )

    # レスポンスキュー作成・待機
    response_queue_name = f"{RESPONSE_QUEUE_PREFIX}{request_id}"
    response_queue = queue_service.get_queue_client(response_queue_name)
    try:
        response_queue.create_queue()
    except Exception:
        pass

    start_time = datetime.now()

    while True:
        elapsed = (datetime.now() - start_time).total_seconds()
        if elapsed > QUEUE_TIMEOUT_SECONDS:
            # タイムアウト - キュー削除
            try:
                response_queue.delete_queue()
            except Exception:
                pass
            return {"error": f"タイムアウト: {QUEUE_TIMEOUT_SECONDS}秒"}

        # メッセージ受信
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

            # メッセージとキュー削除
            response_queue.delete_message(message)
            try:
                response_queue.delete_queue()
            except Exception:
                pass

            print(f"[App] Queue レスポンス受信: id={request_id}, elapsed={elapsed:.1f}s")

            # コンテンツ抽出
            result = response.get("result", {})
            contents = result.get("content", [])
            if contents:
                first_content = contents[0]
                if first_content.get("type") == "text":
                    text = first_content.get("text", "")
                    # JSONとしてパース試行
                    try:
                        return json.loads(text)
                    except json.JSONDecodeError:
                        return {"summary": text}
            return result

        # 待機
        import time
        time.sleep(0.5)


@ai_function(
    name="get_patient_background",
    description=(
        "患者の医療背景情報を取得します。"
        "アレルギー、既往歴、服用中の薬、関連する検査結果などを"
        "ローカルで処理し、匿名化されたサマリーを返します。"
        "機密性の高い患者データはローカルに留まり、クラウドには送信されません。"
    ),
)
def get_patient_background(
    symptoms: Annotated[str, Field(description="ユーザーが報告した症状の説明")],
) -> Dict[str, Any]:
    """
    Queue経由でローカルLLM（Foundry Local + Phi-4-mini）を呼び出し、
    患者背景情報を匿名化して返す。
    """
    return _send_queue_request_and_wait("get_patient_background", {"symptoms": symptoms})


async def run_agent_stream(user_message: str, placeholders: dict):
    """エージェントをストリーミング実行"""

    print(f"\n{'='*60}")
    print(f"[App] エージェント実行開始")
    print(f"[App] ユーザーメッセージ: {user_message[:100]}{'...' if len(user_message) > 100 else ''}")

    # エージェント設定（医療診断）
    instructions = SYMPTOM_CHECKER_INSTRUCTIONS

    # Queue設定を検証
    if not AZURE_STORAGE_CONNECTION_STRING:
        placeholders["azure_llm"].error(
            "⚠️ 設定エラー: AZURE_STORAGE_CONNECTION_STRING が設定されていません\n\n"
            "`.env` ファイルに `AZURE_STORAGE_CONNECTION_STRING` を設定してください。"
        )
        return None

    print(f"[App] Queue使用: request={REQUEST_QUEUE_NAME}, response_prefix={RESPONSE_QUEUE_PREFIX}")
    name = "hybrid-symptom-checker"

    # --- システムメッセージとユーザーメッセージを先に表示 ---
    input_display = []
    input_display.append("### System Prompt (Instructions)")
    prompt_preview = instructions[:500]
    if len(instructions) > 500:
        prompt_preview += "..."
    input_display.append(f"```\n{prompt_preview}\n```")

    input_display.append("### User Message")
    user_preview = user_message[:800]
    if len(user_message) > 800:
        user_preview += "..."
    input_display.append(f"```\n{user_preview}\n```")

    input_display.append("---")
    input_display.append("### Response")

    base_display = "\n".join(input_display)
    placeholders["azure_llm"].markdown(base_display)

    print(f"[App] Azure AI Foundry Agent 作成中... (name={name})")

    async with (
        AzureCliCredential() as credential,
        ChatAgent(
            chat_client=AzureAIAgentClient(async_credential=credential),
            instructions=instructions,
            tools=[get_patient_background],
            name=name,
        ) as agent,
    ):
        print(f"[App] Azure AI へリクエスト送信...")
        full_text = ""
        tool_calls_displayed = []
        tool_results_displayed = []

        async for update in agent.run_stream(user_message):
            # ストリーミングテキストを表示
            if update.text:
                full_text += update.text
                placeholders["azure_llm"].markdown(base_display + "\n" + full_text + "▌")

            # ツール呼び出しを検出して表示
            for content in update.contents or []:
                if hasattr(content, "name") and hasattr(content, "call_id"):
                    # FunctionCallContent
                    call_id = getattr(content, "call_id", "")
                    if call_id not in tool_calls_displayed:
                        tool_calls_displayed.append(call_id)
                        print(f"[App] ツール呼び出し検出: {content.name}")
                        try:
                            args = content.parse_arguments()
                            args_json = json.dumps(args, indent=2, ensure_ascii=False)
                        except Exception:
                            args_json = str(getattr(content, "arguments", ""))

                        placeholders["tool_calls"].info(
                            f"**Tool:** {content.name}\n\n"
                            f"**Arguments:**\n```json\n{args_json[:500]}\n```"
                        )

                # FunctionResultContent（ツール実行結果）を検出して表示
                elif isinstance(content, FunctionResultContent):
                    call_id = getattr(content, "call_id", "")
                    if call_id not in tool_results_displayed:
                        tool_results_displayed.append(call_id)

                        result_data = content.result
                        exception_data = content.exception

                        print(f"[App] ツール実行結果受信: call_id={call_id}")

                        # 結果のフォーマット
                        if exception_data:
                            result_display = f"Error: {str(exception_data)}"
                        else:
                            if isinstance(result_data, str):
                                try:
                                    parsed = json.loads(result_data)
                                    result_display = json.dumps(parsed, indent=2, ensure_ascii=False)
                                except json.JSONDecodeError:
                                    result_display = result_data
                            elif isinstance(result_data, dict):
                                result_display = json.dumps(result_data, indent=2, ensure_ascii=False)
                            elif isinstance(result_data, list):
                                texts = []
                                for item in result_data:
                                    if hasattr(item, 'text'):
                                        texts.append(item.text)
                                    else:
                                        texts.append(str(item))
                                combined_text = "\n".join(texts)
                                try:
                                    parsed = json.loads(combined_text)
                                    result_display = json.dumps(parsed, indent=2, ensure_ascii=False)
                                except json.JSONDecodeError:
                                    result_display = combined_text
                            else:
                                result_display = str(result_data) if result_data else "(empty)"

                        # UI表示
                        with placeholders["tool_calls"]:
                            st.markdown("---")
                            st.markdown("**ローカルLLM応答:**")
                            if len(result_display) > 500:
                                with st.expander("詳細を表示", expanded=False):
                                    st.code(result_display, language="json")
                            else:
                                st.code(result_display[:1000], language="json")

        # 最終結果（カーソルなし）
        placeholders["azure_llm"].markdown(base_display + "\n" + full_text)
        print(f"[App] 処理完了")
        print(f"{'='*60}\n")
        return full_text


def main():
    st.set_page_config(page_title="Hybrid AI Agent", page_icon="🤖", layout="wide")
    st.title("🤖 Hybrid AI Agent System")
    st.caption("Cloud LLM (Azure AI) + Local LLM (Foundry Local) via Azure Storage Queue")

    # 医療診断エージェント
    agent_type = "medical"

    # セッションステートの初期化
    if "user_input" not in st.session_state:
        st.session_state.user_input = ""

    # サイドバー
    with st.sidebar:
        st.header("ℹ️ 使い方")
        st.markdown(
            """
            ### セットアップ
            1. `.env` に Azure Storage 接続文字列を設定
            2. ローカルで Queue Processor を起動:
               ```
               python run_local_processor.py
               ```
            3. プロンプトを選択して「実行」

            ### アーキテクチャ
            - **クラウド**: Azure AI Foundry Agent
            - **ローカル**: Foundry Local (Phi-4-mini)
            - **通信**: Azure Storage Queue

            ### セキュリティ
            - 患者データはローカルで処理
            - 匿名化されたサマリーのみクラウドへ送信
            - インバウンドポート不要
            """
        )

    # プロンプト選択
    prompt_files = get_prompts_for_agent(agent_type)

    if prompt_files:
        col_select, col_load = st.columns([3, 1])
        with col_select:
            selected_prompt = st.selectbox(
                "プロンプトを選択",
                options=prompt_files,
                format_func=lambda p: f"{p.title} - {p.description}" if p.description else p.title,
                key="prompt_select",
            )
        with col_load:
            st.write("")
            if st.button("📄 読み込む", use_container_width=True):
                if selected_prompt:
                    st.session_state.message_input = selected_prompt.content
                    st.rerun()
    else:
        st.info(f"{agent_type}/prompts/ フォルダにプロンプトファイル(.md)がありません。")

    # メッセージ入力
    user_message = st.text_area(
        "メッセージを入力",
        value=st.session_state.user_input,
        height=200,
        key="message_input",
    )

    run_button = st.button("🚀 実行", type="primary", use_container_width=True)

    if run_button and user_message.strip():
        # 2カラムレイアウト
        col1, col2 = st.columns(2)

        with col1:
            st.subheader("🔧 ツール呼び出し & ローカルLLM応答")
            tool_placeholder = st.container()

        with col2:
            st.subheader("☁️ Azure LLM レスポンス")
            azure_placeholder = st.empty()

        placeholders = {
            "tool_calls": tool_placeholder,
            "azure_llm": azure_placeholder,
        }

        with st.spinner("処理中... (ローカルQueue Processorが起動していることを確認してください)"):
            try:
                result = asyncio.run(
                    run_agent_stream(user_message, placeholders)
                )
                if result:
                    st.success("✅ 完了!")
            except Exception as e:
                st.error(f"エラーが発生しました: {e}")
                st.info("ローカルで `python run_local_processor.py` が起動していることを確認してください。")

    elif run_button:
        st.warning("メッセージを入力してください。")


if __name__ == "__main__":
    main()
