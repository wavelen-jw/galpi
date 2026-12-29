"""No real provider or private history. Exercise the account's actual grants."""
from fastapi import HTTPException
import pytest

from galpi.backend.request_models import DirectSend
from galpi.backend.store import dump
from galpi.shared import principal
from galpi.writing import personal, studio
from tests.galpi.test_account_continuity import say
from tests.galpi.test_accounts import EMAIL, SECOND, browsers, register
from tests.galpi.test_personal_skills import act, member, pin, upload
from tests.galpi.test_website import LUNA, _menus, _thread, site

CREATE = dict(studio="create", turns=[], roles=[], skills=[])


def bind(c, spec, *, model="solar", files=(), workspace=""):
    models = c.web.models
    owner = principal(c.headers["X-Galpi-Workspace"], "luna", models.allowed)
    params = DirectSend(text="직접 지침", files=list(files), current_only=True, auto_tools=True,
                        model=model, history=True, approve=True)
    key = models.allowed[model].key + "/history=1/web=0"
    with c.web.db() as db:
        epoch = db.execute("SELECT epoch FROM users WHERE id=?", (owner,)).fetchone()[0]
        view = models.view(c.web.work.state.store, db, owner, params, epoch, key, workspace, False)
        return studio.bind(db, owner, spec, params, view, key, workspace), view


def test_only_selected_sides_and_skill_edition_cross_to_another_model(browsers, site):
    author, reader = browsers(), browsers()
    register(author, EMAIL)
    register(reader, SECOND)
    doc = upload(author, "never-sent.txt", "SKILL_ASSET")
    skill = act(author, "save", title="업무", description="인계", prompt="METHOD",
                attachments=[dict(role="knowledge", source=doc, share=True)],
                audience="people", emails=[SECOND]).json()
    path = _thread(reader)
    site.models[0].replies = ["REJECTED", "REVISED", "ADOPTED", "FUTURE"]
    first = say(reader, path, "luna", "INITIAL")
    changed = say(reader, path, "luna", "REVISION")
    final = say(reader, path, "luna", "OMIT_THIS")
    say(reader, path, "luna", "LATER")
    parts = [dict(chat=path.split("/")[-1], id=t, role=r) for t, r in
             [(first, "request"), (changed, "revision"), (final, "final")]]
    spec = dict(CREATE, turns=parts, skills=[pin(skill)], roles=["template", "example", "knowledge"])
    docs = [upload(reader, f"{i}.txt", f"첨부 {i}") for i in range(3)]
    result, view = bind(reader, spec, files=docs)
    assert view.editor_origins == {first, changed, final}
    assert result["writing"] == dict(kind="studio", studio="create")
    assert result["data"] == {
        "T1": dict(role="request", question="INITIAL"),
        "T2": dict(role="revision", question="REVISION"),
        "T3": dict(role="final", answer="ADOPTED"),
        "S1": dict(title="업무", description="인계", prompt="METHOD"),
    }
    assert all(x in result["guide"] for x in ("P1", "D1", "D2", "D3", "출력 서식", "모범 사례", "지식 자료"))
    assert not any(x in result["guide"] for x in (doc, first, changed, final, skill["key"], EMAIL, SECOND))
    with reader.web.db() as db:
        result["_check_selection"](db)
    act(author, "save", title="사본", prompt="비공개", **pin(skill)).raise_for_status()
    with reader.web.db() as db, pytest.raises(HTTPException):
        result["_check_selection"](db)


def test_builtin_reference_is_pinned_and_does_not_execute(browsers, site):
    from galpi.writing import directory, stages

    c = browsers()
    register(c)
    methods = studio.catalog()
    item = next(x for x in methods if x.get("styleTitle"))
    spec = dict(CREATE, skills=[pin(item)])
    result, _ = bind(c, spec)
    # An old reference resolves to the reviewed market edition, with all
    # authored stages intact. Reading it must not run either of those stages.
    published = act(c, "get", key=directory.published_key(item["key"])).json()
    assert result["data"]["S1"]["prompt"] == published["prompt"]
    assert published["prompt"] == stages.plan(item, "", system_draft=True).serialize().strip()
    assert not any(m.inputs for m in site.models)
    assert result["writing"] == dict(kind="studio", studio="create")
    with pytest.raises(HTTPException):
        bind(c, dict(CREATE, skills=[dict(pin(item), sha256="0" * 64)]))
    compilation = next(x for x in methods if x.get("operation") == "compile-hwpx")
    with pytest.raises(HTTPException):
        bind(c, dict(CREATE, skills=[pin(compilation)]))


