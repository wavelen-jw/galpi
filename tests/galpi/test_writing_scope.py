"""Writing guidance is local to a request and never changes the original user message."""
import json

import pytest

from tests.core.test_app import Recorder, send
from galpi.backend.runtime import Luna
from galpi.backend.store import digest, dump
from galpi import writing
from tests.galpi.test_application import action, result
from tests.galpi.test_onedit import api, isolated
from tests.galpi.test_writing_lookup import last
from galpi.writing.lookup import Lookup
from galpi.writing.profiles import REVISION


@pytest.fixture
def luna(request, monkeypatch):
    monkeypatch.setattr(Recorder, "key", Luna.key)
    return request.getfixturevalue("api")


def lookup(scoped=True):
    obj = Lookup(scoped=scoped)
    obj.offer(None, {}, None)
    return obj


@pytest.mark.parametrize("key", writing.PROFILES)
def test_partial_guidance_and_same_turn_upgrade(key):
    obj = lookup()
    args = {"method": key, "scope": "revision"}
    short = obj.read(args)
    assert short["guidance"] == REVISION and short["not_a_source"]
    assert writing.REPORT not in short["guidance"]
    assert obj.read(args)["already_provided"]
    obj.observe([dict(type="function_call_output", output=dump(short))])
    assert obj.delivered[key]["deliveredSha256"] == digest(REVISION.encode())
    assert obj.read(dict(args, method="press-release" if key != "press-release" else "speaking-notes"))["already_provided"]
    whole = obj.read(dict(args, scope="document"))
    guide, proof = writing.builtin(obj.methods[key], "auto")
    assert whole["guidance"] == obj.plans[key].writing and guide.startswith(obj.methods[key]["shared"])
    assert obj.plans[key].method == obj.methods[key]["principles"]
    assert obj.methods[key]["method"] in whole["guidance"]
    assert (obj.plans[key].method in whole["guidance"]) == (key in ("press-release", "speaking-notes"))
    obj.plans[key].record(proof)
    obj.observe([dict(type="function_call_output", output=dump(whole))])
    assert obj.delivered == {key: dict(proof, delivery="document")}
    assert obj.read(dict(args, scope="multiple"))["already_provided"]


def test_scope_contract_and_budget_retry():
    for scoped in (False, True):
        menu = lookup(scoped).offer(None, {}, None)
        assert "맞는 유형이 없" in menu["description"]
        assert "전문을 돌려" in menu["description"]
    plain = lookup(False)
    assert set(plain.offer(None, {}, None)["parameters"]["properties"]) == {"method"}
    args = {"method": "policy-report"}
    assert plain.read(dict(args, scope="revision")).get("error")
    obj = lookup()
    for scope in ["unknown", "null", None, {}, 1, []]:
        assert obj.read(dict(args, scope=scope)) == {"error": "unknown_writing_scope"}
    assert not obj.delivered and not obj.returned
    short = obj.read(dict(args, scope="revision"))
    obj.observe([dict(type="function_call_output", output=dump(short)[:-1])])
    assert not obj.delivered and obj.read(dict(args, scope="revision")) == short
    assert obj.read(args) == plain.read(args)


def test_ordinary_reply_can_skip_the_offered_methods(luna):
    menus = []
    stream = luna.model.stream

    async def record(items, tools, final, cap):
        menus.append([t.get("name") for t in tools])
        async for event in stream(items, tools, final, cap):
            yield event

    luna.model.stream = record
    original = "초대해 주셔서 감사합니다. 다음 모임에 뵙겠습니다."
    luna.model.replies = [original]
    send(luna, luna.chat, "초대에 답장해 줘", writing_mode="auto")
    assert len(menus) == 1 and "writing_method" in menus[0]
    assert writing.POLICY_SHAPE not in str(luna.model.inputs)
    turn = last(luna)
    assert turn["answer"] == original
    assert not any(r.keys() & {"writingSkill", "writingSkills", "presentation"} for r in turn["receipts"])


def test_revision_carries_native_items_but_does_not_brand_next_turn(luna):
    menus = []
    stream = luna.model.stream

    async def record(items, tools, final, cap):
        menus.extend(t for t in tools if t.get("name") == "writing_method")
        async for kind, value in stream(items, tools, final, cap):
            if kind == "response" and value["output"][0]["type"] == "function_call":
                value["output"].insert(0, {"type": "reasoning", "id": "opaque", "summary": []})
            yield kind, value

    luna.model.stream = record
    luna.model.replies = [action("writing_method", "w", method="press-release"), "수정 문장"]
    tid = send(luna, luna.chat, "날짜만 고쳐 줘", writing_mode="auto")
    first, follow = luna.model.inputs
    assert follow[:len(first)] == first
    assert [i["type"] for i in follow[len(first):]] == ["reasoning", "function_call", "function_call_output"]
    assert result(luna.model, "w")["guidance"] == REVISION
    assert last(luna)["receipts"][-1]["writingSkill"]["delivery"] == "revision"
    assert last(luna)["question"] == "날짜만 고쳐 줘"
    assert menus[0]["parameters"]["required"] == ["method"]
    assert "scope" not in result(luna.model, "w")
    send(luna, luna.chat, "이 문구의 뜻은?", writing_mode="auto", target=tid)
    assert "지정한 원문의 작성 이력" not in menus[-1]["description"]
    assert REVISION not in str(luna.model.inputs[-1])
    assert "writingSkill" not in last(luna)["receipts"][-1]


