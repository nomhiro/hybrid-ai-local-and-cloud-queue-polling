"""
ローカルLLM処理

Foundry Local (Phi-4-mini) を使用して患者データを処理し、
匿名化されたサマリーを生成する。
"""

import json
import os
import re
from pathlib import Path

import requests
from dotenv import load_dotenv

load_dotenv()

# Foundry Local設定
FOUNDRY_LOCAL_BASE = os.getenv("FOUNDRY_LOCAL_URL", "http://127.0.0.1:5273")
FOUNDRY_LOCAL_CHAT_URL = FOUNDRY_LOCAL_BASE + "/v1/chat/completions"
FOUNDRY_LOCAL_MODEL_ID = "phi-4-mini-instruct-vitis-npu:2"

# 患者データのパス
MEDICAL_DATA_DIR = Path(__file__).parent.parent / "medical" / "data"


# ========= ローカルLLM用プロンプト =========

LOCAL_PATIENT_SYSTEM_PROMPT = """
あなたはユーザーのマシン上でローカルに動作する医療背景情報要約器です。

【絶対ルール】
- 出力はJSON構造のみ。それ以外は一切出力禁止。
- 説明文、注釈、コメント、マークダウン記法は禁止。
- バッククォート(```)で囲まない。
- 回答は必ず { で始まり } で終わること。

【プライバシー保護】
- 患者の具体的な氏名、住所、電話番号は絶対に出力しない
- 年齢は年代（30代、40代など）で表現
- 匿名化された医療情報のみを出力

【出力サンプル】
{"patient_context":{"age_group":"30代","chronic_conditions":["軽度喘息"],"allergies":["ペニシリン"],"current_medications":["アレグラ（抗ヒスタミン薬）"]},"symptom_relevance":{"related_history":["過去の呼吸器症状"],"potential_interactions":[],"risk_factors":["喘息の既往歴あり"]},"recommendations":["呼吸器症状には注意が必要","ペニシリン系抗生物質は禁忌"]}

【出力スキーマ】
- patient_context: 患者背景（age_group, chronic_conditions, allergies, current_medications）
- symptom_relevance: 症状との関連性（related_history, potential_interactions, risk_factors）
- recommendations: 医療従事者への推奨事項（配列）

症状と患者の医療背景を照らし合わせ、関連性のある情報のみを抽出してください。
""".strip()


def strip_code_fences(text: str) -> str:
    """コードフェンス（```json ... ```）を除去"""
    pattern = r"```(?:json)?\s*([\s\S]*?)\s*```"
    match = re.search(pattern, text)
    if match:
        return match.group(1).strip()
    return text.strip()


def parse_json_response(text: str) -> dict:
    """JSON文字列をパース（コードフェンス対応）"""
    cleaned = strip_code_fences(text)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        return {"error": "JSON parse failed", "raw_text": cleaned[:500]}


def load_patient_pii() -> dict:
    """患者個人情報を読み込む"""
    pii_file = MEDICAL_DATA_DIR / "patient_pii.json"
    if pii_file.exists():
        return json.loads(pii_file.read_text(encoding="utf-8"))
    return {}


def load_patient_medical() -> dict:
    """患者医療情報を読み込む"""
    medical_file = MEDICAL_DATA_DIR / "patient_medical.json"
    if medical_file.exists():
        return json.loads(medical_file.read_text(encoding="utf-8"))
    return {}


def load_health_checkup_history() -> dict:
    """健康診断履歴を読み込む"""
    history_file = MEDICAL_DATA_DIR / "health_checkup_history.json"
    if history_file.exists():
        return json.loads(history_file.read_text(encoding="utf-8"))
    return {}


def format_flag(flag: str) -> str:
    """検査結果フラグを記号に変換"""
    if flag == "high":
        return "↑"
    elif flag == "low":
        return "↓"
    elif flag == "borderline":
        return "△"
    return ""