def test_turn_requires_live_branch_permission_at_admission_and_while_running(browsers, site):
    c, other = browsers(), browsers()
    register(c)
    register(other, SECOND)
    path = _thread(c)
    site.models[0].replies = ["ANSWER"]
    turn = say(c, path, "luna", "QUESTION")
    part = dict(chat=path.split("/")[-1], id=turn, role="both")
    spec = dict(CREATE, turns=[part])
    result, _ = bind(c, spec)
    assert result["data"]["T1"] == dict(role="both", question="QUESTION", answer="ANSWER")
    with pytest.raises(HTTPException):
        bind(other, spec)
    with pytest.raises(HTTPException):
        bind(c, dict(CREATE, turns=[dict(part, chat=_thread(c).split("/")[-1])]))
    with pytest.raises(HTTPException):
        bind(c, spec, workspace="other")
    with c.web.db() as db:
        model_pref = "work.models." + c.headers["X-Galpi-Workspace"]
        for sql, args in (
            ("INSERT INTO settings VALUES(?,?) ON CONFLICT(name) DO UPDATE SET value=excluded.value", (model_pref, "luna")),
            ("INSERT INTO settings VALUES(?,?) ON CONFLICT(name) DO UPDATE SET value=excluded.value", (model_pref, "solar")),
            ("INSERT INTO galpi_originals(owner,record,model) VALUES(?,?,'luna')", (member(c), turn)),
            ("INSERT INTO galpi_live_use VALUES(?,?,'offline-source')", (member(c), turn)),
            ("INSERT INTO withheld VALUES(?,?)", (member(c), turn)),
            ("INSERT INTO chat_trash VALUES(?,1)", (part["chat"],)),
            ("UPDATE turns SET status='cancelled' WHERE id=?", (turn,)),
            ("UPDATE turns SET epoch=-2 WHERE id=?", (turn,)),
            ("UPDATE turns SET answer='changed' WHERE id=?", (turn,)),
            ("UPDATE turns SET provider='other/history=1/web=0' WHERE id=?", (turn,)),
        ):
            db.execute("SAVEPOINT revoked")
            db.execute(sql, args)
            with pytest.raises(HTTPException):
                result["_check_selection"](db)
            db.execute("ROLLBACK TO revoked")
            db.execute("RELEASE revoked")
        result["_check_selection"](db)
        db.execute("INSERT INTO galpi_originals(owner,record,model) VALUES(?,?,'luna')", (member(c), turn))
    bind(c, spec, model="luna")
    with pytest.raises(HTTPException):
        bind(c, spec, model="solar")


def test_trial_carries_no_create_sources_or_unreviewed_context():
    request = DirectSend(text="시험", files=["QUESTION_FILE"], current_only=True, approve=True)

    def trial(spec):
        return studio.bind(None, "", spec, request, None, "", "")

    applied = trial(dict(studio="test", prompt="REVIEWED"))
    control = trial(dict(studio="control"))
    assert applied["guide"] == control["guide"] + personal._base("REVIEWED")
    assert "REVIEWED" not in dump(applied["writing"])
    assert "data" not in applied and "data" not in control
    for spec in (dict(studio="control", prompt="ORIGINAL"), dict(studio="test", prompt="x", turns=[]),
                 dict(studio="test", prompt=""), dict(studio="test", prompt="x" * 4001),
                 dict(studio="test", prompt="x\0"), dict(studio="control", files=[]), CREATE,
                 dict(CREATE, roles=["other"]), dict(CREATE, skills=[dict(prompt="forged")]),
                 dict(CREATE, turns=[dict(id="id", role="request", chat="chat", answer="forged")]),
                 dict(studio=["create"])):
        with pytest.raises(HTTPException) as error:
            trial(spec)
        assert error.value.status_code == 422


