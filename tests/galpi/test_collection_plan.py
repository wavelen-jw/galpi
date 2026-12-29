"""Prepare from chat, then use the manager's existing start operation."""

from datetime import date, datetime, timezone

import pytest

from galpi.collection_plan import deadline, prepare
from tests.galpi.test_accounts import LUNA, SECOND, browsers, register, site
from tests.galpi.test_account_continuity import say
from tests.galpi.test_application import action, result
from tests.galpi.test_collection import FORM, JOBS, manager, start
from tests.galpi.test_website import _thread


@pytest.mark.parametrize(
    "phrase,want",
    [
        ("금요일까지", "2027-01-01"),
        ("이번 주 일요일", "2027-01-03"),
        ("다음주 수요일", "2027-01-06"),
        ("내일", "2026-12-31"),
        ("1월 8일(금)", "2027-01-08"),
        ("2027. 1. 8.", "2027-01-08"),
        ("2027-01-08", "2027-01-08"),
        ("2월 30일", None),
        ("월말 무렵", None),
    ],
)
def test_dates(phrase, want):
    day = deadline(phrase, date(2026, 12, 30))
    assert (day.isoformat() if day else None) == want


def fields(**changes):
    return (
        dict(title="", names=[], count=0, mail=False, report=False, deadline="")
        | changes
    )


def test_grounded_fields_korean_date():
    # Friday 23:00 UTC is already Saturday in Seoul.
    row = dict(
        id="T1",
        question="금요일까지 17곳에서 받아 줘",
        attachments="[]",
        created=datetime(2027, 1, 1, 23, tzinfo=timezone.utc).timestamp(),
    )
    plan = prepare(
        fields(title="임의", names=["없음"], deadline="금요일", count=7),
        row,
        None,
        None,
    )
    assert plan == dict(
        requestId="chat-T1",
        files=[],
        names=[],
        deadline="2027-01-08",
        mail=False,
        report=False,
    )
    assert "deadline" not in prepare(fields(deadline="월요일"), row, None, None)
    with pytest.raises(ValueError):
        prepare(fields(requestId="another"), row, None, None)


def proposal(client, path):
    last = client.get(path).json()["turns"][-1]
    return last["receipts"][-1].get("collectionPlan")


def test_continuation_does_not_offer_another_collection(manager, site, monkeypatch):
    path = _thread(manager, LUNA)
    model = site.models[0]
    stream = model.stream
    offers = []

    async def record(inputs, tools, final, cap):
        offers.append(any(t.get("name") == "prepare_collection" for t in tools))
        async for event in stream(inputs, tools, final, cap):
            yield event

    monkeypatch.setattr(model, "stream", record)
    model.replies = ["작성 절차 첫째", "둘째"]
    tid = say(manager, path, "luna", "자료 취합 절차를 설명해 줘")
    with manager.web.db() as db:
        db.execute("UPDATE turns SET status='interrupted',receipts=? WHERE id=?",
                   ('[{"operation":"partial_answer"}]', tid))
    say(manager, path, "luna", "이어서 작성", resume_of=tid)
    assert offers == [True, False]
    assert manager.get(JOBS).json() == []


