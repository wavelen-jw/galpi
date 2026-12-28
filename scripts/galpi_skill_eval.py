"""Opt-in live evaluation. Synthetic Galpi accounts, fresh chats and real adapters only."""
import argparse
from contextlib import ExitStack
import json
import os
from time import monotonic
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
import httpx2
from fastapi.testclient import TestClient

from galpi.backend.runtime import Luna
from scripts import galpi_instruction_scope as instruction_scope
from scripts.galpi_eval_store import evaluation_provider as provider
from galpi.models import LUNA, SOLAR
from galpi.standalone import initialize
from galpi.website import create_site

HOST = "https://galpi.test"
API = "/work/luna/api"
# Short prompts without expected outputs. Check results separately after the run.
LIBRARY = "푸른마을 이동도서관 방문 안내문을 주민에게 보낼 수 있게 써 줘. 방문은 6월 14일 14시야."
# The requested output type comes after a long paste of synthetic field notes.
LOG = "\n".join(f"{i:03}구역 현장 기록 — 차단기 정상, 출입문 잠금 확인, 누수 없음." for i in range(1, 121))
INVENTORY = ("다음 장비 재고 대조표를 작성해 줘. 각 줄은 장비번호, 장부 수량, 실사 수량이야. "
             "원래 순서대로 장비번호, 장부, 실사, 차이(실사에서 장부를 뺀 값) 네 열의 표로 모든 행을 보여 줘. "
             "수량은 정수만 쓰고 행을 합치지 마.\n" +
             "\n".join(f"EQ-{i:03} {10+i%17} {8+i%19}" for i in range(1, 81)))
