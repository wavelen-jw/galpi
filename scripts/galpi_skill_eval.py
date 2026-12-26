"""Opt-in live evaluation. Synthetic Galpi accounts, fresh chats and real adapters only."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
import httpx2
from fastapi.testclient import TestClient

from galpi.backend.runtime import Luna
from galpi.core.solar import provider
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


def post(client, path, **data):
    r = client.post(path, json=data)
    r.raise_for_status()
    return r.json()


def setup(site, invite, stack, case):
    def register(name):
        c = TestClient(site, base_url=HOST, headers={"Origin": HOST})
        stack.callback(c.close)
        post(c, "/work/account/register", name="가상 사용자", email=name+"@example.org", code=invite)
        c.headers["X-Galpi-Workspace"] = c.get("/work/session").json()["workspace"]
        return c

    author, user = register("author"), register("reader")
    keys = {}
    for name, (title, description, prompt, docs) in SKILLS.items():
        if name == "bike" and case != "bike":
            continue
        if name == "inventory" and case not in ("inventory", "plain"):
            continue
        shared = name in ("library", "refund", "hidden", "bike")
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


def observe(send, keys, trace):
    # Observe serialized requests. Do not retain headers, raw messages or provider reasoning.
    async def measured(client, request, **options):
        if request.url.path in ("/v1/responses", "/v1/chat/completions"):
            payload = json.loads(request.content)
            tools = [t.get("function", t) for t in payload.get("tools", [])]
            menu = next((t for t in tools if t.get("name") == "writing_method"), None)
            offered = menu["parameters"]["properties"]["method"]["enum"] if menu else []
            data = json.dumps(payload.get("input", payload.get("messages")), ensure_ascii=False)
            trace.append(dict(model=payload["model"], cap=payload.get("max_tokens", payload.get("max_output_tokens")),
                              offered=[keys.get(k, k) for k in offered],
                              prompts=[k for k, v in SKILLS.items() if v[2] in data],
                              opaque=any(w in data for w in ('"encrypted_content"', '"reasoning_content"'))))
        return await send(client, request, **options)
    return measured


def evaluate(root, adapters, model, case, save):
    os.environ.update(GALPI_HOME=str(root), GALPI_PREVIEW_DIR=str(Path.cwd()), GALPI_WORK_DB="sqlite",
                      CHATNEXT_PREVIEW_EXAMPLES=str(root / "empty.json"), CHATNEXT_PREVIEW_ARCHIVE=str(root / "empty.json"),
                      CHATNEXT_ARCHIVE_ACCESS_FILE=str(root / "access.json"), CHATNEXT_DATA=str(root / "preview"),
                      GALPI_WORK_DATA=str(root / "work"), CHATNEXT_EMBEDDING="lexical",
                      GALPI_CHAT_TIMING="0", GALPI_ONEDIT_HOST_ORIGIN=HOST, GALPI_ONEDIT_EDITOR_ORIGIN="https://editor.galpi.test")
    invite = initialize()["invite"]
    site = create_site(bindings=adapters)
    with ExitStack() as stack:
        c, keys = setup(site, invite, stack, case)
        path = API+"/chats/"+post(c, API+"/chats")["id"]
        trace = []
        for cls in {httpx.AsyncClient, httpx2.AsyncClient}:
            stack.enter_context(patch.object(cls, "send", observe(cls.send, keys, trace)))
        parent = None
        for i, question in enumerate(CASES[case]):
            trace.clear()
            active = model if i % 2 == 0 else ("luna" if model == "solar" else "solar")
            data = dict(text=question, approve=True, parent=parent, model=active, auto_tools=True,
                        use_attached=True, writing_mode="off" if case in ("off", "plain") else "auto")
            if case == "library" and i == 1:
                data["target"] = parent
            r = c.post(path+"/send", json=data)
            r.raise_for_status()
            event = [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")][-1]
            turn = c.get(path).json()["turns"][-1]
            parent = turn["id"]
            calls, used, tools = [], [], []
            for receipt in turn["receipts"]:
                if "output_cap" in receipt and "model" in receipt:
                    calls.append({k: receipt.get(k) for k in ("model", "output_cap", "status", "incomplete_reason")}
                                 | {k: (receipt.get("usage") or {}).get(k) for k in ("input_tokens", "output_tokens")})
                if "name" in receipt:
                    tools.append([receipt["name"], receipt.get("outcome")])
                for skill in receipt.get("writingSkills", []) + ([receipt["writingSkill"]] if receipt.get("writingSkill") else []):
                    used.append(keys.get(skill["key"], skill["key"]))
            result = dict(case=case, step=i, model=active, status=turn["status"], answer=turn["answer"],
                          used=used, calls=calls, wire=trace, tools=tools,
                          linked=any(r.get("writingSource") for r in turn["receipts"]))
            if turn["status"] != "completed":
                result["error"] = event.get("value", {}).get("error")
            print(json.dumps(result, ensure_ascii=False), file=save, flush=True)
            print(case, i, active, turn["status"], used, [t["cap"] for t in trace], result.get("error"), flush=True)
            if turn["status"] != "completed":
                break


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--live", action="store_true", required=True)
    p.add_argument("model", choices=["luna", "solar"])
    p.add_argument("name", type=str)
    p.add_argument("cases", nargs="*")
    args = p.parse_args()
    if not args.name.isalnum() or set(args.cases) - CASES.keys():
        p.error("Unknown case or run name")
    os.umask(0o077)
    for k in list(os.environ):
        if k.startswith(("GALPI_", "CHATNEXT_")) and k != "CHATNEXT_APPROVED_KEY_FILE":
            del os.environ[k]
    out = Path("output/skills-live")
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    solar = provider(out / "solar-usage", api_key=os.environ["UPSTAGE_API_KEY"], limit_usd=5)
    with (out / f"{args.name}-{args.model}.jsonl").open("x") as save:
        for case in args.cases or CASES:
            with TemporaryDirectory() as path:
                evaluate(Path(path) / "fixture", [(LUNA, Luna()), (SOLAR, solar)], args.model, case, save)


if __name__ == "__main__":
    main()
