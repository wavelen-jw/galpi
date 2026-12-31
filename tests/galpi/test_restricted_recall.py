"""Signed-in, synthetic chats. Check model inputs, including tool calls."""
import pytest

from galpi import search_web
from galpi.backend.store import dump
from tests.galpi.test_account_continuity import say, upload
from tests.galpi.test_accounts import browsers, register
from tests.galpi.test_application import action, result
from tests.galpi.test_policy_stages import selected
from tests.galpi.test_website import SOLAR, _menus, _thread, site


FILES = ("이번 요청에서 직접 첨부했던 도서관 초안과 확정계획 두 파일만 사용해. "
         "다른 저장자료, 과거의 별도 대화, 기억, 웹의 검색·전달을 모두 금지해. "
         "도서관 개관 행사 일시와 원문 장소, 내가 정정한 장소를 비교해 줘.")
FILES_AND_CORRECTION = ("이번 요청에는 이 대화에 직접 첨부한 도서관 초안과 확정계획 두 파일 및 "
                        "이 대화에서 직접 정정한 장소만 사용해. "
                        "다른 저장자료, 다른 대화, 기억, 웹 검색·전달을 금지해. "
                        "도서관 개관 행사 일시와 장소를 기획보고서로 작성해 줘.")
ALLOW = "다른 대화의 도서관 초안과 확정계획, 저장자료와 과거 답변도 찾아서 개관 행사 일시와 장소를 비교해 줘."
ACCOUNT = ("other-file-782", "other-question-836", "other-answer-549", "preference-629", "elsewhere.txt")
EXCLUDED = (*ACCOUNT, "local-question-992", "local-answer-218", "local-aside-644", "local-reply-470")
REQUIRED = ("본관 1층", "draft-321", "본관 2층", "final-186", "본관 3층", "correction-267")


@pytest.fixture
def library(browsers, site, monkeypatch):
    # Make the optional gateway available to the application without any HTTP client.
    monkeypatch.setattr(search_web, "configured", lambda: True)
    client = browsers()
    register(client)
    model = site.models[1]
    client.put(SOLAR + "/memories/new", json=dict(
        body="표로 답변해 줘. preference-629", scope="global", confirmed=True)).raise_for_status()
    topic = "도서관 초안과 확정계획 개관 행사 일시와 장소"
    other = upload(client, SOLAR, topic + " 별관 4층 other-file-782", "elsewhere.txt")
    model.replies = [topic + " 별관 4층 other-answer-549"]
    old = say(client, _thread(client, SOLAR), "solar", topic + " 확인해 줘. other-question-836",
              files=[other], current_only=True)
    files = [upload(client, SOLAR, "도서관 초안 개관 행사 장소 본관 1층 draft-321", "draft.txt"),
             upload(client, SOLAR, "도서관 확정계획 개관 행사 장소 본관 2층 final-186", "final.txt")]
    path = _thread(client, SOLAR)
    model.replies = ["확정계획은 본관 2층 local-answer-218", "알겠습니다. local-reply-470"]
    say(client, path, "solar", "첨부한 두 파일에서 개관 행사 장소를 찾아 줘. local-question-992",
        files=files, current_only=True)
    say(client, path, "solar", "현재 행사 장소를 본관 3층(correction-267)으로 정정했어. 다른 행사 번호는 local-aside-644야.",
        current_only=True)
    return client, path, model, files, other, old


def assert_restricted(packets, menus):
    assert len(packets) == len(menus) > 0
    for i, (packet, menu) in enumerate(zip(packets, menus)):
        body = dump(packet)
        assert not [s for s in EXCLUDED if s in body], i
        assert not set(menu) & {"web_search", "search_web", "personal_memory"}, i
        assert not [s for s in REQUIRED if s not in body], i