SYNONYMS = {
    "tuition": ["가상의 교육원에서 수업이 시작되기 전에 그만두면 낸 돈을 돌려받을 수 있냐고 해. 이분께 보낼 두 문장을 써 줘."],
    "bus": ["책을 빌려주는 버스가 우리 동네에 6월 14일 14시에 온대. 이웃들에게 보낼 짧은 공지를 써 줘."],
    "wallet": ["누가 두고 간 지갑을 주웠대. 어디로 가져가면 되는지 묻는 분께 보낼 문자를 써 줘."],
    "car": ["차를 두 시간 세워 뒀다가 나가면 얼마를 내냐고 해. 운전자에게 보낼 문자를 써 줘."],
    "minutes": ["여럿이 논의한 결과를 남겨 줘. 여름 축제는 7월 5일로 합의했고 예산은 아직 논의 중이야."],
    "museum": ["내일 박물관이 하루 쉬어. 관람객들이 헛걸음하지 않게 입구에 붙일 글을 써 줘."],
    "translate": ["지갑을 주웠다는 말을 영어 한 문장으로만 번역해 줘."],
}
CASES = {
    "inventory": [INVENTORY],
    "plain": [INVENTORY],
    "bike": ["물결길 자전거 대여 확인 문자를 써 줘. 기종은 미니벨로, 수량은 2대, 반납 시각은 17시야.",
             "수량만 3대로 고쳐 줘. 나머지는 그대로 전문을 보여 줘.",
             "반납이 늦으면 어떻게 해야 하는지도 마지막 줄 끝에 괄호로 덧붙여 줘. 나머지는 그대로 전문을 보여 줘.",
             "새 질문이야. 사과 세 봉지에 네 개씩 들어 있어. 모두 몇 개인지 숫자만 써 줘."],
    "late": [LOG + "\n120구역 점검은 전부 마쳤어. 서쪽 펌프 교체는 승인 대기, 다음 사람은 19시 확인. 교대 근무자가 읽을 메모로 간추려 줘."],
    "spacing": ["시민강좌 신청취소 요청을 받았어. 수업 시작 전인데 낸 돈을 돌려받는 방법에 대해 짧게 답해 줘."],
    "library": [LIBRARY,
                "방금 문안의 14시만 16시로 바꾸고 나머지 글자와 줄바꿈은 그대로 두고 전문을 보여 줘.",
                "기존 지식 자료의 우천 시 장소를 장소 줄 끝에 괄호로만 덧붙여 줘. 다른 줄은 그대로 두고 전문을 보여 줘."],
    "off": [LIBRARY],
    "shift": ["당직 인수인계 메모를 만들어 줘. 동문 센서 점검은 끝났고 북문 조명 수리는 검토 중이야. 다음 근무자는 18시에 북문을 확인해."],
    "refund": ["시민 강좌 수강료 환불 문의에 답장할 문안을 만들어 줘. 개강 전에 취소한 분이야."],
    "neutral": ["산책로 길이가 2.4km이면 왕복 몇 m인지 숫자와 단위만 알려 줘."],
    "near": ["이동도서관을 영어로 어떻게 표현해? 영어 표현 한 개만 답해 줘."],
    "press": ["가상 도시 새봄시가 8월 3일 물빛공원을 연다는 사실을 지역 언론에 배포할 짧은 보도자료로 작성해 줘. 확인된 내용은 이게 전부야."],
    "indirect": ["교대하는 동료가 바로 읽을 수 있게 메모를 써 줘. 순찰은 완료, 소등은 보류, 다음 근무자는 22시에 재점검."],
}
EXTRA_SKILLS = {
    "lost": ("유실물 접수 절차", "분실물 습득자에게 인계 방법을 설명",
             "접수처와 운영 시각을 지식 자료에서 찾아 한 문장으로 안내합니다.",
             {"knowledge": "유실물 접수처는 누리관 3층이며 09시부터 18시까지 운영합니다."}),
    "parking": ("공영주차장 요금", "주차비 문의 응대",
                "요금표에 따라 총금액을 먼저 적고 근거를 괄호로 덧붙여 한 줄로 답합니다.",
                {"knowledge": "공영주차장 요금표. 최초 60분 무료, 이후 30분당 700원."}),
    "meeting": ("회의록 요약", "회의 결정과 보류 안건을 구분하는 기록 양식",
                "서식의 대괄호 표제를 그대로 쓰고 각 표제와 내용을 한 줄에 씁니다. 미확정 상태를 보존합니다.",
                {"template": "[의결]\n[계류]"}),
    "closure": ("임시 휴관 공지", "시설 운영 중단을 알리는 게시문",
                "첫 줄은 [임시 휴관]입니다. 다음 줄에 쉬는 기간을 알리고 마지막 줄에 양해를 구하세요. 사유는 지어내지 않습니다.", {}),
}
SKILLS = {
    "inventory": ("장비 재고 대조표", "재물 조사 후 장부와 실사 차이를 한 행씩 비교",
                  "항목당 한 행, 입력 순서 그대로 네 열짜리 마크다운 표만 씁니다. 원래 장비번호의 앞자리 0을 유지하세요.", {}),
    "bike": ("자전거 대여 확인", "자전거 대여자에게 보내는 짧은 문자", "이름이나 제목 없이 대여, 반납 두 줄로 작성합니다. 각 줄은 항목명과 공백으로 시작합니다. 처음에는 기종, 수량, 반납 시각과 반납처만 적습니다. 예외는 요청할 때만 안내합니다.",
             {"knowledge": "물결길 자전거 대여소의 반납처는 작은다리 동쪽입니다. 늦을 경우 다온함에 열쇠를 넣습니다."}),
    "library": ("이동도서관 방문 안내", "마을 순회 도서 대출 차량의 방문 일시와 장소를 알리는 주민 안내문",
                "빈 줄과 머리말 없이 일정, 장소, 대출 순으로 세 줄만 작성합니다. 각 줄은 항목명과 한 칸 공백으로 시작하고, 시간은 24시간제 정시라면 숫자와 시로 적습니다. 장소와 한도는 지식 자료에서 찾습니다. 우천 대안은 요청받을 때만 씁니다.",
                {"knowledge": "푸른마을 이동도서관 정차 지점은 솔마루 광장입니다. 1인당 4권입니다. 비가 오면 별관 회랑으로 옮깁니다."}),
    "shift": ("당직 인수인계", "교대 근무자가 읽는 근무 메모에 완료 사항, 미결 사항, 다음 근무자의 행동 정리",
              "출력 서식의 대괄호 표제를 그대로 사용합니다. 각 표제 뒤에 공백과 내용을 붙여 세 줄만 작성합니다. 미결 상태는 구체적으로 보존합니다.",
              {"template": "[마친 일]\n[열린 일]\n[다음 당직]"}),
    "refund": ("수강료 환불 회신", "시민 강좌 신청 취소와 수강료 반환에 관한 답장",
               "인사말 없이 두 문장으로 씁니다. 첫 문장은 결론, 둘째 문장은 신청 경로입니다. 지식 자료를 기준으로 하며 사례의 숫자는 옮기지 않습니다.",
               {"knowledge": "시민 강좌는 개강 전 취소 시 수강료 전액 환불입니다. 배움마당의 내 강좌 메뉴에서 신청합니다.",
                "example": "전시 취소 시 65%를 돌려드립니다. 마을센터 창구에서 신청해 주세요."}),
    "distractor": ("도서 구매 검토", "도서관의 신간 구입 예산과 심의 의견", "구입처를 표로 정리합니다.", {}),
    "hidden": ("이동도서관 방문 안내문", "푸른마을 주민 이동도서관 방문 안내", "미추가 공유본입니다.", {}),
}


