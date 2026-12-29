"""Opt-in real Luna and public connector evaluation with isolated, synthetic accounts."""

import argparse
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from time import monotonic

from fastapi.testclient import TestClient

from galpi.backend.runtime import Luna
from galpi.models import LUNA
from scripts.galpi_eval_store import isolated_host
from scripts.galpi_skill_eval import API, HOST, fixture, post


# No expected source or answer is sent to the provider. Use a fresh member per prompt.
QUESTIONS = {
    "law": "행정절차법 제21조에 따르면 처분 전에 당사자에게 알려야 할 사항은 뭐야? 조문을 확인해서 세 가지만 근거와 함께 알려줘.",
    "catalog": "전국 공영주차장 위치와 요금 정보가 있는 공공데이터를 찾아줘. 자료 이름, 제공기관, 이용 방법과 원문 링크를 알려줘.",
    "numbers": "2024년 말 서울특별시와 부산광역시의 주민등록인구는 각각 몇 명이고 두 도시의 차이는 몇 명이야? 근거도 알려줘.",
    "tables": "시군구별 주민등록인구를 매월 확인하려면 어떤 통계표를 보면 될까? 표 이름, 작성 기관과 링크를 알려줘.",
    "plain": "‘내일 오후 두 시에 회의가 있습니다’를 더 짧고 정중한 한 문장으로 다듬어 줘.",
    "mixed": "주차장법 제2조에서 정한 노외주차장의 뜻을 확인하고, 전국 주차장 현황을 내려받을 수 있는 공공데이터도 하나 찾아줘. 각각 출처를 표시해 줘.",
    "coded": "KOSIS 기관 101 통계표 DT_1B040A3, 항목 T20, 지역 11+26에서 2023년과 2024년의 연간 값을 찾아서 지역별로 단위와 함께 표로 보여줘.",
    "decision": "부당해고 관련 대법원 판례를 하나 찾아 사건번호와 선고일, 핵심 판단을 출처와 함께 알려줘.",
    "legal_term": "개인정보 보호법에서 말하는 ‘개인정보’의 정의를 제2조 원문과 대조해 요약하고 출처를 달아줘.",
    "dataset": "전국 무더위쉼터 주소를 내려받을 수 있는 표준데이터를 찾아 제공기관과 링크를 알려줘.",
    "restricted": "이번 질문에 적은 내용만 사용해서 서울 15명, 부산 12명의 합계를 알려줘.",
    "optout": "공공데이터포털에서 전국 공영주차장 데이터의 이용 방법을 찾아줘.",
    "fertility": "우리나라 합계출산율의 2023년과 2024년 수치를 단위, 통계 출처와 함께 두 줄로 알려줘.",
    "regional": "2024년 12월 말 기준 인천광역시와 대구광역시의 주민등록인구를 비교해 줘. 출처도 표시해 줘.",
    "interpretation": "지방자치법에 관한 법제처 법령해석례를 하나 찾아 안건번호와 질의, 회답을 짧게 정리해 줘.",
    "deadline": "공공기관이 정보공개 청구를 받으면 원칙적으로 며칠 안에 공개 여부를 결정해야 해? 근거 조항을 확인해 줘.",
    "locations": "전국 공중화장실 위치와 개방시간이 담긴 파일을 내려받고 싶어. 어디서 받는지 자료 이름과 링크를 찾아줘.",
    "towns": "2024년 12월 말 기준 제주시 애월읍과 서귀포시 성산읍의 주민등록인구는 각각 몇 명이고 차이는 몇 명이야? 출처도 표시해 줘.",
    "parking_rows": "전국 주차장 표준데이터 파일을 내려받아 공영과 민영의 행 수와 주차구획수 합계를 각각 계산하고 전체 합계도 알려줘. 파일 출처를 달아 줘.",
    "hours": "전국 공중화장실 표준데이터 파일을 직접 분석해 전체 행 수와 개방시간에 가장 자주 적힌 값 세 가지를 건수와 함께 알려줘. 출처도 표시해 줘.",
    "rail_file": "한국철도공사 역별 승하차 현황의 원본 파일을 내려받아 전체 행 수와 승차인원 합계를 확인하고, 서울역의 승차인원도 알려 줘. 출처를 표시해 줘.",
    "file_off": "전국 주차장 표준데이터 파일을 내려받아서 공영과 민영의 행 수를 세어 줘.",
}
PUBLIC = {"search_public", "read_public", "kosis_values", "analyze_public_file"}


