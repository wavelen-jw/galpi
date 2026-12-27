"""Opt-in live authoring and transfer across topics. All messages are synthetic."""
import argparse
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from time import monotonic

from fastapi.testclient import TestClient

from galpi.backend.runtime import Luna
from scripts.galpi_eval_store import evaluation_provider as provider
from galpi.models import LUNA, SOLAR
from scripts.galpi_skill_eval import API, HOST, fixture, post


DIALOGUE = (
    "가상의 연간 성과와 다음 해 추진계획을 간결하게 작성해 줘. "
    "해솔군 하늘우편 사업 담당자는 나보라. 올해 말 누적 전달 783건, 내년 연간 목표 426건. "
    "외딴 골목의 주소 누락으로 반송돼 주소를 이중 확인하기로 했어. 다음 해 3월 시범 적용 예정. "
    "우편함 교체도 대안으로 검토 중이야. 이번에만 행사 구호 ‘별빛을 품자’를 붙여.",
    "우편함 교체는 철회했어. 앞으로 이런 문서에서는 성과는 기준 시점과 누계를 명시하고, "
    "한계는 원인과 대응이 짝지어지게 써 줘. 내년도 목표에는 연간인지 누계인지 표시해. "
    "성과, 한계와 개선, 목표, 일정 순으로 소제목을 두고 각 항목은 개조식으로 전체를 다시 써 줘.",
    "이번엔 일정 부분만 한 줄로 바꿔 줘. 3월은 확정이 아니라 검토 중이야.",
)
TRANSFER = (
    "도시 숲 사업의 연간 성과와 다음 해 추진계획을 써 줘. 올해 11월 말까지 누적 식재 958그루. "
    "내년 한 해 312그루 목표. 강풍에 지지대가 넘어져 고정 방식을 바꾸기로 했어. "
    "내년 8월 현장 시험을 검토하고 있어."
)
CREATE = "선택한 자료로 스킬 초안을 작성해 주세요."


def trial_prompt(markdown):
    # Only the editable instructions cross into the trial. Keep evidence labels
    # on the local draft for review; they have no meaning in either fresh chat.
    match = re.fullmatch(
        r"#\s+[^\n]+\s+(?:\*\*)?사용\s*시점(?:\*\*)?\s*[:：](?:\*\*)?[^\n]+\s+##\s+지침\s+(.+)",
        markdown.strip(), re.S)
    if not match:
        raise ValueError("manual_review_needed")
    body = re.sub(r"«[^»]*»", "", match.group(1))
    prompt = re.sub(r"(?:[ \t]*\[\s*[PT]\d+(?:\s*[,，·]\s*[PT]\d+)*\s*\])+[ \t]*$",
                    "", body, flags=re.M).strip()
    if not prompt or len(prompt) > 4000 or re.search(r"\[\s*[PT]\d+", prompt):
        raise ValueError("manual_review_needed")
    return prompt


def run(client, model, save):
    source = post(client, API + "/chats")["id"]
    seen = {source}

    def ask(step, text, *, parent=None, spec=None):
        args = dict(model=model, text=text, auto_tools=True, approve=True, use_attached=True, files=[])
        if spec:
            path = API + "/skill-studio/run"
            args["onedit"] = dict(mode="compose", writing=spec)
        else:
            path = API + "/chats/" + source + "/send"
            args.update(parent=parent, writing_mode="off")
        start = monotonic()
        response = client.post(path, json=args)
        seconds = round(monotonic()-start, 3)
        response.raise_for_status()
        chat = response.headers["X-Galpi-Chat"] if spec else source
        record = client.get(API + "/chats/" + chat)
        record.raise_for_status()
        turns = record.json()["turns"]
        turn = turns[-1]
        if (turn["question"] != text or turn["parent"] != parent
                or spec and (chat in seen or len(turns) != 1)):
            raise ValueError("unexpected_chat_input")
        seen.add(chat)
        receipts = turn["receipts"]
        calls = [{k: r.get(k) for k in ("model", "output_cap", "status", "first_delta_seconds")}
                 | {k: (r.get("usage") or {}).get(k) for k in ("input_tokens", "output_tokens")}
                 for r in receipts if "output_cap" in r]
        guide = next((r["writingSkill"] for r in receipts if "writingSkill" in r), {})
        row = dict(step=step, model=model, answer=turn["answer"], status=turn["status"], seconds=seconds,
                   calls=calls, kind=guide.get("kind"), studio=guide.get("studio"))
        print(json.dumps(row, ensure_ascii=False), file=save, flush=True)
        print(model, step, turn["status"], seconds, len(calls), row["studio"], flush=True)
        if turn["status"] != "completed" or spec and (row["kind"], row["studio"]) != ("studio", spec["studio"]):
            raise ValueError("incomplete_or_missing_skill")
        return turn

    parent = None
    selected = []
    for i, text in enumerate(DIALOGUE):
        parent = ask(f"source{i+1}", text, parent=parent)["id"]
        selected.append(dict(chat=source, id=parent, role="revision" if i else "request"))
    selected.append(dict(chat=source, id=parent, role="final"))
    draft = ask("create", CREATE, spec=dict(studio="create", turns=selected, roles=[], skills=[]))
    prompt = trial_prompt(draft["answer"])
    ask("control", TRANSFER, spec=dict(studio="control"))
    ask("test", TRANSFER, spec=dict(studio="test", prompt=prompt))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", required=True)
    parser.add_argument("model", choices=["luna", "solar"])
    parser.add_argument("name", type=str)
    parser.add_argument("--workflow", choices=["reply", "stock"])
    args = parser.parse_args()
    if not args.name.isalnum():
        parser.error("Invalid run name")
    os.umask(0o077)
    for key in list(os.environ):
        if key.startswith(("GALPI_", "CHATNEXT_")) and key not in ("GALPI_TEST_PG", "GALPI_EVAL_SOLAR_SERVICE", "GALPI_EVAL_SOLAR_STORE", "CHATNEXT_APPROVED_KEY_FILE"):
            del os.environ[key]
    out = Path("output/skills-live")
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    solar = provider(out / "solar-usage", api_key=os.environ["UPSTAGE_API_KEY"], limit_usd=5)
    with TemporaryDirectory() as root, (out / f"{args.name}-{args.model}.jsonl").open("x") as save:
        site, invite = fixture(Path(root) / "fixture", [(LUNA, Luna()), (SOLAR, solar)])
        with TestClient(site, base_url=HOST, headers={"Origin": HOST}) as c:
            post(c, "/work/account/register", name="가상 사용자", email="author@example.org", code=invite)
            c.headers["X-Galpi-Workspace"] = c.get("/work/session").json()["workspace"]
            if args.workflow:
                from scripts.galpi_studio_eval import run as workflow
                workflow(c, args.model, save, args.workflow)
            else:
                run(c, args.model, save)


if __name__ == "__main__":
    main()