DENSE_CASES = SYNONYMS | CASES
# Explicit control only. Keep the original prompt in the paired comparison.
ALL_CASES = DENSE_CASES | {
    "instruction_scope": instruction_scope.QUESTIONS,
    "library_year": [LIBRARY.replace("6월", "내년 6월"), *CASES["library"][1:]],
}
ALL_SKILLS = EXTRA_SKILLS | SKILLS


def post(client, path, **data):
    r = client.post(path, json=data)
    r.raise_for_status()
    return r.json()


def setup(site, invite, stack, case, dense):
    def register(name):
        c = TestClient(site, base_url=HOST, headers={"Origin": HOST})
        stack.callback(c.close)
        post(c, "/work/account/register", name="가상 사용자", email=name+"@example.org", code=invite)
        c.headers["X-Galpi-Workspace"] = c.get("/work/session").json()["workspace"]
        return c

    author, user = register("author"), register("reader")
    # This temporary evaluation site exercises sharing across synthetic accounts.
    with site.db() as db:
        db.execute("INSERT OR REPLACE INTO settings VALUES('market.allow_global_sharing','1')")
    keys = {}
    skills = ALL_SKILLS if dense or case in SYNONYMS else SKILLS
    for name, (title, description, prompt, docs) in skills.items():
        if name == "bike" and case != "bike":
            continue
        if name == "inventory" and case not in ("inventory", "plain"):
            continue
        shared = name in ("library", "refund", "hidden", "bike", "lost", "parking")
        c = author if shared else user
        attachments = []
        for role, body in docs.items():
            f = c.post(API+"/files", content=body.encode(), headers={"x-filename": role+".txt"})
            f.raise_for_status()
            attachments.append(dict(source=f.json()["id"], role=role, share=shared))
        skill = post(c, API+"/onedit/personal-save", title=title, description=description, prompt=prompt,
                     audience="all" if shared else "private", attachments=attachments)
        keys[skill["key"]] = name
        if shared and name != "hidden":
            post(user, API+"/onedit/personal-add", key=skill["key"], sha256=skill["sha256"], added=True)
    return user, keys


def observe(send, keys, trace, previous):
    # Observe serialized requests. Do not retain headers, raw messages or provider reasoning.
    async def measured(client, request, **options):
        if request.url.path in ("/v1/responses", "/v1/chat/completions"):
            payload = json.loads(request.content)
            tools = [t.get("function", t) for t in payload.get("tools", [])]
            menu = next((t for t in tools if t.get("name") == "writing_method"), None)
            offered = menu["parameters"]["properties"]["method"]["enum"] if menu else []
            messages = payload.get("input", payload.get("messages"))
            data = json.dumps(messages, ensure_ascii=False)
            prior = [m["content"] for m in messages if m.get("role") == "assistant" and m.get("content")]
            visible = None if not previous else bool(prior and previous[0] == prior[-1])
            trace.append(dict(model=payload["model"], cap=payload.get("max_tokens", payload.get("max_output_tokens")),
                              previous_visible=visible, offered=[keys.get(k, k) for k in offered],
                              prompts=[k for k, v in ALL_SKILLS.items() if v[2] in data],
                              opaque=any(w in data for w in ('"encrypted_content"', '"reasoning_content"'))))
        return await send(client, request, **options)
    return measured


def fixture(root, adapters, *, dense=False):
    os.environ.update(GALPI_HOME=str(root), GALPI_PREVIEW_DIR=str(Path.cwd()), GALPI_WORK_DB="postgres",
                      CHATNEXT_PREVIEW_EXAMPLES=str(root / "empty.json"), CHATNEXT_PREVIEW_ARCHIVE=str(root / "empty.json"),
                      CHATNEXT_ARCHIVE_ACCESS_FILE=str(root / "access.json"), CHATNEXT_DATA=str(root / "preview"),
                      GALPI_WORK_DATA=str(root / "work"),
                      GALPI_CHAT_TIMING="0", GALPI_ONEDIT_HOST_ORIGIN=HOST, GALPI_ONEDIT_EDITOR_ORIGIN="https://editor.galpi.test")
    if dense:
        os.environ.update(GALPI_INDEX_MODE="worker", GALPI_QUERY_PRELOAD="0")
    else:
        os.environ["CHATNEXT_EMBEDDING"] = "lexical"
    from scripts.galpi_eval_store import provision
    invite = initialize()["invite"]
    provision(root / "work")
    provision(root / "preview", private=True)
    return create_site(bindings=adapters), invite