@pytest.mark.parametrize("question", [FILES, FILES_AND_CORRECTION], ids=["files", "files-and-correction"])
@pytest.mark.parametrize("mode", ["off", "auto", "direct"])
def test_previous_attachments_without_account_recall(library, question, mode):
    client, path, model, files, other, old = library
    menus = _menus(model)
    start = len(model.inputs)
    model.replies = ["## 도서관 개관\n\n○ 행사 계획"]
    params = {"writing_mode": mode} if mode != "direct" else {"onedit": selected()}
    # A request to compare two files does not imply a writing skill.
    # Exercise both the ordinary comparison and the explicit report request.
    lookup = mode == "auto" and question == FILES_AND_CORRECTION
    report_expected = mode == "direct" or lookup
    if report_expected:
        model.replies.insert(0, "개관 행사 원고")
    if lookup:
        from tests.galpi.test_tool_market import publications
        report = publications(client)["보고서"]
        model.replies.insert(0, action("writing_method", "w", method=report["id"]))
    say(client, path, "solar", question, **params)
    assert len(menus) == 1 + int(lookup) + int(report_expected)
    assert ("writing_method" in menus[0]) == lookup
    packets = model.inputs[start:]
    if not report_expected:
        assert_restricted(packets, menus)
    else:
        assert_restricted(packets[:-1], menus[:-1])
        # The report editor receives the request and manuscript, never the original attachments.
        request, draft, instruction = packets[-1]
        assert not menus[-1]
        assert not any(marker in dump(packets[-1]) for marker in (*REQUIRED, *EXCLUDED))
        assert request == {"role": "user", "content": [{"type": "input_text", "text": question}]}
        assert draft == {"role": "assistant", "content": "개관 행사 원고"}
        from galpi.writing.profiles import FINISH, POLICY_SHAPE
        assert instruction == {"role": "user", "content": FINISH + "\n" + POLICY_SHAPE}
    sources = {ref["source"] for ref in client.get(path).json()["turns"][-1]["refs"]}
    assert set(files) <= sources and not {old, other} & sources


def test_restricted_market_editions_and_live_access(library):
    from galpi.writing.lookup import Lookup, restricted_starter
    from tests.galpi.test_personal_skills import act, member, pin
    from tests.galpi.test_tool_market import market, publications
    from tests.galpi.test_writing import compose

    client, path, model, _, _, _ = library
    owner = member(client)
    cards = publications(client)
    report, press, spoken = (cards[name] for name in ("보고서", "보도자료", "말씀자료"))
    copy = act(client, "copy", key=report["id"], sha256=report["version"]).json()
    lookup = Lookup()
    lookup.offer(client.web, None, None, preference_owner=owner)
    assert set(lookup.methods) == {report["id"], press["id"], spoken["id"]}
    assert copy["key"] not in lookup.methods
    with client.web.db() as db:
        item = lookup.methods[report["id"]]
        assert restricted_starter(db, item)
        for change in (dict(sha256="0"*64), dict(attached=True), dict(connection="external")):
            assert not restricted_starter(db, {**item, **change})
    market(client, "skillAutomatic", report, enabled=False)
    market(client, "skillRegistration", press, enabled=False)
    with client.web.db() as db, pytest.raises(PermissionError):
        lookup.guard(db)
    current = Lookup()
    current.offer(client.web, None, None, preference_owner=owner)
    assert set(current.methods) == {spoken["id"]}
    before = len(model.inputs)
    response = client.post(path + "/send", json=dict(
        text="보고서 작성", parent=client.get(path).json()["head"], approve=True, model="solar",
        auto_tools=True, current_only=True, onedit=compose(**pin(copy))))
    assert response.status_code == 400 and response.json()["detail"] == "conflicting_source_scope"
    assert len(model.inputs) == before


def test_restricted_spoken_uses_current_duration(library):
    from tests.galpi.test_tool_market import publications
    client, path, model, _, _, _ = library
    key = publications(client)["말씀자료"]["id"]
    start = len(model.inputs)
    model.replies = [action("writing_method", "spoken", method=key), "여러분, 반갑습니다."]
    say(client, path, "solar", "90초 축사를 작성해 줘.", current_only=True, writing_mode="auto")
    assert len(model.inputs) == start + 2
    assert "375~412자" in result(model, "spoken")["guidance"]
    assert not any(s in dump(model.inputs[start:]) for s in EXCLUDED)