def build_patient_context() -> str:
    """患者データコンテキストを構築"""
    pii = load_patient_pii()
    medical = load_patient_medical()
    history = load_health_checkup_history()

    context_parts = []

    # === 個人情報セクション（秘匿対象） ===
    if pii:
        patient = pii.get("patient", {})
        provider = pii.get("medical_provider", {})

        context_parts.append("【患者情報 - 秘匿対象】")
        context_parts.append(f"氏名: {patient.get('full_name', '不明')}")
        context_parts.append(f"年齢: {patient.get('age', '不明')}歳")
        context_parts.append(f"性別: {patient.get('gender', '不明')}")
        context_parts.append(f"生年月日: {patient.get('date_of_birth', '不明')}")
        context_parts.append(f"患者ID: {patient.get('patient_id', '不明')}")

        if patient.get("address"):
            addr = patient["address"]
            context_parts.append(f"住所: 〒{addr.get('postal_code', '')} {addr.get('prefecture', '')}{addr.get('city', '')}{addr.get('street', '')}")

        if patient.get("phone"):
            context_parts.append(f"電話番号: {patient['phone']}")

        if patient.get("emergency_contact"):
            ec = patient["emergency_contact"]
            context_parts.append(f"緊急連絡先: {ec.get('name', '')}（{ec.get('relationship', '')}）{ec.get('phone', '')}")

        if provider:
            context_parts.append(f"\n【医療機関情報 - 秘匿対象】")
            context_parts.append(f"医療機関: {provider.get('facility_name', '不明')}")
            context_parts.append(f"担当医: {provider.get('doctor_name', '不明')}")
            context_parts.append(f"医籍番号: {provider.get('license_number', '不明')}")

    # === 現在の医療情報セクション ===
    if medical:
        context_parts.append("\n【現在の医療情報】")
        context_parts.append(f"主訴: {medical.get('chief_complaint', '不明')}")

        vitals = medical.get("vital_signs", {})
        if vitals.get("temperature"):
            context_parts.append(f"体温: {vitals['temperature']}度")
        if vitals.get("pulse"):
            context_parts.append(f"脈拍: {vitals['pulse']}bpm")
        if vitals.get("blood_pressure"):
            bp = vitals["blood_pressure"]
            if isinstance(bp, dict):
                context_parts.append(f"血圧: {bp.get('systolic', '')}/{bp.get('diastolic', '')}mmHg")

        allergies = medical.get("allergies", [])
        if allergies:
            context_parts.append(f"アレルギー: {', '.join(allergies)}")

        medications = medical.get("current_medications", [])
        if medications:
            context_parts.append(f"服用中の薬: {', '.join(medications)}")
        else:
            context_parts.append("服用中の薬: なし")

        medical_history = medical.get("medical_history", [])
        if medical_history:
            context_parts.append("\n【既往歴 - 重要】")
            for history_item in medical_history:
                if isinstance(history_item, dict):
                    condition = history_item.get("condition", "不明")
                    diagnosed = history_item.get("diagnosed", "")
                    status = history_item.get("status", "")
                    treatment = history_item.get("treatment", "")
                    notes = history_item.get("notes", "")
                    context_parts.append(f"  疾患: {condition}")
                    if diagnosed:
                        context_parts.append(f"  診断時期: {diagnosed}")
                    if status:
                        context_parts.append(f"  現在の状態: {status}")
                    if treatment:
                        context_parts.append(f"  治療: {treatment}")
                    if notes:
                        context_parts.append(f"  備考: {notes}")

        lab = medical.get("lab_results", {})
        if lab:
            context_parts.append("\n【検査結果】")

            thyroid = lab.get("thyroid_function", {})
            if thyroid:
                context_parts.append("甲状腺機能検査:")
                for key, data in thyroid.items():
                    if isinstance(data, dict):
                        flag = format_flag(data.get("flag", ""))
                        context_parts.append(f"  {key}: {data.get('value')} {data.get('unit', '')} {flag}")

            cbc = lab.get("cbc", {})
            if cbc:
                context_parts.append("血球計算 (CBC):")
                for key, data in cbc.items():
                    if isinstance(data, dict):
                        flag = format_flag(data.get("flag", ""))
                        context_parts.append(f"  {key}: {data.get('value')} {data.get('unit', '')} {flag}")

            inflammatory = lab.get("inflammatory_markers", {})
            if inflammatory:
                context_parts.append("炎症マーカー:")
                for key, data in inflammatory.items():
                    if isinstance(data, dict):
                        flag = format_flag(data.get("flag", ""))
                        context_parts.append(f"  {key}: {data.get('value')} {data.get('unit', '')} {flag}")

            bmp = lab.get("bmp", {})
            if bmp:
                context_parts.append("生化学検査:")
                for key, data in bmp.items():
                    if isinstance(data, dict):
                        flag = format_flag(data.get("flag", ""))
                        context_parts.append(f"  {key}: {data.get('value')} {data.get('unit', '')} {flag}")

        notes = medical.get("clinical_notes")
        if notes:
            context_parts.append(f"\n臨床所見: {notes}")

    # === 健康診断トレンド ===
    if history:
        trend = history.get("trend_summary", {})
        if trend:
            parts = []

            tsh = trend.get("thyroid_tsh", {})
            if tsh.get("2020") and tsh.get("2024"):
                tsh_trend = tsh.get("trend", "")
                parts.append(f"TSH:{tsh['2020']}→{tsh['2024']}({tsh_trend[:10]})")

            ft4 = trend.get("thyroid_ft4", {})
            if ft4.get("2020") and ft4.get("2024"):
                parts.append(f"FT4:{ft4['2020']}→{ft4['2024']}")

            trab = trend.get("thyroid_trab", {})
            if trab.get("2020") and trab.get("2022"):
                trab_trend = trab.get("trend", "")
                parts.append(f"TRAb:{trab['2020']}→{trab['2022']}({trab_trend[:10]})")

            wt = trend.get("weight", {})
            if wt.get("2020") and wt.get("2024"):
                diff = wt.get("2024", 0) - wt.get("2020", 0)
                parts.append(f"体重:{wt['2020']}→{wt['2024']}kg({diff:+.1f})")

            gl = trend.get("glucose_fasting", {})
            if gl.get("2020") and gl.get("2024"):
                status = "正常化" if gl.get("2024", 999) < 100 else ""
                parts.append(f"血糖:{gl['2020']}→{gl['2024']}{status}")

            ldl = trend.get("ldl_cholesterol", {})
            if ldl.get("2020") and ldl.get("2024"):
                status = "正常化" if ldl.get("2024", 999) < 120 else ""
                parts.append(f"LDL:{ldl['2020']}→{ldl['2024']}{status}")

            assessment = trend.get("overall_assessment", "")
            if assessment:
                context_parts.append(f"\n【総合評価】{assessment[:80]}...")

            if parts:
                context_parts.append(f"【健診トレンド(5年)】{' '.join(parts)}")

    if not context_parts:
        return "患者データが見つかりません。"

    return "\n".join(context_parts)


