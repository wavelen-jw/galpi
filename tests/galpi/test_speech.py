"""Speaking time is a delivery hint and a receipt, never part of the manuscript."""
from types import SimpleNamespace

import pytest

from galpi.backend.store import digest
from galpi.writing import speech
from galpi.writing.lookup import Lookup


def source(text):
    return dict(blocks=[], passages=[dict(body=text)])


@pytest.mark.parametrize("text,seconds", [
    ("군수는 초청 내빈으로 90초 축사.", 90), ("직원 대상. 2분 배정.", 120),
    ("구청장 90초 여는 말씀", 90), ("시장 60초 동안 인사", 60),
    ("90초 동안 시범 사업을 소개", 90), ("발언 시간:1분 30초", 90),
    ("두 분의 말씀. 오전 10시 30분 개회, 인사말 2분", 120),
    ("행사 30분. 질의응답 10분. 참석자 52분", None),
    ("축사 2분, 환영사 3분", None), ("축사 2~3분", None), ("인사말 0초", None),
])
def test_source_time(text, seconds):
    assert speech.allocation("첨부로 말씀자료 작성", [source(text)]) == seconds


def test_request_and_locality():
    docs = [source("행사계획에 90초 축사")]
    assert speech.allocation("2분 정책 발표 원고", docs) == 120
    assert speech.allocation("90초 대신 1분으로 써 줘", docs) == 60
    assert speech.allocation("1분 30초로 줄여줘", []) == 90
    assert speech.allocation("첨부로 작성", [dict(passages=docs[0]["passages"])]) is None
    assert speech.allocation("오전 10시 30분 축사", []) is None
    assert speech.allocation("축사 2분, 인사 3분", docs) is None


def test_guide_only_on_full_spoken_delivery():
    proof = dict(style="spoken", delivery="document")
    enhanced = speech.apply("원래 지침", proof, "90초 축사", [])
    assert "375~412자" in enhanced and enhanced.endswith("원래 지침")
    assert proof["deliveredSha256"] == digest(enhanced.encode())
    assert proof["speechTarget"] == 90
    assert speech.apply(enhanced, proof, "90초 축사", []) == enhanced
    for q in ("90초 축사 400자로", "1분 축사 세 문장으로", "1분 축사 첫 문단만 고쳐줘", "축사"):
        assert speech.apply("본문", dict(style="spoken", delivery="document"), q, []) == "본문"
    for style, delivery in [("spoken", "revision"), ("spoken", "multiple"), ("press", "document"), ("public-report", "document")]:
        skip = dict(style=style, delivery=delivery)
        assert speech.apply("본문", skip, "90초 축사", []) == "본문"
        speech.record([dict(writingSkill=skip)], "본문")
        assert "speechTarget" not in skip and "speechTime" not in skip


def test_auto_reads_only_this_attachment():
    lookup = Lookup(scoped=True, concise=True)
    lookup.offer(None, {}, None)
    lookup.annotate([SimpleNamespace(records=[source("축사 4분")]),
                     SimpleNamespace(records=[source("축사 60초")])])
    result = lookup.read({"method": "speaking-notes"})
    assert "250~275자" in result["guidance"]
    assert next(iter(lookup.returned.values()))["speechTarget"] == 60


def test_estimate_excludes_formatting_and_sources_without_target():
    proof = dict(style="spoken", delivery="document")
    receipts = [dict(writingSkill=proof)]
    for rows in (receipts * 2, receipts + [dict(writingUnavailable=True)]):
        speech.record(rows, "안녕하세요")
        assert "speechTime" not in proof
    speech.record(receipts, "**안녕**  \n[S1]" + "가" * 298)
    assert proof["speechTime"] == dict(normal=60, slow=71)
    assert "speechTarget" not in proof