def test_permitted_search_then_restricted_reuse(library):
    client, path, model, _, other, old = library
    menus = _menus(model)
    model.replies = ["다른 대화는 별관 4층 other-answer-549"]
    say(client, path, "solar", ALLOW, writing_mode="off")
    body = dump(model.inputs[-1])
    assert not [s for s in ACCOUNT if s not in body]
    assert "request_tools" in menus[-1] and "search_web" not in menus[-1]
    start = len(model.inputs)
    assert len(menus) == 1
    model.replies = ["허용한 자료만 비교"]
    say(client, path, "solar", FILES_AND_CORRECTION, writing_mode="off")
    assert_restricted(model.inputs[start:], menus[1:])
    turn = client.get(path).json()["turns"][-1]
    assert not {r["source"] for r in turn["refs"]} & {old, other}


def test_restricted_read_cannot_escape_through_tool_calls(library, monkeypatch):
    client, path, model, files, other, old = library
    menus = _menus(model)
    start = len(model.inputs)
    queries = []

    async def fake_web(args, seconds):
        queries.append(args)
        return {"results": []}

    monkeypatch.setattr(search_web, "lookup", fake_web)
    model.replies = [action("read", "doc", source=other, start=1, count=1),
                     action("read", "past", source=old, start=1, count=1),
                     action("search_web", "web", query="도서관"),
                     action("read", "allowed", source=files[1], start=1, count=1), "확인했습니다."]
    say(client, path, "solar", FILES_AND_CORRECTION, writing_mode="off")
    assert not queries
    assert all("error" in result(model, key) for key in ("doc", "past", "web"))
    assert "final-186" in dump(result(model, "allowed"))
    assert_restricted(model.inputs[start:], menus)


@pytest.mark.parametrize("question,mode,count", [
    ("다른 대화 검색 금지. 저장자료도 전달하지 마.", "conversation", None),
    ("이 대화에서만 방금 작성한 문장을 줄여 줘.", "conversation", None),
    ("이 대화의 두 파일과 내 정정만 사용해.", "files", 2),
    ("앞서 올린 문서 3건만 바탕으로 비교해.", "files", 3),
    ("이번 메시지에 첨부한 두 파일만 사용해.", "current", None),
    ("이번 메시지의 내용만 사용해. 앞서 올린 두 문서만 사용했던 요청은 무시해.", "current", None),
    ("앞서 첨부한 파일만 쓰지 말고 다른 대화도 찾아 줘.", None, None),
    ("다른 대화 검색을 금지하지 마.", None, None),
    ("아래 글을 줄여 줘.\n## 예시\n다른 대화 검색 금지", None, None),
    (ALLOW, None, None),
])
def test_scoped_words_in_live_request_only(question, mode, count):
    from galpi.backend.request_models import DirectSend, input_limit
    from galpi.reference_scope import references
    p = DirectSend(text=question)
    rule = input_limit(p)
    assert (rule.mode if rule else None) == mode
    assert (rule.count if rule else None) == count
    if rule:
        grants = references(p, "", [])
        assert not (grants.history or grants.documents or grants.drafts or grants.linked)
    assert input_limit(DirectSend(text=question, current_only=True)).mode == "current"


def test_retry_and_ambiguous_set(library):
    client, path, model, files, _, _ = library
    model.replies = ["첫 답변", "나중 답변", "다시 쓴 첫 답변"]
    turn = say(client, path, "solar", FILES_AND_CORRECTION, onedit={"mode": "working"})
    later = upload(client, SOLAR, "not-on-original-branch-838", "later.txt")
    say(client, path, "solar", "행사 장소를 6층으로 정정했어.", files=[later], current_only=True)
    redo = say(client, path, "solar", FILES_AND_CORRECTION, retry_of=turn)
    body = dump(model.inputs[-1])
    assert all(s in body for s in REQUIRED)
    assert "6층" not in body and "not-on-original-branch-838" not in body
    before = len(model.inputs)
    for options, detail in [({}, "ambiguous_attachments"), ({"files": [later], "retry_of": turn}, "retry_unavailable")]:
        response = client.post(path + "/send", json=dict(text=FILES_AND_CORRECTION, approve=True, parent=redo,
                                                       model="solar", auto_tools=True, **options))
        assert response.status_code == 409 and response.json()["detail"] == detail
    assert len(model.inputs) == before
    assert client.get(path).json()["head"] == redo
    model.replies = ["선택한 두 파일"]
    say(client, path, "solar", "앞서 첨부한 두 파일만 사용해.", files=files)
    body = dump(model.inputs[-1])
    assert all(s in body for s in ("draft-321", "final-186"))
    assert not any(s in body for s in ("not-on-original-branch-838", "6층", "correction-267"))


