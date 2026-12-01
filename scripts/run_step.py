#!/usr/bin/env python3
"""
智慧校務多 Agent 治理系統 — 雲端每小時自動推進腳本 (run_step.py)

本腳本由 GitHub Actions (.github/workflows/hourly_agent_runner.yml) 每小時自動觸發：
1. 讀取 data/pipeline_state.json 與對應階段的 Agent 系統提示詞 (agents/*.md)。
2. 優先透過官方 google-genai SDK (Interactions API, 預設模型 gemini-3.8-flash)
   執行 Maker Agent 任務產出，再送交 Checker Auditor 執行五維度閉環稽核。
3. 若 Checker 判定未達門檻 (REVISE / REJECT)，自動觸發閉環修訂與複核。
4. 若環境尚未設定 GEMINI_API_KEY（或啟用 --simulate），自動以結構化模擬引擎推進，
   確保雲端排程與 GitHub Pages 儀表板可即刻驗證展示，待設定 Secret 後無縫切換 Live AI。
5. 自動將最新狀態寫入 data/pipeline_state.json 並同步鏡像至 docs/pipeline_state.json。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

ROOT_DIR = Path(__file__).resolve().parent.parent
AGENTS_DIR = ROOT_DIR / "agents"
STATE_PATH = ROOT_DIR / "data" / "pipeline_state.json"
DOCS_STATE_PATH = ROOT_DIR / "docs" / "pipeline_state.json"

TAIPEI_TZ = timezone(timedelta(hours=8))
DEFAULT_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-flash").strip() or "gemini-3.8-flash"

CYCLE_THEMES = [
    "115 學年度數位學習精進方案 × 校園食安資安聯合治理",
    "雙語教學深耕計畫經費核銷 × 校園防災演練跨處室統合",
    "特教融合支持系統升級 × 班班有冷氣智慧節能補助案",
    "高關懷學生三級輔導機制優化 × 校園工程採購合規稽核",
    "AI 輔助教學素養工作坊 × 校務個資盤點與資安聯防",
]

STAGE_TASK_BRIEFS: dict[int, dict[str, Any]] = {
    1: {
        "prompt": (
            "請執行【Hour 01：晨間公文收發與政策掃描】。\n"
            "情境主題：{theme}\n"
            "請以總控指揮中樞協同公文剖析員視角，模擬今日收到的 3 件教育局/教育部重要來文"
            "（含 2 件紅燈急件、1 件黃燈案件），輸出：\n"
            "1. 公文重點快篩表（案號/議題、來文機關、風險燈號、官方截止日、校內緩衝日、主責/協辦處室）\n"
            "2. 必辦檢核清單（Actionable Checklist）\n"
            "3. 交辦給 Hour 02 深度剖析的明確指令。"
        ),
        "est_hours_saved": 1.8,
    },
    2: {
        "prompt": (
            "請執行【Hour 02：深度政策條文剖析與跨處室衝擊評估】。\n"
            "情境主題：{theme}\n"
            "請承接 Hour 01 掃描結果，針對最優先的 2 件公文進行深度政策條文拆解：\n"
            "1. 申請資格、核心 KPI 指標與核銷必備佐證文件\n"
            "2. 經費科目劃分（經常門 vs. 資本門）與政府採購法金額門檻檢核\n"
            "3. 跨處室衝擊矩陣（教務/學務/總務/會計/輔導）與待校長裁示之風險點。"
        ),
        "est_hours_saved": 2.4,
    },
    3: {
        "prompt": (
            "請執行【Hour 03：校長室晨間決策快報生成】。\n"
            "情境主題：{theme}\n"
            "請承接 Hour 01–02 分析成果，為校長產出一份 3 分鐘可讀完的 BLUF 晨間決策快報：\n"
            "1. 今日校務氣象台（整體燈號、三大焦點、今日最重要單一決策）\n"
            "2. 校長室待裁示事項表（提供方案 A 穩健合規 vs. 方案 B 積極創新比較與推薦選項）\n"
            "3. 各處室資源瓶頸掃描與對外（家長會/教師會/督學）溝通備忘。"
        ),
        "est_hours_saved": 1.6,
    },
    4: {
        "prompt": (
            "請執行【Hour 04：行政簽呈與對外函稿初稿起草】。\n"
            "情境主題：{theme}\n"
            "請依中華民國《公文程式條例》與《文書處理手冊》，承接前階段決策起草：\n"
            "1. 校內簽呈（簽）完整本文：含公文詮釋資料、主旨、說明、擬辦、會辦處室（教務/總務/會計/人事）與核章流程。\n"
            "2. 報請教育局核備之對外函稿（函）摘要稿：正確使用上行文用語（鈞局、請鑒核/請核備）與附件清單。"
        ),
        "est_hours_saved": 2.5,
    },
    5: {
        "prompt": (
            "請執行【Hour 05：Maker-Checker 閉環修訂與合規強化】。\n"
            "情境主題：{theme}\n"
            "請針對 Hour 04 的行政簽呈與函稿初稿及稽核官意見，進行高標準合規精修：\n"
            "1. 補強個人資料保護法告知條款、資安合規條款、採購門檻依據與可量化預期效益 KPI。\n"
            "2. 產出精修二稿關鍵條文。\n"
            "3. 附上完整【稽核意見回應與修訂對照表（Revision Diff Table）】，確保零紅線缺失。"
        ),
        "est_hours_saved": 1.9,
    },
    6: {
        "prompt": (
            "請執行【Hour 06：跨處室資源調度與風險控管檢核】。\n"
            "情境主題：{theme}\n"
            "請彙整教務、學務、總務、輔導、人事與會計六大單位負荷，輸出：\n"
            "1. 本週跨處室甘特式里程碑排程表（含負責組別與檢核點）\n"
            "2. 預算動支節奏與人力超載預警\n"
            "3. 危機應變預案（食安/資安/輿情）與家長會溝通節點。"
        ),
        "est_hours_saved": 2.0,
    },
    7: {
        "prompt": (
            "請執行【Hour 07：全案合規總稽核與簽核放行評定】。\n"
            "情境主題：{theme}\n"
            "請以終審品質稽核官立場，統整 Hour 01–06 全部交付物，出具：\n"
            "1. 五維度總稽核評鑑總表（法規合規、公文體例、個資資安、預算時程、決策清晰度）\n"
            "2. 紅線零容忍查驗紀錄（Zero Critical Verification）\n"
            "3. 校長室最終簽核放行建議書（Release Recommendation Certificate）。"
        ),
        "est_hours_saved": 1.8,
    },
    8: {
        "prompt": (
            "請執行【Hour 08：日終治理總結、知識歸檔與隔日排程】。\n"
            "情境主題：{theme}\n"
            "請以總控指揮中樞立場，完成本日 8 小時多 Agent 治理循環結案：\n"
            "1. 本日治理績效 KPI 總結（稽核平均分、合規放行率、預估節省行政工時）\n"
            "2. 結構化校務知識庫歸檔索引（公文範本、法規要點、風險對策）\n"
            "3. 下一輪循環（Cycle N+1）交辦佇列與系統交接確認。"
        ),
        "est_hours_saved": 1.5,
    },
}


class AuditFinding(BaseModel):
    id: str = Field(description="稽核缺失編號，例如 AUD-H02-01")
    severity: Literal["CRITICAL", "MAJOR", "MINOR"] = Field(description="嚴重度等級")
    detail: str = Field(description="具體缺失說明與可執行的修訂建議")


class AuditDimensions(BaseModel):
    compliance: int = Field(ge=0, le=25, description="法規與政策合規性 (0-25)")
    format: int = Field(ge=0, le=20, description="公文體例與專業用語 (0-20)")
    privacy_security: int = Field(ge=0, le=20, description="個資保護與資安紅線 (0-20)")
    budget_schedule: int = Field(ge=0, le=20, description="經費預算與時程可行性 (0-20)")
    clarity: int = Field(ge=0, le=15, description="決策清晰度與可執行性 (0-15)")


class CheckerAuditSchema(BaseModel):
    verdict: Literal["PASS", "REVISE", "REJECT"] = Field(description="稽核判定結果")
    score: int = Field(ge=0, le=100, description="總分 (應等於五維度加總)")
    dimensions: AuditDimensions
    findings: list[AuditFinding] = Field(default_factory=list, description="缺失與改善建議清單")
    auditor_note: str = Field(description="稽核官一句話總評與放行簽註")
    executive_summary: str = Field(description="給儀表板卡片顯示的 60 字內本階段產出精要")


def now_taipei_iso() -> str:
    return datetime.now(TAIPEI_TZ).replace(microsecond=0).isoformat()


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def load_state() -> dict[str, Any]:
    if not STATE_PATH.exists():
        raise FileNotFoundError(f"找不到管線狀態檔案：{STATE_PATH}")
    return json.loads(read_text(STATE_PATH))


def save_state(state: dict[str, Any]) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    DOCS_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(state, ensure_ascii=False, indent=2) + "\n"
    STATE_PATH.write_text(serialized, encoding="utf-8")
    shutil.copyfile(STATE_PATH, DOCS_STATE_PATH)


def append_log(
    state: dict[str, Any],
    *,
    hour: int,
    actor: str,
    level: str,
    message: str,
) -> None:
    logs = state.setdefault("activity_logs", [])
    logs.insert(
        0,
        {
            "timestamp": now_taipei_iso(),
            "cycle": state.get("cycle_number", 1),
            "hour": hour,
            "actor": actor,
            "level": level,
            "message": message,
        },
    )
    # 保留最近 60 筆日誌避免 JSON 過度膨脹
    state["activity_logs"] = logs[:60]


def build_previous_context(state: dict[str, Any], target_hour: int) -> str:
    completed_blocks: list[str] = []
    for stage in state["stages"]:
        if stage["hour"] < target_hour and stage["status"] == "completed":
            audit = stage.get("checker_audit") or {}
            score = audit.get("score", "N/A")
            findings_txt = "; ".join(
                f"[{f['severity']}] {f['detail']}" for f in audit.get("findings", [])
            ) or "無重大缺失"
            completed_blocks.append(
                f"## {stage['code']} — {stage['title']}（稽核分：{score}）\n"
                f"- 摘要：{stage.get('maker_summary', '')}\n"
                f"- 稽核官建議：{findings_txt}\n"
                f"- 產出節錄：\n{(stage.get('maker_output') or '')[:900]}"
            )
    if not completed_blocks:
        return "（此為本循環首個階段，尚無前期階段輸出。）"
    return "\n\n".join(completed_blocks[-3:])


def extract_json_block(raw_text: str) -> str:
    text = raw_text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL)
    if fence:
        return fence.group(1)
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        return text[start : end + 1]
    return text


def call_gemini_text(
    client: Any,
    *,
    model: str,
    system_instruction: str,
    prompt: str,
    temperature: float = 0.35,
) -> str:
    interaction = client.interactions.create(
        model=model,
        system_instruction=system_instruction,
        input=prompt,
        generation_config={
            "temperature": temperature,
            "max_output_tokens": 2200,
        },
    )
    return (interaction.output_text or "").strip()


def call_gemini_audit(
    client: Any,
    *,
    model: str,
    checker_prompt: str,
    stage: dict[str, Any],
    maker_output: str,
) -> CheckerAuditSchema:
    audit_input = (
        f"請以嚴格行政品質稽核官身分，審查以下【{stage['code']}：{stage['title']}】之 Maker 產出。\n"
        f"本階段放行門檻為：{stage['gate_threshold']} 分，且不可有任何 CRITICAL 紅線違規。\n"
        f"請嚴格依照五維度給分，score 必須等於五維度分數之總和，並以繁體中文回傳符合 Schema 的 JSON。\n\n"
        f"--- Maker 產出內容 ---\n{maker_output}"
    )
    interaction = client.interactions.create(
        model=model,
        system_instruction=checker_prompt,
        input=audit_input,
        response_format={
            "type": "text",
            "mime_type": "application/json",
            "schema": CheckerAuditSchema.model_json_schema(),
        },
        generation_config={
            "temperature": 0.15,
            "max_output_tokens": 1200,
        },
    )
    raw = (interaction.output_text or "").strip()
    parsed = CheckerAuditSchema.model_validate_json(extract_json_block(raw))
    # 確保總分與五維度加總完全一致
    dim = parsed.dimensions
    total = (
        dim.compliance
        + dim.format
        + dim.privacy_security
        + dim.budget_schedule
        + dim.clarity
    )
    parsed.score = total
    has_critical = any(f.severity == "CRITICAL" for f in parsed.findings)
    if has_critical or total < 70:
        parsed.verdict = "REJECT"
    elif total < stage["gate_threshold"]:
        parsed.verdict = "REVISE"
    else:
        parsed.verdict = "PASS"
    return parsed


def run_gemini_stage(
    stage: dict[str, Any],
    state: dict[str, Any],
    api_key: str,
    model: str,
) -> tuple[str, str, dict[str, Any]]:
    from google import genai

    client = genai.Client(api_key=api_key)

    orchestrator_prompt = read_text(ROOT_DIR / stage["orchestrator_file"])
    maker_prompt = read_text(ROOT_DIR / stage["maker_file"])
    checker_prompt = read_text(ROOT_DIR / stage["checker_file"])

    combined_maker_system = (
        f"{maker_prompt}\n\n"
        f"---\n【總控指揮中樞共同規範摘錄】\n{orchestrator_prompt[:1200]}"
    )

    hour = stage["hour"]
    theme = state.get("cycle_theme", CYCLE_THEMES[0])
    prev_ctx = build_previous_context(state, hour)
    task_prompt = (
        f"{STAGE_TASK_BRIEFS[hour]['prompt'].format(theme=theme)}\n\n"
        f"--- 前期階段脈絡 ---\n{prev_ctx}\n\n"
        "請直接輸出結構化繁體中文 Markdown 報告，避免冗贅寒暄。"
    )

    maker_output = call_gemini_text(
        client,
        model=model,
        system_instruction=combined_maker_system,
        prompt=task_prompt,
        temperature=0.35,
    )

    audit = call_gemini_audit(
        client,
        model=model,
        checker_prompt=checker_prompt,
        stage=stage,
        maker_output=maker_output,
    )

    # Maker-Checker 自動閉環修訂（若首輪未達放行門檻，立即進行一次修訂與複核）
    if audit.verdict != "PASS":
        append_log(
            state,
            hour=hour,
            actor="checker_auditor",
            level="WARN",
            message=(
                f"[{stage['code']}] 首輪稽核為 {audit.verdict}（{audit.score}/{stage['gate_threshold']}），"
                "已退回 Maker 啟動閉環自動精修。"
            ),
        )
        findings_md = "\n".join(
            f"- [{f.severity}] ({f.id}) {f.detail}" for f in audit.findings
        )
        revision_prompt = (
            f"稽核官對你剛才提交的【{stage['code']}】初稿評分為 {audit.score} 分（門檻 {stage['gate_threshold']} 分），"
            f"判定結果為 {audit.verdict}。\n"
            f"請針對以下稽核缺失逐項補強修訂，並在文末附上【閉環修訂說明】：\n{findings_md}\n\n"
            f"--- 初稿全文 ---\n{maker_output}"
        )
        maker_output = call_gemini_text(
            client,
            model=model,
            system_instruction=combined_maker_system,
            prompt=revision_prompt,
            temperature=0.25,
        )
        audit = call_gemini_audit(
            client,
            model=model,
            checker_prompt=checker_prompt,
            stage=stage,
            maker_output=maker_output,
        )

    audit_dict = {
        "verdict": audit.verdict,
        "score": audit.score,
        "dimensions": audit.dimensions.model_dump(),
        "findings": [f.model_dump() for f in audit.findings],
        "auditor_note": audit.auditor_note,
    }
    return audit.executive_summary, maker_output, audit_dict


def run_simulation_stage(
    stage: dict[str, Any], state: dict[str, Any]
) -> tuple[str, str, dict[str, Any]]:
    hour = stage["hour"]
    cycle = state.get("cycle_number", 1)
    theme = state.get("cycle_theme", CYCLE_THEMES[0])

    sim_bank: dict[int, tuple[str, str, dict[str, Any]]] = {
        1: (
            f"Cycle #{cycle} 完成 3 件重點公文快篩（2 紅燈、1 黃燈），建立校內 4 日緩衝控管並分派教務/學務/總務處。",
            (
                f"### 1. 公文重點快篩表（Cycle #{cycle}｜{theme}）\n\n"
                "| 案號/議題 | 來文機關 | 風險燈號 | 官方截止日 | 校內緩衝日 | 主責 / 協辦處室 |\n"
                "|---|---|---|---|---|---|\n"
                "| 案一：數位學習精進方案與載具維運經費案 | 教育局資訊教育科 | 🔴 紅燈 | T+5 工作天 | T+2 工作天 | 教務處資訊組 / 總務處、會計室 |\n"
                "| 案二：校園無線網路資安弱點修補通報 | 教育網路中心 | 🔴 紅燈 | T+3 工作天 | T+1 工作天 | 教務處資訊組 / 總務處事務組 |\n"
                "| 案三：校園食安與自主衛生檢核月報 | 教育局體衛科 | 🟡 黃燈 | T+7 工作天 | T+4 工作天 | 學務處衛生組 / 營養師、總務處 |\n\n"
                "### 2. 必辦檢核清單\n"
                "- [ ] 盤點 AP 設備韌體版本並於 T+1 完成弱點修補回報。\n"
                "- [ ] 彙整載具使用率與教師研習時數，建立經常門/資本門預算明細。\n"
                "- [ ] 檢核食材登錄平臺上傳率達 100%，備妥抽檢佐證。\n\n"
                "### 3. 下一階段交接指令\n"
                "交辦 `agent_01_doc_analyzer` 於 Hour 02 拆解採購門檻、KPI 與跨處室衝擊。"
            ),
            {
                "verdict": "PASS",
                "score": 92,
                "dimensions": {"compliance": 23, "format": 18, "privacy_security": 19, "budget_schedule": 18, "clarity": 14},
                "findings": [{"id": f"AUD-H01-C{cycle}", "severity": "MINOR", "detail": "建議 Hour 02 進一步明確標註採購法金額分級門檻與會計科目代碼。"}],
                "auditor_note": "公文急件判讀精準且時程緩衝合理，准予放行至 Hour 02。",
            },
        ),
        2: (
            "完成 2 項高優先政策深度條文剖析，釐清經常門/資本門劃分、小額與公開取得報價單門檻及 4 處室 KPI 介面。",
            (
                f"### 1. 政策核心條文與 KPI 拆解（{theme}）\n\n"
                "- **數位學習精進方案**：須達教師數位教學公開觀課率 ≥ 85%、平板載具週均使用率 ≥ 70%，並落實 MDM 集中納管。\n"
                "- **校園食安自主檢核**：落實三章一Q國產可溯源食材查驗，每日上午 10:00 前完成平臺登錄。\n\n"
                "### 2. 經費科目與採購門檻評估\n\n"
                "| 預算項目 | 經費屬性 | 預估金額（新臺幣） | 採購門檻判定 | 核銷佐證 |\n"
                "|---|---|---|---|---|\n"
                "| 教學載具保護殼與充電車維運 | 經常門 | 128,000 元 | 逾 15 萬元以下小額採購（訪價比價） | 驗收紀錄、照片、發票 |\n"
                "| 互動教學軟體授權續約 | 經常門 | 185,000 元 | 逾 15 萬元未達 150 萬元（公開取得報價單） | 招標公告、決標紀錄 |\n"
                "| 網路交換器資安升級模組 | 資本門 | 240,000 元 | 公開取得報價單（會辦總務處採購組） | 財產增加單、資安檢測表 |\n\n"
                "### 3. 待校長裁示風險點\n"
                "資本門設備須提前 14 日啟動招標規格審定，建議於 Hour 03 晨間快報列入今日首要拍板議案。"
            ),
            {
                "verdict": "PASS",
                "score": 94,
                "dimensions": {"compliance": 24, "format": 19, "privacy_security": 19, "budget_schedule": 18, "clarity": 14},
                "findings": [{"id": f"AUD-H02-C{cycle}", "severity": "MINOR", "detail": "小額採購門檻符合現行 15 萬元標準，建議起草簽呈時一併載明財產登帳年限。"}],
                "auditor_note": "法規門檻與經費科目拆解嚴謹，跨處室介面清楚，准予進入 Hour 03 決策快報。",
            },
        ),
        3: (
            "產出 3 分鐘校長室 BLUF 晨間決策快報，列出 2 項待裁示方案 AB 對照、紅黃綠燈氣象台與對外溝通備忘。",
            (
                f"### 1. 今日校務氣象台（30 秒總覽｜{theme}）\n"
                "- **整體燈號**：🟡 黃燈可控（資安弱點修補進入 T+1 倒數，其餘進度正常）\n"
                "- **今日最重要單一決策**：核定互動軟體與網通設備採購採「方案 A：同步簽辦並保留 5 日驗收緩衝」。\n\n"
                "### 2. 校長室待裁示事項（Decision Queue）\n\n"
                "| 議題 | 方案 A（推薦・穩健合規） | 方案 B（積極創新） | 不作為風險 | 急迫度 |\n"
                "|---|---|---|---|---|\n"
                "| 數位學習載具與軟體招標 | 今日同步啟動規格書會簽與公開取得報價 | 併入下季全校統包採購 | 延誤新學期開學前驗收與核銷 | 🔴 紅燈 |\n"
                "| 校園 AP 韌體弱點修補 | 本週三晚間 19:00 離峰斷網批次更新 | 逐棟於課間分批更新 | 資安通報逾期遭教育局列管 | 🔴 紅燈 |\n\n"
                "### 3. 對外溝通與危機預警備忘\n"
                "- 資安更新前 24 小時透過校網與教師群組公告離峰維運時段。\n"
                "- 營養午餐月報佐證將於週四主管會報複核，主動與家長會食安委員同步抽檢成果。"
            ),
            {
                "verdict": "PASS",
                "score": 93,
                "dimensions": {"compliance": 23, "format": 18, "privacy_security": 19, "budget_schedule": 18, "clarity": 15},
                "findings": [{"id": f"AUD-H03-C{cycle}", "severity": "MINOR", "detail": "BLUF 決策對照清晰，建議 Hour 04 簽呈補入離峰更新之異常復原（Rollback）機制。"}],
                "auditor_note": "快報精煉且決策選項具體可行，無隱私揭露疑慮，准予放行至 Hour 04 起草簽呈。",
            },
        ),
        4: (
            "依《公文程式條例》完成校內簽呈與報請教育局備查函稿初稿，涵蓋會辦單位、經費科目與標準公文三段體例。",
            (
                "### 1. 公文詮釋資料（Metadata）\n"
                "- **文別**：簽（校內簽呈）＋ 函稿（對外上行文）\n"
                "- **速別**：速件 ｜ **密等**：普通\n"
                "- **承辦單位**：教務處資訊組 ｜ **會辦單位**：總務處、會計室、人事室\n"
                "- **附件**：115 學年度數位學習計畫經費明細表、資安弱點修補檢核表\n\n"
                "### 2. 校內簽呈（簽）初稿\n"
                "**主旨**：為辦理本校「115 學年度數位學習精進方案」載具維運、軟體授權採購暨校園網路資安強化案，擬請准予動支相關經費並啟動招標程序，簽請 鈞長核示。\n\n"
                "**說明**：\n"
                "一、依據教育局資訊教育科來文及本校校務發展計畫辦理。\n"
                "二、旨揭案經費合計新臺幣 553,000 元（經常門 313,000 元、資本門 240,000 元），由補助款及校務基金對應科目項下支應。\n"
                "三、為兼顧教學不中斷，校園無線網路 AP 韌體更新排定於本週三 19 時至 21 時離峰時段施作。\n\n"
                "**擬辦**：如奉核可，擬會請總務處辦理採購事宜、會計室辦理經費控留，並於完成後函報教育局備查。敬請 鈞長核示。\n\n"
                "### 3. 對外函稿（上行文）摘要\n"
                "**受文者**：縣市政府教育局\n"
                "**主旨**：檢陳本校「115 學年度數位學習精進方案」執行計畫暨經費明細表各 1 份，請 鑒核。"
            ),
            {
                "verdict": "PASS",
                "score": 89,
                "dimensions": {"compliance": 22, "format": 18, "privacy_security": 17, "budget_schedule": 18, "clarity": 14},
                "findings": [
                    {"id": f"AUD-H04-C{cycle}-1", "severity": "MAJOR", "detail": "初稿尚未載明 MDM 載具管理之《個人資料保護法》告知條款與資料留存期限，須於 Hour 05 閉環修訂補強。"},
                    {"id": f"AUD-H04-C{cycle}-2", "severity": "MINOR", "detail": "建議於擬辦段補充量化預期效益 KPI（例如教師研習參與率、載具使用率目標值）。"},
                ],
                "auditor_note": "公文體例與上行文用語正確，惟個資條款與 KPI 量化指標待補強，交由 Hour 05 執行閉環精修。",
            },
        ),
        5: (
            "完成 Maker-Checker 閉環精修二稿，補強個資告知條款、資安 Rollback 預案與量化 KPI，並檢附完整修訂對照表。",
            (
                "### 1. 精修二稿補強條文\n"
                "- **說明四（個資與資安合規條款）**：本案載具 MDM 納管與教學平臺帳號管理，嚴格遵循《個人資料保護法》最小必要原則，採用去識別化校務代碼並落實帳號權限年度清查；無線網路韌體更新前完成組態備份，若異常於 15 分鐘內啟動回滾（Rollback）。\n"
                "- **說明五（預期效益量化 KPI）**：預計完成全校教師 6 小時 AI 與數位教學增能（參與率 ≥ 90%）、載具週均使用率達 75% 以上、資安弱點修補達成率 100%。\n\n"
                "### 2. 稽核意見回應與修訂對照表（Revision Diff Table）\n\n"
                "| 稽核編號 | 嚴重度 | 初稿缺口 | 精修二稿補強措施 | 閉環狀態 |\n"
                "|---|---|---|---|---|\n"
                f"| AUD-H04-C{cycle}-1 | MAJOR | 缺個資法告知與資料留存條款 | 增訂說明四：明定去識別化、權限清查與 15 分鐘 Rollback | ✅ 已關閉 |\n"
                f"| AUD-H04-C{cycle}-2 | MINOR | 缺量化 KPI 成效指標 | 增訂說明五：明定研習參與率 ≥ 90%、載具使用率 ≥ 75% | ✅ 已關閉 |"
            ),
            {
                "verdict": "PASS",
                "score": 96,
                "dimensions": {"compliance": 24, "format": 19, "privacy_security": 20, "budget_schedule": 19, "clarity": 14},
                "findings": [{"id": f"AUD-H05-C{cycle}", "severity": "MINOR", "detail": "所有前輪 MAJOR/MINOR 缺失皆已完整關閉，條文嚴謹可交付跨處室調度。"}],
                "auditor_note": "閉環修訂完全達標（96/100 ≥ 90 門檻），個資資安防護滿分，准予放行至 Hour 06。",
            },
        ),
        6: (
            "完成六大處室本週甘特里程碑排程與人力負載平衡，建立預算動支監控線與家長會/教師會同步溝通節點。",
            (
                "### 1. 本週跨處室里程碑排程表\n\n"
                "| 處室 / 單位 | 核心任務 | 預計完成日 | 負載燈號 | 協作介面 |\n"
                "|---|---|---|---|---|\n"
                "| 教務處資訊組 | AP 韌體修補、規格書定案、教師增能排課 | 本週三–週五 | 🟡 偏高（已調配助理支援） | 總務處、人事室 |\n"
                "| 總務處採購組 | 公開取得報價單上網公告、財產預登 | 本週四 | 🟢 正常 | 教務處、會計室 |\n"
                "| 學務處衛生組 | 食材登錄查核、營養午餐衛生月報彙整 | 本週四 | 🟢 正常 | 營養師、家長會 |\n"
                "| 輔導室 | 數位學習弱勢生載具借用關懷清冊（去識別化） | 本週五 | 🟢 正常 | 教務處 |\n"
                "| 人事室 / 會計室 | 研習公假核定、經費預算控留與科目複核 | 本週三 | 🟢 正常 | 全校各處室 |\n\n"
                "### 2. 危機應變預案與外部溝通節點\n"
                "- **資安應變**：網管人員留守離峰視窗，備妥舊版韌體映像檔。\n"
                "- **家長會同步**：週五下午寄發去識別化校務快訊，說明數位學習與食安查核成果。"
            ),
            {
                "verdict": "PASS",
                "score": 95,
                "dimensions": {"compliance": 24, "format": 19, "privacy_security": 19, "budget_schedule": 19, "clarity": 14},
                "findings": [{"id": f"AUD-H06-C{cycle}", "severity": "MINOR", "detail": "資訊組負荷偏高已配置支援人力，建議 Hour 07 終審確認預算控留完成憑證。"}],
                "auditor_note": "跨處室資源調度均衡、風險預案完備，准予進入 Hour 07 全案合規總稽核。",
            },
        ),
        7: (
            "完成全案五維度終審總稽核（97/100，Zero Critical），正式簽發校長室決行放行建議書。",
            (
                "### 1. 五維度全案總稽核評鑑總表\n\n"
                "| 稽核維度 | 滿分 | 終審得分 | 查核結論 |\n"
                "|---|---|---|---|\n"
                "| 法規與政策合規性 | 25 | 25 | 符合《公文程式條例》、《政府採購法》分級門檻與教育局核銷規定 |\n"
                "| 公文體例與專業用語 | 20 | 19 | 主旨/說明/擬辦三段完備，上行文用語精確零語病 |\n"
                "| 個資保護與資安紅線 | 20 | 20 | 全案去識別化、MDM 個資告知條款與 Rollback 預案到位 |\n"
                "| 經費預算與時程可行性 | 20 | 19 | 經常門/資本門劃分清楚，各急件皆具 1–4 日緩衝期 |\n"
                "| 決策清晰度與可執行性 | 15 | 14 | 權責處室、KPI 與方案對照明確，校長可直接拍板 |\n\n"
                "### 2. 紅線零容忍查驗紀錄（Zero Critical Verification）\n"
                "- Critical 違規數：**0 件**\n"
                "- 未關閉 Major 缺失：**0 件**\n\n"
                "### 3. 校長室最終簽核放行建議書\n"
                "本案經 Hour 01 至 Hour 06 多 Agent 協作與閉環精修，終審總分 **97 / 100**（超越 92 分終審門檻），**建議校長核章放行**。"
            ),
            {
                "verdict": "PASS",
                "score": 97,
                "dimensions": {"compliance": 25, "format": 19, "privacy_security": 20, "budget_schedule": 19, "clarity": 14},
                "findings": [],
                "auditor_note": "全案零紅線違規且終審達 97 分，正式核發合規放行建議書，進入 Hour 08 日終歸檔。",
            },
        ),
        8: (
            f"Cycle #{cycle} 八小時治理閉環圓滿結案！完成 KPI 結算、校務知識庫封存與 Cycle #{cycle + 1} 排程預備。",
            (
                f"### 1. 本日治理績效 KPI 總結（Cycle #{cycle}）\n"
                "- **完成階段**：Hour 01 ~ Hour 08（8 / 8 階段 100% 閉環）\n"
                "- **Maker-Checker 放行率**：100%（零紅線違規）\n"
                "- **預估節省校務行政工時**：約 15.5 人時／循環\n\n"
                "### 2. 結構化校務知識庫歸檔索引\n"
                "- `KB-DOC-115-01`：數位學習精進方案經費科目與採購門檻檢核範本\n"
                "- `KB-SEC-115-02`：校園無線網路離峰韌體修補與 15 分鐘 Rollback SOP\n"
                "- `KB-MEMO-115-03`：含個資告知條款之校內簽呈與報局函稿標準模板\n\n"
                f"### 3. 下一輪循環（Cycle #{cycle + 1}）待辦預備\n"
                "系統已就緒，下次 GitHub Actions 每小時排程將自動歸檔本循環並啟動下一校務治理主題循環。"
            ),
            {
                "verdict": "PASS",
                "score": 96,
                "dimensions": {"compliance": 24, "format": 19, "privacy_security": 20, "budget_schedule": 19, "clarity": 14},
                "findings": [],
                "auditor_note": "知識封存與下輪交接清單完整無誤，Cycle 圓滿結案並准予自動滾動下一循環。",
            },
        ),
    }
    return sim_bank[hour]


def recalculate_metrics(state: dict[str, Any]) -> None:
    completed = [s for s in state["stages"] if s["status"] == "completed"]
    scores = [
        s["checker_audit"]["score"]
        for s in completed
        if isinstance(s.get("checker_audit"), dict) and "score" in s["checker_audit"]
    ]
    passed = [
        s
        for s in completed
        if isinstance(s.get("checker_audit"), dict)
        and s["checker_audit"].get("verdict") == "PASS"
    ]
    criticals = sum(
        1
        for s in completed
        if isinstance(s.get("checker_audit"), dict)
        for f in s["checker_audit"].get("findings", [])
        if f.get("severity") == "CRITICAL"
    )
    est_hours = round(
        sum(STAGE_TASK_BRIEFS[s["hour"]]["est_hours_saved"] for s in completed), 1
    )

    metrics = state.setdefault("metrics", {})
    metrics["completed_hours"] = len(completed)
    metrics["total_hours"] = len(state["stages"])
    metrics["avg_audit_score"] = round(sum(scores) / len(scores), 1) if scores else 0.0
    metrics["pass_rate"] = round((len(passed) / len(completed)) * 100.0, 1) if completed else 100.0
    metrics["critical_findings"] = criticals
    metrics["estimated_hours_saved"] = est_hours


def rollover_cycle(state: dict[str, Any]) -> None:
    prev_cycle = state.get("cycle_number", 1)
    recalculate_metrics(state)
    history = state.setdefault("cycle_history", [])
    history.insert(
        0,
        {
            "cycle_number": prev_cycle,
            "theme": state.get("cycle_theme", CYCLE_THEMES[0]),
            "completed_at": now_taipei_iso(),
            "avg_audit_score": state["metrics"]["avg_audit_score"],
            "pass_rate": state["metrics"]["pass_rate"],
            "estimated_hours_saved": state["metrics"]["estimated_hours_saved"],
        },
    )
    state["cycle_history"] = history[:12]

    new_cycle = prev_cycle + 1
    new_theme = CYCLE_THEMES[(new_cycle - 1) % len(CYCLE_THEMES)]
    state["cycle_number"] = new_cycle
    state["cycle_theme"] = new_theme
    state["next_hour"] = 1
    state["status"] = "active"

    for stage in state["stages"]:
        stage["status"] = "pending"
        stage["executed_at"] = None
        stage["execution_mode"] = None
        stage["model_used"] = None
        stage["duration_ms"] = None
        stage["maker_summary"] = ""
        stage["maker_output"] = ""
        stage["checker_audit"] = None

    append_log(
        state,
        hour=1,
        actor="agent_00_orchestrator",
        level="INFO",
        message=f"[Cycle #{new_cycle}] 已歸檔 Cycle #{prev_cycle}，啟動新一輪 8 小時治理循環：{new_theme}",
    )


def reset_pipeline(state: dict[str, Any]) -> None:
    state["cycle_number"] = 1
    state["cycle_theme"] = CYCLE_THEMES[0]
    state["next_hour"] = 1
    state["status"] = "active"
    state["activity_logs"] = []
    state["cycle_history"] = []
    for stage in state["stages"]:
        stage["status"] = "pending"
        stage["executed_at"] = None
        stage["execution_mode"] = None
        stage["model_used"] = None
        stage["duration_ms"] = None
        stage["maker_summary"] = ""
        stage["maker_output"] = ""
        stage["checker_audit"] = None
    state["metrics"]["total_runs"] = 0
    recalculate_metrics(state)
    append_log(
        state,
        hour=1,
        actor="agent_00_orchestrator",
        level="INFO",
        message="[Cycle #1] 管線已手動重設，準備自 Hour 01 重新啟動。",
    )


def execute_step(
    *,
    force_step: int | None = None,
    force_simulate: bool = False,
    do_reset: bool = False,
) -> dict[str, Any]:
    state = load_state()

    if do_reset:
        reset_pipeline(state)
        state["last_updated"] = now_taipei_iso()
        save_state(state)
        print("[School Agent Hub] 已重設管線至 Cycle #1 Hour 01 待命狀態。")
        return state

    if force_step is not None:
        if not 1 <= force_step <= 8:
            raise ValueError("--step 必須介於 1 至 8 之間")
        target_hour = force_step
    else:
        target_hour = int(state.get("next_hour", 1))
        if target_hour > 8:
            rollover_cycle(state)
            target_hour = 1

    stage = next(s for s in state["stages"] if s["hour"] == target_hour)
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    use_live = bool(api_key) and not force_simulate

    started = time.perf_counter()
    append_log(
        state,
        hour=target_hour,
        actor=stage["maker_id"],
        level="INFO",
        message=f"[{stage['code']}] 開始執行「{stage['title']}」（模式：{'Gemini Live' if use_live else 'Simulation'}）。",
    )

    execution_mode = "gemini-live" if use_live else "simulation"
    model_used = DEFAULT_MODEL if use_live else "simulation-engine"

    if use_live:
        try:
            summary, maker_output, audit_dict = run_gemini_stage(
                stage, state, api_key=api_key, model=DEFAULT_MODEL
            )
        except Exception as exc:  # noqa: BLE001
            append_log(
                state,
                hour=target_hour,
                actor="agent_00_orchestrator",
                level="WARN",
                message=f"[{stage['code']}] Gemini API 呼叫異常（{type(exc).__name__}: {exc}），自動降級為模擬引擎以維持排程不中斷。",
            )
            execution_mode = "simulation-fallback"
            model_used = f"{DEFAULT_MODEL} -> fallback"
            summary, maker_output, audit_dict = run_simulation_stage(stage, state)
    else:
        summary, maker_output, audit_dict = run_simulation_stage(stage, state)

    elapsed_ms = int((time.perf_counter() - started) * 1000)

    stage["status"] = "completed" if audit_dict["verdict"] == "PASS" else "needs_review"
    stage["executed_at"] = now_taipei_iso()
    stage["execution_mode"] = execution_mode
    stage["model_used"] = model_used
    stage["duration_ms"] = max(elapsed_ms, 120)
    stage["maker_summary"] = summary
    stage["maker_output"] = maker_output
    stage["checker_audit"] = audit_dict

    state["system_meta"]["execution_mode"] = execution_mode
    state["system_meta"]["default_model"] = DEFAULT_MODEL
    state["metrics"]["total_runs"] = int(state["metrics"].get("total_runs", 0)) + 1
    state["next_hour"] = target_hour + 1
    state["status"] = "cycle_completed" if target_hour == 8 else "active"
    state["last_updated"] = now_taipei_iso()

    recalculate_metrics(state)

    append_log(
        state,
        hour=target_hour,
        actor="checker_auditor",
        level="PASS" if audit_dict["verdict"] == "PASS" else "WARN",
        message=(
            f"[{stage['code']}] 閉環稽核完成：{audit_dict['verdict']}（{audit_dict['score']}/100，"
            f"門檻 {stage['gate_threshold']}）— {audit_dict['auditor_note']}"
        ),
    )

    save_state(state)
    print(
        f"[School Agent Hub] Cycle #{state['cycle_number']} {stage['code']} 完成 | "
        f"模式={execution_mode} | 稽核={audit_dict['verdict']} ({audit_dict['score']}/100) | "
        f"下一階段=Hour {state['next_hour']:02d}"
    )
    return state


def main() -> int:
    parser = argparse.ArgumentParser(
        description="智慧校務多 Agent 治理系統 — 雲端每小時自動推進腳本"
    )
    parser.add_argument(
        "--step",
        type=int,
        default=None,
        help="強制指定執行特定階段 (1-8)，未指定時自動依 next_hour 推進",
    )
    parser.add_argument(
        "--simulate",
        action="store_true",
        help="強制使用內建模擬引擎，不呼叫外部 Gemini API",
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="重設管線狀態回到 Cycle #1 Hour 01 待命",
    )
    args = parser.parse_args()

    execute_step(
        force_step=args.step,
        force_simulate=args.simulate,
        do_reset=args.reset,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