def test_member_proposal_does_not_create_or_disclose(manager, site, browsers):
    p = site.models[0]
    path = _thread(manager, LUNA)
    file = manager.post(
        LUNA + "/files", content=FORM, headers={"x-filename": "form.hwpx"}
    ).json()["id"]
    p.replies = [
        action(
            "prepare_collection",
            "p",
            **fields(
                names=["가람시", "임의기관", "가람시"],
                title="연말 실적",
                deadline="2027년 1월 8일",
                mail=True,
                report=True,
                count=2,
            ),
        ),
        "확인하세요.",
    ]
    tid = say(
        manager,
        path,
        "luna",
        "연말 실적 2곳(가람시 포함) 2027년 1월 8일까지 취합하고 메일도 모아 한 장 보고.",
        files=[file],
    )
    plan = proposal(manager, path)
    assert plan == dict(
        requestId="chat-" + tid,
        files=[file],
        title="연말 실적",
        count=2,
        deadline="2027-01-08",
        mail=True,
        report=True,
        names=["가람시"],
    )
    assert manager.get(JOBS).json() == []
    assert (
        len(p.inputs) == 2 and result(p, "p")["status"] == "pending_user_confirmation"
    )
    assert "동의하고 AI 작성" in result(p, "p")["hint"]
    assert plan["requestId"] not in str(p.inputs)
    p.replies = [
        action(
            "prepare_collection",
            "next",
            **fields(
                continue_plan=True, mail=None, report=None, names=["가람시", "누리군"]
            ),
        ),
        "준비했습니다.",
    ]
    say(manager, path, "luna", "명단은 가람시, 누리군으로 해 줘.")
    follow = proposal(manager, path)
    assert follow["report"] and follow["mail"]
    assert follow["files"] == [file] and follow["names"] == ["가람시", "누리군"]
    assert (
        follow["requestId"] == plan["requestId"]
        and follow["deadline"] == plan["deadline"]
    )
    assert manager.get(JOBS).json() == []
    first = start(manager, key=plan["requestId"], source=file)
    assert (
        first.is_success
        and first.json() == start(manager, key=follow["requestId"], source=file).json()
    )
    assert [x["requestId"] for x in manager.get(JOBS).json()] == [plan["requestId"]]
    other = browsers()
    register(other, SECOND)
    assert other.get(JOBS).json() == [] and other.get(path).status_code == 404


@pytest.mark.parametrize(
    "mode", ["restricted", "unavailable", "incomplete", "ordinary"]
)
def test_no_unexpected_proposal(manager, site, monkeypatch, mode):
    p = site.models[0]
    path = _thread(manager, LUNA)
    if mode == "unavailable":
        monkeypatch.setattr(manager.web.work.state.team_link, "panel", None)
    if mode == "ordinary":
        say(manager, path, "luna", "자료 취합 방법을 설명해 주세요.")
        assert len(p.inputs) == 1
    elif mode == "incomplete":
        p.replies = [action("prepare_collection", "p", **fields()), ""]
        manager.post(
            path + "/send",
            json=dict(text="취합해 줘", approve=True, auto_tools=True, model="luna"),
        ).raise_for_status()
        assert manager.get(path).json()["turns"][-1]["status"] != "completed"
    else:
        p.replies = [action("prepare_collection", "p", **fields()), "제한"]
        say(manager, path, "luna", "설명해 줘", current_only=mode == "restricted")
        assert "error" in result(p, "p")
    assert not proposal(manager, path) and manager.get(JOBS).json() == []


def test_add_and_remove_only_named_agencies_or_withdraw_options():
    row = dict(
        id="T2",
        question="누리군도 추가하고 메일 없이 자동 집계로만",
        attachments="[]",
        created=1798380000,
    )
    prior = dict(
        requestId="chat-T1",
        names=["가람시"],
        files=["D1"],
        count=3,
        mail=True,
        report=True,
    )
    updated = prepare(
        fields(continue_plan=True, names=["누리군"], roster_change="add"),
        row,
        prior,
        None,
    )
    assert updated == dict(prior, names=["가람시", "누리군"], mail=False, report=False)
    row.update(question="누리군 빼 줘")
    removed = prepare(
        fields(continue_plan=True, names=["누리군"], roster_change="remove"),
        row,
        updated,
        None,
    )
    assert removed == dict(updated, names=["가람시"], excluded=["누리군"])
    complete = prepare(
        fields(continue_plan=True, names=["누리군"], roster_change="remove"),
        row,
        dict(updated, count=2),
        None,
    )
    assert complete["count"] == 1
    again = prepare(
        fields(continue_plan=True, names=["누리군"], roster_change="add"),
        row,
        complete,
        None,
    )
    assert again == dict(updated, count=2)
    fresh = prepare(fields(), row, updated, None)
    assert not fresh["files"] and not fresh["names"] and fresh["requestId"] == "chat-T2"


