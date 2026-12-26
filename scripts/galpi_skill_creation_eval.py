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
from galpi.core.solar import provider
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
CHANGE = "지침에 자료가 없는 항목은 추측하지 말고 확인할 질문으로 문서 끝에 모으는 원칙을 추가해 줘. 나머지는 유지해."
REFINE = "질문은 중복을 합치고 중요도 순으로 정리하도록 보완해 줘. 다른 부분은 그대로 둬."
REUSE = ("보행로 정비의 연간 성과와 다음 해 추진계획을 써 줘. 올해 말 누적 정비 길이 152km. "
         "다음 해 연간 목표 39km. 배수 불량으로 침수돼 배수구를 넓힐 계획이야. 구체적 시기는 자료에 없어.")


def fields(markdown):
    match = re.fullmatch(r"# ([^\n]+)\s+사용\s*시점\s*[:：]\s*([^\n]+)\s+## 지침\s+(.+)", markdown.strip(), re.S)
    if not match:
        raise ValueError("manual_review_needed")
    return dict(zip(("title", "description", "prompt"), [value.strip() for value in match.groups()], strict=True))


def run(client, model, save, baseline, prior_draft=None):
    def chat():
        return API + "/chats/" + post(client, API + "/chats")["id"]

    def ask(path, step, text, spec=None, active=model):
        args: dict[str, object] = dict(
            model=active, text=text, parent=client.get(path).json()["head"],
            auto_tools=True, approve=True, use_attached=True)
        if spec:
            args["onedit"] = dict(mode="compose", writing=spec)
        else:
            args["writing_mode"] = "auto" if step == "draft" else "off"
        start = monotonic()
        client.post(path + "/send", json=args).raise_for_status()
        seconds = round(monotonic()-start, 3)
        turn = client.get(path).json()["turns"][-1]
        receipts = turn["receipts"]
        calls = [{k:r.get(k) for k in ("model", "output_cap", "status")} for r in receipts if "output_cap" in r]
        guide = next((r["writingSkill"] for r in receipts if "writingSkill" in r), {})
        row = dict(step=step, model=active, answer=turn["answer"], status=turn["status"], seconds=seconds,
                   calls=calls, kind=guide.get("kind"), draft=guide.get("draft"))
        print(json.dumps(row, ensure_ascii=False), file=save, flush=True)
        print(active, step, turn["status"], seconds, len(calls), row["draft"], flush=True)
        if (turn["status"] != "completed" or (spec or step == "draft") and not guide
                or spec and "key" in spec and spec["key"] != guide.get("key")):
            raise ValueError("incomplete_or_missing_skill")
        return turn

    def store(turn, **pin):
        skill = post(client, API + "/onedit/personal-save", **fields(turn["answer"]), **pin)
        return {key:skill[key] for key in ("key", "sha256")}

    if prior_draft is None:
        path = chat()
        for i, text in enumerate(DIALOGUE):
            ask(path, f"source{i+1}", text)
        draft = ask(path, "draft", "이대로 스킬로 만들어줘", dict(draft="conversation") if baseline else None)
        pin = store(draft)
        ask(chat(), "transfer", TRANSFER, pin)
        if baseline:
            return
    else:
        pin = store(prior_draft)
        if prior_draft["step"] == "revise":
            ask(chat(), "reuse", REUSE, pin)
            return
    path = chat()
    edited = ask(path, "edit", CHANGE, dict(draft="edit", **pin))
    other = "solar" if model == "luna" else "luna"
    revised = ask(path, "revise", REFINE, dict(draft="revise", turn=edited["id"]), other)
    updated = store(revised, **pin)
    ask(chat(), "reuse", REUSE, updated)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", required=True)
    parser.add_argument("--baseline", action="store_true", help="Use the conversation menu without later edits")
    replay = parser.add_mutually_exclusive_group()
    replay.add_argument("--repeat", metavar="RUN", help="Repeat edits on an approved synthetic draft from RUN")
    replay.add_argument("--apply", metavar="RUN", help="Reuse an approved revised synthetic skill from RUN")
    parser.add_argument("model", choices=["luna", "solar"])
    parser.add_argument("name", type=str)
    args = parser.parse_args()
    if not args.name.isalnum():
        parser.error("Invalid run name")
    os.umask(0o077)
    for key in list(os.environ):
        if key.startswith(("GALPI_", "CHATNEXT_")) and key != "CHATNEXT_APPROVED_KEY_FILE":
            del os.environ[key]
    out = Path("output/skills-live")
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    prior = None
    if run_name := args.repeat or args.apply:
        if not run_name.isalnum() or args.baseline:
            parser.error("Invalid repeat run")
        source = out / f"{run_name}-{args.model}.jsonl"
        if source.is_symlink():
            parser.error("Expected a local evaluation result")
        stage = ("revise", "revise") if args.apply else ("draft", "conversation")
        with source.open() as report:
            prior = next((r for r in map(json.loads, report) if (r.get("step"), r.get("draft")) == stage
                          and r.get("status") == "completed" and r.get("kind") == "draft"), None)
        if not prior:
            parser.error("Missing draft")
    solar = provider(out / "solar-usage", api_key=os.environ["UPSTAGE_API_KEY"], limit_usd=5)
    with TemporaryDirectory() as root, (out / f"{args.name}-{args.model}.jsonl").open("x") as save:
        site, invite = fixture(Path(root) / "fixture", [(LUNA, Luna()), (SOLAR, solar)])
        with TestClient(site, base_url=HOST, headers={"Origin": HOST}) as c:
            post(c, "/work/account/register", name="가상 사용자", email="author@example.org", code=invite)
            c.headers["X-Galpi-Workspace"] = c.get("/work/session").json()["workspace"]
            run(c, args.model, save, args.baseline, prior)


if __name__ == "__main__":
    main()