def test_multiple_documents_share_one_method_and_preserve_the_requested_outputs(luna):
    question = "동항과 서항의 실적 보고서 두 편을 항구별로 따로 작성해 줘."
    draft = "동항 운항 14회. 서항 운항 9회."
    final = "## 동항 실적\n\n○ 운항 14회\n\n## 서항 실적\n\n○ 운항 9회"
    luna.model.replies = [action("writing_method", "r", method="policy-report"), draft, final]
    send(luna, luna.chat, question, writing_mode="auto")
    selection, author, editor = luna.model.inputs
    assert all(question in str(items) for items in (selection, author, editor))
    assert "scope" not in json.loads(author[-1]["output"])
    assert writing.POLICY_SHAPE not in str(author)
    assert draft in str(editor) and writing.POLICY_SHAPE in editor[-1]["content"]
    assert last(luna)["answer"] == final and last(luna)["initialDraft"] == draft


def test_full_document_can_switch_method(luna):
    luna.model.replies = [action("writing_method", "r", method="policy-report"), "보고서 초안", "기획보고서"]
    tid = send(luna, luna.chat, "보고서 작성", writing_mode="auto")
    assert writing.REPORT not in str(luna.model.inputs[-2])
    assert writing.POLICY_SHAPE not in str(luna.model.inputs[-2])
    assert writing.POLICY_SHAPE in luna.model.inputs[-1][-1]["content"]
    luna.model.replies = [action("writing_method", "p", method="press-release"), "보도자료"]
    send(luna, luna.chat, "이 내용으로 보도자료 작성", target=tid, writing_mode="auto")
    assert writing.REPORT not in str(luna.model.inputs[-2])
    assert "보도자료" in str(luna.model.inputs[-1])
    assert last(luna)["receipts"][-1]["writingSkill"]["key"] == "press-release"


def test_short_new_speech_gets_its_own_guide_and_revision_stays_local():
    method = lookup()
    offer = method.offer(None, {}, None)
    assert '청중 앞에서 바로 읽을 원고' in offer['description']
    assert "새 원고" in offer['parameters']['properties']['scope']['description']
    draft = method.read(dict(method='speaking-notes', scope='document'))
    assert "실제로 읽을 말만" in draft["guidance"] and "발언의 목적" in draft["guidance"]
    method.observe([dict(type="function_call_output", output=dump(draft))])
    assert method.delivered['speaking-notes'].get('delivery') != 'revision'
    assert lookup().read(dict(method='speaking-notes', scope='revision'))["guidance"] == REVISION


@pytest.mark.parametrize("current_only", [False, True])
def test_luna_selection_has_purposes_only_and_keeps_local_edits(luna, current_only):
    from galpi.writing.profiles import EDIT_SCOPE, PURPOSES
    observed = []
    stream = luna.model.stream

    async def capture(items, tools, final, cap):
        observed.extend(t for t in tools if t.get("name") == "writing_method")
        async for part in stream(items, tools, final, cap):
            yield part

    luna.model.stream = capture
    original = "## 일정\n\n○ 접수일 3월 1일\n\n※ 연장 미정"
    correction = original.replace("1일", "2일")
    luna.model.replies = [original, correction]
    send(luna, luna.chat, "접수 일정", writing_mode="auto", current_only=current_only)
    send(luna, luna.chat, "날짜만 2일로 고쳐 줘.\n" + original, writing_mode="auto", current_only=current_only)
    assert len(luna.model.inputs) == len(observed) == 2
    assert observed[0] == observed[1]
    menu = observed[0]
    fields = menu["parameters"]["properties"]
    assert set(fields) == {"method"} and menu["parameters"]["required"] == ["method"]
    assert set(fields["method"]["enum"]) == set(PURPOSES) == set(writing.PROFILES)
    assert "policy-report 보고서 - 보고용 문서 작성·전면 재구성" in menu["description"]
    assert all(word not in menu["description"] for word in ("기획보고서", "현황 정리", "문제점 분석", "추진방안"))
    assert all(menu["description"].count(purpose) == 1 for purpose in PURPOSES.values())
    assert EDIT_SCOPE not in menu["description"] and writing.POLICY_SHAPE not in str(menu)
    turn = last(luna)
    assert turn["answer"] == correction and "initialDraft" not in turn
    assert not any(r.get("writingSkill") for r in turn["receipts"])