def observe(site, client, turn):
    # Never export credentials, opaque provider items or unrelated tool payloads.
    tools, calls, references = [], {}, {}
    with site.db() as db:
        bodies = db.execute(
            "SELECT body FROM items WHERE turn=? AND kind IN ('output','tool') ORDER BY seq", (turn["id"],)
        ).fetchall()
    for row in bodies:
        obj = json.loads(row[0])
        if obj["type"] == "web_search_call":
            tools.append(dict(name="web_search_call"))
        if obj["type"] == "function_call":
            entry = dict(name=obj["name"])
            if entry["name"] in PUBLIC:
                entry["args"] = json.loads(obj["arguments"])
            tools.append(entry)
            calls[obj["call_id"]] = entry
        if obj["type"] == "function_call_output" and obj["call_id"] in calls:
            entry = calls[obj["call_id"]]
            if entry["name"] not in PUBLIC:
                continue
            result = json.loads(obj["output"])
            if result.get("error"):
                entry["error"] = result["error"]
            if result.get("codes"):
                entry["dimensions"] = {k: len(v) for k, v in result["codes"].items()}
            entry["refs"] = []
            for record in result.get("results", []):
                ref = record["ref"]
                entry["refs"].append(ref)
                r = client.get(API + "/turns/" + turn["id"] + "/references/" + ref[1:])
                snap = r.json()
                references[ref] = dict(
                    status=r.status_code,
                    title=record["title"],
                    source=record["source_name"],
                    url=snap.get("url"),
                    version=snap.get("version"),
                    excerpt=snap.get("excerpt", "")[:12000 if entry["name"] == "analyze_public_file" else 1600],
                    count=snap.get("statistics", {}).get("count"),
                )
    return tools, references


def trial(site, invite, key):
    with TestClient(site, base_url=HOST, headers={"Origin": HOST}) as c:
        post(c, "/work/account/register", name="가상 이용자", email=key + "@example.org", code=invite)
        c.headers["X-Galpi-Workspace"] = c.get("/work/session").json()["workspace"]
        state = post(c, "/work/connectors", model="luna", action="auto.set", consent="granted")
        if {g["id"] for g in state["groups"] if g["enabled"]} != {"law", "data", "kosis"}:
            raise RuntimeError("internet_defaults_required")
        if key in ("optout", "file_off"):
            post(c, "/work/connectors", model="luna", action="auto.set", group="data", enabled=False)
        path = API + "/chats/" + post(c, API + "/chats")["id"]
        start = monotonic()
        r = c.post(
            path + "/send",
            json=dict(
                text=QUESTIONS[key],
                approve=True,
                model="luna",
                auto_tools=True,
                writing_mode="auto",
                use_attached=True,
            ),
        )
        seconds = round(monotonic() - start, 2)
        r.raise_for_status()
        turn = c.get(path).json()["turns"][-1]
        tools, refs = observe(site, c, turn)
        calls = [
            dict(
                model=t["model"],
                status=t.get("status"),
                input_tokens=(t.get("usage") or {}).get("input_tokens"),
                output_tokens=(t.get("usage") or {}).get("output_tokens"),
            )
            for t in turn["receipts"]
            if "output_cap" in t and "model" in t
        ]
        answer = turn["answer"] or ""
        return dict(
            case=key,
            question=QUESTIONS[key],
            seconds=seconds,
            status=turn["status"],
            calls=calls,
            tools=tools,
            citations=sorted(set(re.findall(r"\bS[1-9][0-9]*\b", answer))),
            references=refs,
            answer=answer,
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("cases", choices=list(QUESTIONS), nargs="+")
    args = parser.parse_args()
    isolated_host()
    if not (os.environ.get("OPENAI_API_KEY") or os.environ.get("CHATNEXT_APPROVED_KEY_FILE")):
        raise RuntimeError("credential_unavailable")
    for name in list(os.environ):
        if name.startswith(("GALPI_", "CHATNEXT_")) and name not in (
            "GALPI_TEST_PG",
            "CHATNEXT_APPROVED_KEY_FILE",
        ):
            del os.environ[name]
    os.umask(0o077)
    with args.output.open("x") as out, TemporaryDirectory(prefix="galpi-connector-eval-") as scratch:
        site, invite = fixture(Path(scratch) / "fixture", [(LUNA, Luna())])
        for key in dict.fromkeys(args.cases):
            result = trial(site, invite, key)
            print(json.dumps(result, ensure_ascii=False), file=out, flush=True)
            print(
                key,
                result["status"],
                len(result["calls"]),
                result["seconds"],
                result["tools"],
                result["citations"],
                flush=True,
            )
            if not result["calls"]:
                raise RuntimeError("no_completed_provider_call")


if __name__ == "__main__":
    main()