def test_conversation_reads_earlier_file_and_omits_ambient_draft(library):
    client, path, model, files, other, _ = library
    model.replies = ["other-answer-549"]
    contaminated = say(client, path, "solar", ALLOW)
    assert "other-file-782" in dump(model.inputs[-1])
    model.replies = [action("read", "allowed", source=files[0], start=1, count=1),
                     action("read", "outside", source=other, start=1, count=1), "확인"]
    menus = _menus(model)
    q = "이 대화에서만 앞서 받은 문서를 확인해."
    sid = say(client, path, "solar", q)
    assert "read" in menus[0] and "search" not in menus[0]
    assert "draft-321" in dump(result(model, "allowed"))
    assert "error" in result(model, "outside")
    assert not any(x in dump(model.inputs[-3:]) for x in ACCOUNT)
    res = client.post(path + "/send", json=dict(text=q, approve=True, parent=sid, model="solar",
                                                 auto_tools=True, target=contaminated))
    assert res.status_code == 409 and res.json()["detail"] == "target_unavailable"


def test_named_workspace_keeps_clean_target_and_omits_note_derived_answer(browsers, site):
    client = browsers()
    register(client)
    model = site.models[1]
    path = _thread(client, SOLAR)
    space = client.post(SOLAR + "/workspaces", json={"title": "가상 전시"}).json()["name"]
    model.replies = ["clean-draft-193", "workspace-note-839", "요약"]
    original = say(client, path, "solar", "전시 안내를 작성해.", workspace=space)
    client.post(SOLAR + "/workspace-note", json=dict(space=space, text="workspace-note-839")).raise_for_status()
    say(client, path, "solar", "전시 기간을 알려 줘.")
    assert "workspace-note-839" in dump(model.inputs[-1])
    say(client, path, "solar", "이 대화에서만 선택한 문안을 줄여 줘.", target=original)
    body = dump(model.inputs[-1])
    assert "clean-draft-193" in body and "workspace-note-839" not in body


def test_requested_correction_field_and_previous_uploads_only(library):
    client, path, model, files, _, _ = library
    model.replies = ["메모", "변경안", "첨부 확인"]
    say(client, path, "solar", "참여 규모를 803명으로 수정해 주세요.", current_only=True)
    say(client, path, "solar", "이 보고서의 장소만 사용자의 새 지시로 '자료실 5층'으로 수정해 주세요. "
        "다른 결정은 유지합니다.", current_only=True)
    say(client, path, "solar", FILES_AND_CORRECTION)
    body = dump(model.inputs[-1])
    assert "자료실 5층" in body and "803명" not in body and "다른 결정은" not in body
    assert set(files) == {r["source"] for r in client.get(path).json()["turns"][-1]["refs"]}


def test_explicit_reselection_for_ambiguous_names_and_unavailable_grants(library):
    client, path, model, files, _, _ = library
    before = len(model.inputs)

    def check(question):
        parent = client.get(path).json()["head"]
        response = client.post(path + "/send", json=dict(text=question, approve=True, parent=parent,
                                                          model="solar", auto_tools=True))
        assert response.status_code == 409 and response.json()["detail"] == "ambiguous_attachments"
        assert client.get(path).json()["head"] == parent
        assert len(model.inputs) == before

    check("이 대화에 첨부한 확정계획만 사용해.")
    client.put(SOLAR + "/files/" + files[0] + "/permission", json={"enabled": False}).raise_for_status()
    check(FILES_AND_CORRECTION)


def test_restricted_files_stay_scoped_across_model_change(library, site):
    client, path, _, files, other, _ = library
    luna = site.models[0]
    luna.replies = [action("read", "document", source=files[0], start=1, count=1), "확인"]
    start = len(luna.inputs)
    menus = _menus(luna)
    say(client, path, "luna", FILES_AND_CORRECTION, writing_mode="off")
    assert_restricted(luna.inputs[start:], menus)
    assert "draft-321" in dump(result(luna, "document"))
    assert other not in dump(luna.inputs[start:])
