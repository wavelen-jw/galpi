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
    "versions": "행정절차법 제21조가 2018년 1월 1일과 2024년 12월 31일에 어떻게 달랐는지 두 시행본의 바뀐 문구를 대조해 줘.",
    "previous": "행정절차법 제21조를 직전 시행본과 비교해서 달라진 점이 있는지 확인해 줘. 두 시행일을 적어 줘.",
    "articles": "행정절차법에서 처분의 사전 통지를 다룬 조문을 찾아 조 번호와 내용을 근거와 함께 알려 줘.",
    "linked_case": "행정절차법 제21조를 참조한 대법원 판례 하나를 찾아, 그 조문의 내용과 판결의 핵심을 연결해 설명해 줘. 사건번호와 출처를 달아 줘.",
    "linked_interp": "행정절차법 제22조와 관련된 법제처 해석례를 찾아 조문과 회답의 관계를 안건번호와 함께 정리해 줘.",
    "regions": "전국 주차장 현황 파일에서 공영만 골라 주소 기준으로 시도별 주차장 건수와 주차구획수 합계를 비교해 줘. 지역을 못 찾은 건수와 자료 기준일 범위도 알려 줘.",
    "clean": "전국 공중화장실 표준데이터를 열어서 행 수와 완전히 같은 중복 행 수, 주소를 기준으로 시도를 구분하기 어려운 행 수를 확인해 줘.",
    "two_files": "전국 주차장과 공중화장실 표준데이터 파일에서 각각 서울과 부산의 등록 행 수를 주소 기준으로 집계해서 두 파일의 차이를 표로 보여줘. 자료별 기준일과 출처도 적어 줘.",
    "series": "2022년부터 2024년까지 매년 말 서울과 부산의 주민등록인구, 전년 말 대비 증감 인원과 증감률을 표로 비교해 줘. 첫해는 기준으로만 쓰고 출처도 밝혀 줘.",
    "months": "2024년 10월부터 12월까지 대구와 인천의 월말 주민등록인구와 두 지역의 월별 격차를 알려 줘. 단위와 근거도 적어 줘.",
    "provinces": "2024년 12월 기준 전국 17개 시도별 주민등록인구를 표로 정리해 줘. 전국 합계는 별도로 계산하지 말고 출처를 붙여 줘.",
    "law_file": "주차장법 제2조의 노외주차장 정의를 확인하고, 전국 주차장 표준데이터에서 주차장유형이 노외인 행을 직접 세어 줘. 각각 출처를 적어 줘.",
    "law_stats": "주민등록법 제6조가 정한 등록 대상과 2024년 12월 서울·부산의 주민등록인구를 각각 근거와 함께 설명해 줘. 법 조문과 수치의 출처를 구분해 줘.",
    "rate": "서울과 부산에서 주민등록인구 1만 명당 공영주차장 수를 비교해 줘. 전국 주차장 파일의 주소별 공영 행 수와 2024년 12월 인구를 써서 계산하고 기준시점 차이와 근거를 밝혀 줘.",
    "rate_other": "전국 공중화장실 표준데이터 파일의 주소로 대구와 인천의 행 수를 세고 2024년 말 주민등록인구 10만 명당 몇 건인지 비교해 줘. 자료별 기준일과 출처를 달아 줘.",
    "triple": "주차장법 제2조의 노외주차장 뜻과 전국 주차장 표준데이터의 노외 행 수, 2024년 12월 전국 주민등록인구를 각각 확인해서 근거와 함께 세 줄로 정리해 줘.",
    "triple_ratio": "주차장법 제2조의 노외주차장 정의를 확인해 줘. 전국 주차장 파일에서 서울과 부산의 노외 행 수를 주소로 구분하고 2024년 12월 주민등록인구 1만 명당 몇 건인지 비교해 줘. 기준일 차이와 각 출처도 보여줘.",
    "draft_only": "‘법령과 통계 자료는 금요일까지 제출해 주세요’라는 문장을 정중한 협조 요청으로 한 문장만 다듬어 줘.",
    "no_stats": "주민등록인구 10000명당 공영주차장 개수를 구하는 엑셀 수식을 알려줘. A2는 인구, B2는 주차장 수야. 실제 자료 검색은 필요 없어.",
    "own_file": "내가 작성해 첨부한 주차장 현황 파일만 사용해서 주차장 수를 집계해 줘. 첨부가 없으면 알려 줘.",
    "implicit_file": "전국 공중화장실 현황 파일에서 시도별로 몇 행인지 주소 기준으로 집계해서 서울과 부산만 알려 줘.",
}
PUBLIC = {"search_public", "read_public", "kosis_values", "analyze_public_file", "consult_law", "compare_public"}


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
            if entry["name"] == "compare_public" and result.get("rows"):
                entry["comparison"] = result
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
                    excerpt=snap.get("excerpt", "")[:1600 if entry["name"] == "search_public" else 12000],
                    count=snap.get("statistics", {}).get("count"),
                )
    return tools, references


class ObservedLuna(Luna):
    """Trace available public actions without storing the provider's input."""

    def __init__(self):
        super().__init__()
        self.menus = []

    def stream(self, inputs, tools, final, cap, **kwargs):
        self.menus.append([] if final else [t["name"] for t in tools if t.get("name") in PUBLIC])
        return super().stream(inputs, tools, final, cap, **kwargs)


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
        end = [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")][-1]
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
        # Public web links can contain a server-issued session suffix.
        answer = re.sub(r"(?i);jsessionid=[a-z0-9._~-]+", "", turn["answer"] or "")
        return dict(
            case=key,
            question=QUESTIONS[key],
            seconds=seconds,
            status=turn["status"],
            error=(end.get("value") or {}).get("error") if isinstance(end.get("value"), dict) else None,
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
        # A disposable installation per small batch keeps the public site's
        # normal registration limits intact. Each prompt still gets a new account.
        for index, key in enumerate(dict.fromkeys(args.cases)):
            if index % 10 == 0:
                model = ObservedLuna()
                site, invite = fixture(Path(scratch) / f"fixture-{index}", [(LUNA, model)])
            model.menus.clear()
            result = trial(site, invite, key)
            result["public_menus"] = model.menus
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
