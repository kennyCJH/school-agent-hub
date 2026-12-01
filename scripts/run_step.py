import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "data" / "pipeline_state.json"
STAGES = {
    1: ("agent_00_orchestrator", "界定案件範圍、來源與分工"),
    2: ("agent_01_doc_analyzer", "撰寫公文政策剖析"),
    4: ("agent_02_morning_brief", "撰寫晨間決策快報"),
    6: ("agent_03_official_draft", "起草簽呈與函稿"),
    8: ("agent_00_orchestrator", "彙整已通過稽核的交付物，交由人工簽核"),
}
REVIEWS = {3: 2, 5: 4, 7: 6}
CASE = {
    "S1": "合成案例：示範學校擬在下學期試辦圖書館延長開放，每週二及週四延長到 17:30，方案仍待核定。",
    "S2": "合成案例：圖書館負責排班，總務處確認門禁，教務處彙整試辦意見。啟動日期、預算及文號尚待確認。",
}
EVENTS = {
    "passed": "階段完成",
    "revision": "稽核退回，下一次排程重做草案",
    "blocked": "稽核退回已達上限，需人工處理",
    "error": "執行失敗，下一次排程重試",
}
DEFAULT_MODEL = "gemini-3.8-flash"


def save(path, value):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def ask(role, payload, schema):
    from google import genai

    path = ROOT / "agents" / f"{role}.md"
    with genai.Client(api_key=os.environ["GEMINI_API_KEY"]) as client:
        result = client.models.generate_content(
            model=os.environ.get("GEMINI_MODEL") or DEFAULT_MODEL,
            contents=json.dumps(payload, ensure_ascii=False),
            config={
                "system_instruction": path.read_text(encoding="utf-8"),
                "response_mime_type": "application/json",
                "response_json_schema": {
                    "type": "object",
                    "properties": {key: {"type": kind} for key, kind in schema.items()},
                    "required": list(schema),
                },
            },
        )
    value = json.loads(result.text)
    types = {"string": str, "boolean": bool}
    if not isinstance(value, dict) or any(
        type(value.get(key)) is not types[kind] or (kind == "string" and not value[key].strip())
        for key, kind in schema.items()
    ):
        raise ValueError("Invalid structured response")
    return {key: value[key] for key in schema}


def advance(state, generate):
    stage = next((item for item in state["stages"] if item["status"] != "passed"), None)
    if stage is None or stage["status"] == "blocked":
        return 0
    stages = {item["hour"]: item for item in state["stages"]}
    hour = stage["hour"]
    stage["attempts"] += 1
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    outcome = "passed"
    try:
        if hour in REVIEWS:
            maker = stages[REVIEWS[hour]]
            review = generate(
                "checker_auditor",
                {"sources": CASE, "task": STAGES[maker["hour"]][1], "candidate": maker["output"]},
                {"approved": "boolean", "notes": "string"},
            )
            stage["audit"] = review
            if not review["approved"]:
                stage["rejections"] = stage.get("rejections", 0) + 1
                if stage["rejections"] >= 3:
                    outcome = "blocked"
                else:
                    maker["status"] = "revision"
                    outcome = "revision"
        else:
            role, task = STAGES[hour]
            context = {
                number: stages[number]["output"]
                for number in (2, 4, 6)
                if number + 1 < hour and stages[number + 1]["status"] == "passed"
            }
            stage["output"] = generate(
                role,
                {"sources": CASE, "task": task, "approved_outputs": context,
                 "intake": stages[1].get("output") if hour != 1 else None,
                 "revision_notes": stages.get(hour + 1, {}).get("audit", {}).get("notes")},
                {"output": "string"},
            )["output"]
    except Exception as error:
        print(f"Hour {hour:02}: {type(error).__name__}")
        outcome = "error"

    stage["status"] = outcome
    stage["updated_at"] = now
    state["events"].append({"hour": hour, "at": now, "message": EVENTS[outcome]})
    state["events"] = state["events"][-50:]
    if hour == 8 and outcome == "passed":
        state["completed_at"] = now
    return int(outcome in {"error", "blocked"})


def public_snapshot(state):
    return {
        "completed_at": state["completed_at"],
        "stages": [
            {key: stage[key] for key in ("hour", "title", "status", "attempts")}
            for stage in state["stages"]
        ],
        "events": state["events"],
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--snapshot", type=Path)
    parser.add_argument("--reset", action="store_true")
    args = parser.parse_args()
    if args.snapshot and args.reset:
        parser.error("Choose snapshot or reset")
    state = json.loads(STATE.read_text(encoding="utf-8"))
    if args.snapshot:
        save(args.snapshot, public_snapshot(state))
        return 0
    if args.reset:
        state["stages"] = [
            {"hour": stage["hour"], "title": stage["title"], "status": "pending", "attempts": 0}
            for stage in state["stages"]
        ]
        state.update(events=[], completed_at=None)
        save(STATE, state)
        return 0
    if not os.environ.get("GEMINI_API_KEY"):
        print("GEMINI_API_KEY is required to advance the pipeline.")
        return 1
    status = advance(state, ask)
    save(STATE, state)
    return status


if __name__ == "__main__":
    raise SystemExit(main())