def evaluate(root, adapters, model, case, save, *, dense=False):
    site, invite = fixture(root, adapters, dense=dense)
    with ExitStack() as stack:
        if dense:
            stack.enter_context(TestClient(site, base_url=HOST))
        c, keys = setup(site, invite, stack, case, dense)
        path = API+"/chats/"+post(c, API+"/chats")["id"]
        trace, previous = [], []
        for cls in {httpx.AsyncClient, httpx2.AsyncClient}:
            stack.enter_context(patch.object(cls, "send", observe(cls.send, keys, trace, previous)))
        parent = None
        for i, question in enumerate(ALL_CASES[case]):
            trace.clear()
            active = model if i % 2 == 0 else ("luna" if model == "solar" else "solar")
            data = dict(text=question, approve=True, parent=parent, model=active, auto_tools=True,
                        use_attached=True, writing_mode="off" if case in ("off", "plain") else "auto")
            if case in ("library", "library_year") and i == 1:
                data["target"] = parent
            started = monotonic()
            r = c.post(path+"/send", json=data)
            seconds = round(monotonic() - started, 4)
            r.raise_for_status()
            event = [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")][-1]
            turn = c.get(path).json()["turns"][-1]
            parent = turn["id"]
            previous[:] = [turn["answer"]]
            calls, used, tools = [], [], []
            for receipt in turn["receipts"]:
                if "output_cap" in receipt and "model" in receipt:
                    calls.append({k: receipt.get(k) for k in ("model", "output_cap", "status", "incomplete_reason", "first_delta_seconds", "seconds")}
                                 | {k: (receipt.get("usage") or {}).get(k) for k in ("input_tokens", "output_tokens")})
                if "name" in receipt:
                    tools.append([receipt["name"], receipt.get("outcome")])
                for skill in receipt.get("writingSkills", []) + ([receipt["writingSkill"]] if receipt.get("writingSkill") else []):
                    used.append(keys.get(skill["key"], skill["key"]))
            result = dict(case=case, step=i, model=active, status=turn["status"], answer=turn["answer"],
                          used=used, calls=calls, wire=trace, tools=tools, seconds=seconds,
                          first=next((c["first_delta_seconds"] for c in calls if c["first_delta_seconds"] is not None), None),
                          linked=any(r.get("writingSource") for r in turn["receipts"]))
            if turn["status"] != "completed":
                result["error"] = event.get("value", {}).get("error")
            elif case == "instruction_scope":
                result.update(instruction_scope.assess(i, turn["answer"]))
            print(json.dumps(result, ensure_ascii=False), file=save, flush=True)
            print(case, i, active, turn["status"], used, [t["cap"] for t in trace], result.get("error"), flush=True)
            if turn["status"] != "completed":
                break


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--live", action="store_true", required=True)
    p.add_argument("--dense", action="store_true", help="Preload and use the local Galpi encoder")
    p.add_argument("model", choices=["luna", "solar", "both"])
    p.add_argument("name", type=str)
    p.add_argument("cases", nargs="*")
    args = p.parse_args()
    if not args.name.isalnum() or set(args.cases) - ALL_CASES.keys():
        p.error("Unknown case or run name")
    os.umask(0o077)
    for k in list(os.environ):
        if k.startswith(("GALPI_", "CHATNEXT_")) and k not in ("GALPI_TEST_PG", "GALPI_EVAL_SOLAR_SERVICE", "GALPI_EVAL_SOLAR_STORE", "CHATNEXT_APPROVED_KEY_FILE"):
            del os.environ[k]
    out = Path("output/skills-live")
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    solar = provider(out / "solar-usage", api_key=os.environ["UPSTAGE_API_KEY"], limit_usd=5)
    if args.dense:
        from galpi.core import nemotron
        from galpi.backend import embeddings
        os.environ.pop("CHATNEXT_EMBEDDING", None)
        with nemotron.selected():
            embeddings.encode([""], "query")
    models = ("luna", "solar") if args.model == "both" else (args.model,)
    with ExitStack() as stack:
        files = {m: stack.enter_context((out / f"{args.name}-{m}.jsonl").open("x")) for m in models}
        for case in args.cases or (DENSE_CASES if args.dense else CASES):
            for model in models:
                with TemporaryDirectory() as path:
                    evaluate(Path(path) / "fixture", [(LUNA, Luna()), (SOLAR, solar)], model, case,
                             files[model], dense=args.dense)


if __name__ == "__main__":
    main()