def test_retry_and_branch_grants(manager, site):
    path = _thread(manager, LUNA)
    one, two = site.models
    q = "기한 내일로 자료 취합 부탁해"
    call = action("prepare_collection", "p", **fields(deadline="내일"))
    one.replies = [call, "준비", call, "다시 준비"]
    original = say(manager, path, "luna", q)
    key = proposal(manager, path)["requestId"]
    say(manager, path, "luna", q, retry_of=original)
    assert proposal(manager, path)["requestId"] == key
    two.replies = [
        action("prepare_collection", "s", **fields(continue_plan=True)),
        "확인",
    ]
    say(manager, path, "solar", "방금 요청에 이어서 해 줘")
    assert not proposal(manager, path)
    other = _thread(manager, LUNA)
    one.replies = [
        action("prepare_collection", "other", **fields(continue_plan=True)),
        "확인",
    ]
    say(manager, other, "luna", "기한은 오늘로 바꿔 줘")
    assert not proposal(manager, other) and not manager.get(JOBS).json()


def test_retry_old_card_never_inherits_another_job(manager, site):
    path = _thread(manager, LUNA)
    model = site.models[0]
    model.replies = [
        action("prepare_collection", "a", **fields(names=["가람시"], deadline="내일")),
        "첫 취합",
        action("prepare_collection", "b", **fields(names=["누리군"], mail=True)),
        "둘째 취합",
        action("prepare_collection", "retry", **fields(continue_plan=True, mail=None)),
        "첫 취합 다시",
    ]
    q = "가람시에서 내일까지 받아 줘"
    a = say(manager, path, "luna", q)
    first = proposal(manager, path)
    say(manager, path, "luna", "다른 업무로 누리군에서 메일 취합해 줘")
    assert proposal(manager, path)["requestId"] != first["requestId"]
    say(manager, path, "luna", q, retry_of=a)
    assert proposal(manager, path) == first


def test_started_job_is_a_link_not_a_second_proposal(manager, site):
    path = _thread(manager, LUNA)
    model = site.models[0]
    model.replies = [
        action("prepare_collection", "initial", **fields(names=["가람시"])),
        "확인",
        action(
            "prepare_collection",
            "later",
            **fields(continue_plan=True, names=["누리군"]),
        ),
        "현황",
    ]
    say(manager, path, "luna", "가람시에서 자료를 받아 줘")
    first = proposal(manager, path)
    created = start(manager, key=first["requestId"], names=["가람시"])
    assert created.is_success
    say(manager, path, "luna", "누리군으로 바꿔 줘")
    assert proposal(manager, path) == first
    handoff = result(model, "later")
    assert handoff["status"] == "already_started"
    assert created.json()["id"] not in str(handoff)
    assert "상반기" not in str(handoff)
    assert len(manager.get(JOBS).json()) == 1


def test_chat_followup_after_an_unrelated_turn(manager, site):
    path = _thread(manager, LUNA)
    model = site.models[0]
    model.replies = [
        action("prepare_collection", "first", **fields(names=["가람시"])), "준비",
        "일반 답변",
        action("prepare_collection", "status", **fields(continue_plan=True, view="status")), "현황",
    ]
    say(manager, path, "luna", "가람시에서 자료를 받아 줘")
    first = proposal(manager, path)
    assert start(manager, key=first["requestId"], names=["가람시"]).is_success
    say(manager, path, "luna", "한글 파일 형식에 대해 설명해 줘")
    assert not proposal(manager, path)
    say(manager, path, "luna", "아까 시작한 취합은 어디까지 됐어?")
    assert proposal(manager, path) == first | {"view": "status"}
    assert "가람시" not in str(result(model, "status"))
    assert len(manager.get(JOBS).json()) == 1


def test_switch_back_and_forth_between_admitted_jobs(manager, site):
    path = _thread(manager, LUNA)
    model = site.models[0]
    keys = []
    for name in ("가람시", "누리군"):
        model.replies = [action("prepare_collection", name, **fields(names=[name])), "준비"]
        say(manager, path, "luna", f"{name}에서 별개 업무로 받아 줘")
        key = proposal(manager, path)["requestId"]
        assert start(manager, key=key, names=[name]).is_success
        keys.append(key)

    for pos, view in [(0, "status"), (1, "waiting"), (0, "closing"), (1, "remind")]:
        model.replies = [action("prepare_collection", view, **fields(
            continue_plan=True, collection_ref=f"C{pos+1}", view=view)), "확인"]
        say(manager, path, "luna", f"{pos+1}번째 취합의 {view}")
        plan = proposal(manager, path)
        assert plan["requestId"] == keys[pos] and plan["view"] == view
        assert "collection_ref" not in plan
        assert not any(key in str(result(model, view)) for key in keys)

    for pos, args in enumerate([dict(continue_plan=True), dict(continue_plan=True, collection_ref="C3"),
                                dict(continue_plan=False, collection_ref="C1"),
                                dict(continue_plan=False, collection_ref="new")]):
        model.replies = [action("prepare_collection", f"bad{pos}", **fields(view="closing", **args)), "업무 확인"]
        say(manager, path, "luna", "마감 화면")
        assert not proposal(manager, path)
    assert len(manager.get(JOBS).json()) == 2