def test_studio_requests_are_independent_and_never_save_a_skill(browsers, site):
    c = browsers()
    register(c)
    registered = act(c, "list").json()["items"]
    assert registered and all(not row["owned"] for row in registered)
    c.put(LUNA + "/memories/new", json=dict(body="PRIVATE_MEMORY", scope="global", confirmed=True)).raise_for_status()
    luna, solar = site.models
    original = _thread(c)
    luna.replies = ["OLD_ANSWER", "ANSWER_KEY"]
    old_file = upload(c, "old.txt", "OLD_FILE")
    first = say(c, original, "luna", "ORIGINAL_INPUT", files=[old_file])
    last = say(c, original, "luna", "UNSELECTED_REQUEST")
    with c.web.db() as db:
        c.web.work.state.store.add_items(db, first, "output", [dict(type="reasoning", encrypted_content="OPAQUE")])
    selected = [dict(chat=original.split("/")[-1], role=role, id=tid)
                for role, tid in (("request", first), ("final", last))]
    example = upload(c, "example.txt", "EXAMPLE_TEXT")
    test_input = upload(c, "new.txt", "NEW_MATERIAL")
    original_memories = c.get(LUNA + "/memories").json()
    calls = _menus(solar)
    solar.replies = ["# 초안\n사용 시점: TEST\n\n## 지침\n- GENERATED [T1, D1]", "CONTROL", "APPLIED"]

    def run(spec, question, attachment):
        response = c.post(LUNA + "/skill-studio/run", json=dict(
            text=question, model="solar", files=[attachment], approve=True, auto_tools=True, use_attached=True,
            onedit=dict(mode="compose", writing=spec)))
        response.raise_for_status()
        chat = c.get(LUNA + "/chats/" + response.headers["X-Galpi-Chat"]).json()
        turn, = chat["turns"]
        assert turn["status"] == "completed"
        assert turn["question"] == question and turn["attachments"] == [attachment] and not turn["parent"]
        proof = turn["receipts"][-1]
        assert proof["currentOnly"] and proof["learningOff"]
        assert proof["writingSkill"] == dict(kind="studio", studio=spec["studio"])
        return dump(solar.inputs[-1])

    draft = run(dict(CREATE, turns=selected, roles=["example"]), studio.DEFAULT_REQUEST, example)
    assert all(x in draft for x in ("ORIGINAL_INPUT", "ANSWER_KEY", "EXAMPLE_TEXT", "D1", "T1", "T2"))
    assert not any(x in draft for x in ("UNSELECTED_REQUEST", "PRIVATE_MEMORY", "OPAQUE", "OLD_FILE",
                                        "OLD_ANSWER", "NEW_MATERIAL", first, last, "P1"))
    control = run(dict(studio="control"), "NEW_TOPIC", test_input)
    applied = run(dict(studio="test", prompt="REVIEWED"), "NEW_TOPIC", test_input)
    assert len(calls) == 3 and all(set(menu) <= {"read"} for menu in calls)
    assert "REVIEWED" not in control and "REVIEWED" in applied
    for payload in (control, applied):
        assert "NEW_MATERIAL" in payload and "NEW_TOPIC" in payload
        assert not any(x in payload for x in ("EXAMPLE_TEXT", "ORIGINAL_INPUT", "UNSELECTED_REQUEST",
                                              "ANSWER_KEY", "GENERATED", "PRIVATE_MEMORY", "CONTROL"))
    assert c.get(LUNA + "/memories").json() == original_memories
    assert act(c, "list").json()["items"] == registered


def test_source_withdrawn_during_generation_cancels_and_retires_inputs(browsers, site):
    c = browsers()
    register(c)
    path = _thread(c)
    source = say(c, path, "luna", "SOURCE_TEXT")
    spec = dict(CREATE, turns=[dict(chat=path.split("/")[-1], id=source, role="request")])
    model = site.models[1]
    original = model.stream

    async def withdraw(inputs, tools, final, cap):
        async for event in original(inputs, tools, final, cap):
            if event[0] == "response":
                with c.web.db() as db:
                    db.execute("INSERT INTO withheld VALUES(?,?)", (member(c), source))
            yield event

    model.stream = withdraw
    response = c.post(LUNA + "/skill-studio/run", json=dict(
        text=studio.DEFAULT_REQUEST, model="solar", approve=True, auto_tools=True, use_attached=True,
        onedit=dict(mode="compose", writing=spec)))
    response.raise_for_status()
    turn, = c.get(LUNA + "/chats/" + response.headers["X-Galpi-Chat"]).json()["turns"]
    assert len(model.inputs) == 1 and "SOURCE_TEXT" in dump(model.inputs[0])
    assert turn["status"] == "cancelled" and not turn["answer"]
    assert "SOURCE_TEXT" not in dump(turn["receipts"])
    with c.web.db() as db:
        assert not db.execute("SELECT 1 FROM items WHERE turn=?", (turn["id"],)).fetchone()