def test_compact_menu_preserves_revision_fallback_and_other_model_contracts():
    from galpi.models import LUNA, SOLAR
    solar = Lookup.for_model(SOLAR)
    assert solar.offer(None, {}, None) == Lookup.for_model(LUNA).offer(None, {}, None)
    assert solar.read({"method": "policy-report", "scope": "multiple"}).get("error")
    assert solar.read({"method": "policy-report"})["guidance"] == solar.plans["policy-report"].content
    assert Lookup.for_model(None).offer(None, {}, None) == Lookup().offer(None, {}, None)
    obj = Lookup.for_model(LUNA)
    obj.offer(None, {}, None)
    obj.local_edit = True
    value = obj.read({"method": "policy-report"})
    assert "scope" not in value and value["guidance"] == REVISION
    duplicate = obj.read({"method": "policy-report"})
    assert duplicate["already_provided"] and "scope" not in duplicate
    assert not obj.plans


@pytest.mark.parametrize("key", writing.PROFILES)
def test_luna_selects_only_a_method_and_ignores_duplicate_requests(key):
    from galpi.models import LUNA
    obj = Lookup.for_model(LUNA)
    menu = obj.offer(None, {}, None)
    assert obj.read({"method": key, "scope": "multiple"}).get("error")
    value = obj.read({"method": key})
    assert "scope" not in value and value["guidance"] == obj.plans[key].writing
    assert obj.read({"method": key})["already_provided"]
    obj.observe([dict(type="function_call_output", output=dump(value))])
    assert obj.read({"method": key})["already_provided"]
    remaining, = obj.remaining([menu])
    assert remaining["parameters"]["required"] == ["method"]
    assert set(remaining["parameters"]["properties"]) == {"method"}
    assert key not in remaining["parameters"]["properties"]["method"]["enum"]


def test_report_purpose_stays_in_authorship_and_preserves_the_shared_layout():
    from galpi.models import LUNA
    from galpi.writing.profiles import SHARED, SOURCE_RULES
    from galpi.writing.stages import plan

    obj = Lookup.for_model(LUNA)
    menu = obj.offer(None, {}, None)
    item = obj.methods["policy-report"]
    assert item["title"] == "보고서" and item["version"] == 27
    manual, proof = writing.builtin(item, "manual")
    automatic = obj.read({"method": item["key"]})
    assert proof["sharedSha256"] == digest(item["shared"].encode()) == digest(SOURCE_RULES.encode())
    author = plan(item, manual)
    assert automatic["guidance"] == author.content
    assert SHARED not in author.content and author.content.count(SOURCE_RULES) == 1
    assert "현황만 요청하면" in author.content and "대책을 덧붙이지 않는다" in author.content
    assert "분석이 필요하면" in author.content and "방안이 필요하면" in author.content
    assert item["method"] not in str(menu) and item["method"] not in author.method
    assert author.method == writing.POLICY_SHAPE == obj.plans[item["key"]].method
    for key, other in obj.methods.items():
        if key != item["key"]:
            assert other["singlePass"] and other["shared"] != SHARED


def test_old_planning_report_is_recognized_only_as_admitted_history():
    from contextlib import nullcontext
    from types import SimpleNamespace
    from fastapi import HTTPException
    from galpi.writing.lookup import previous_method

    old = "944cf8a44f0698ba5c5e2825f6eca29b8b39ed6e5d49671eb567cf994cc5fac9"
    methods = lookup().methods
    row = dict(owner="owner", parent="prior", workspace="work", epoch=1, provider="luna")
    prior = dict(id="prior", access="raw", answer="## 이전 보고서")
    store = SimpleNamespace(db=nullcontext, admitted=lambda *args: [prior])

    def history(receipt):
        prior["receipts"] = dump([receipt])
        return previous_method(store, row, "prior", methods)

    proof = dict(kind="builtin", key="policy-report", sha256=old, delivery="document")
    assert history(dict(writingSkill=proof)) == ("policy-report", prior["answer"], "", None)
    assert history(dict(reportMethodSha256=old)) == ("policy-report", prior["answer"], "", None)
    assert history(dict(reportMethodSha256="0" * 64))[0] is None
    assert history(dict(writingSkill=dict(proof, key="event-plan")))[0] is None
    assert history(dict(writingSkill=dict(proof, delivery="revision")))[0] is None
    prior["access"] = "withheld"
    assert history(dict(writingSkill=proof)) is None
    with pytest.raises(HTTPException) as stale:
        writing.bind(None, "owner", [], {"key": "policy-report", "sha256": old})
    assert stale.value.status_code == 409


def test_pending_document_is_not_credited_until_sent():
    obj = lookup()
    obj.system_draft = True
    result = obj.read({"method": "policy-report", "scope": "document"})
    intact = dict(type="function_call_output", output=dump(result))
    truncated = dict(intact, output=dump({"error": "tool_budget"}))
    assert not obj.deliveries([truncated])
    assert obj.deliveries([intact])["policy-report"]["delivery"] == "document"
    assert not obj.delivered
    obj.observe([truncated])
    assert not obj.deliveries([intact])