def test_choice_boundaries_and_retry():
    import json
    from types import SimpleNamespace
    from galpi.collection_plan import Choices

    def row(key, parent, access="raw", files=()):
        plan = dict(requestId="chat-"+key, files=files)
        return dict(id=key, parent=parent, access=access, receipts=json.dumps([dict(collectionPlan=plan)]))

    rows = [row("a", None), row("b", "a"), row("c", "b")]
    store = SimpleNamespace(rows=rows, files=set())
    assert len(Choices(store,"c").plans) == 3
    retry = Choices(store, "b", exact=True)
    assert retry.turns == {"b": "C1"}
    with pytest.raises(ValueError, match="missing_collection_target"):
        retry.resolve(dict(continue_plan=False, view="closing"))
    with pytest.raises(ValueError, match="unexpected_collection_ref"):
        retry.resolve(dict(continue_plan=True, collection_ref="C2"))
    assert Choices(store, "c").resolve(dict(continue_plan=False, collection_ref="new")) is None
    for boundary in (row("b","a","shared"), row("b","a",files=["hidden"]), row("fork","a")):
        store.rows = [rows[0],boundary,rows[2]]
        assert Choices(store,"c").turns == {"c":"C1"}


def test_installed_skills_share_one_function_with_collection_enabled(manager, site, monkeypatch):
    _check_installed_menu(manager, site, monkeypatch, "여권 창구 안내문", set())


def test_matching_market_and_personal_skills_share_one_function(manager, site, monkeypatch):
    from galpi.writing.directory import published_key

    _check_installed_menu(manager, site, monkeypatch, "여권 창구 보고서", {published_key("policy-report")})


def _check_installed_menu(manager, site, monkeypatch, question, starters):
    from tests.galpi.test_personal_skills import act

    item = act(manager, "save", title="여권 창구", prompt="근무 시간부터 알립니다.").json()
    provider = site.models[0]
    original = provider.stream
    menus = []

    async def record(inputs, tools, final, cap):
        menus.append(tools)
        async for event in original(inputs, tools, final, cap):
            yield event

    monkeypatch.setattr(provider, "stream", record)
    provider.replies = ["작성했습니다."]
    say(manager, _thread(manager, LUNA), "luna", question, writing_mode="auto")
    assert len(menus) == 1
    names = [t.get("name") for t in menus[0]]
    assert sorted(names) == ["prepare_collection", "request_tools", "writing_method"]
    schema = menus[0][names.index("writing_method")]["parameters"]["properties"]
    assert set(schema) == {"method"}
    assert set(schema["method"]["enum"]) == starters | {item["key"]}
    assert manager.get(JOBS).json() == []


def test_market_removal_does_not_change_collection_offer(manager, site, monkeypatch):
    """A shortcut preference cannot create, close, or change a collection job."""
    from tests.galpi.test_tool_market import find, market

    model = site.models[0]
    stream = model.stream
    offers = []

    async def record(items, tools, final, cap):
        offers.append([t["name"] for t in tools if t.get("name") == "prepare_collection"])
        async for event in stream(items, tools, final, cap):
            yield event

    monkeypatch.setattr(model, "stream", record)
    model.replies = ["가상 기관 목록을 확인하세요."] * 3
    for enabled in (True, False, True):
        item = find(manager, "collection")
        if item["installed"] != enabled:
            market(manager, "agentRegistration", item, enabled=enabled)
        assert find(manager, "collection")["installed"] is enabled
        say(manager, _thread(manager, LUNA), "luna", "기관별 자료 취합 절차를 설명해 줘")
    assert offers == [["prepare_collection"]] * 3
    assert manager.get(JOBS).json() == []