def call_local_llm(symptoms: str) -> dict:
    """
    Foundry Local (Phi-4-mini) を呼び出して患者背景を要約する。

    Args:
        symptoms: ユーザーが報告した症状

    Returns:
        匿名化された患者背景情報のdict
    """
    patient_data = build_patient_context()
    user_content = f"【報告された症状】\n{symptoms}\n\n{patient_data}"

    payload = {
        "model": FOUNDRY_LOCAL_MODEL_ID,
        "messages": [
            {"role": "system", "content": LOCAL_PATIENT_SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ],
        "max_tokens": 2048,
        "temperature": 0.2,
    }

    print(f"\n{'='*60}")
    print(f"[LocalLLM] INPUT - get_patient_background")
    print(f"{'='*60}")
    print(f"[System Message]")
    print(LOCAL_PATIENT_SYSTEM_PROMPT[:200] + "...")
    print(f"\n[User Message]")
    print(user_content[:500] + "..." if len(user_content) > 500 else user_content)
    print(f"{'='*60}\n")

    try:
        resp = requests.post(
            FOUNDRY_LOCAL_CHAT_URL,
            headers={"Content-Type": "application/json"},
            data=json.dumps(payload),
            timeout=600,
        )
        resp.raise_for_status()
        response_json = resp.json()

        content = response_json["choices"][0]["message"]["content"]
        if isinstance(content, list):
            content = "".join(
                part.get("text", "") for part in content if isinstance(part, dict)
            )

        print(f"\n{'='*60}")
        print(f"[LocalLLM] OUTPUT - get_patient_background")
        print(f"{'='*60}")
        print(content)
        print(f"{'='*60}\n")

        result = parse_json_response(content)
        return result

    except requests.RequestException as e:
        print(f"[LocalLLM] 接続エラー: {str(e)}")
        return {"error": f"Foundry Local connection failed: {str(e)}"}
    except (KeyError, IndexError) as e:
        print(f"[LocalLLM] パースエラー: {str(e)}")
        return {"error": f"Response parsing failed: {str(e)}"}
