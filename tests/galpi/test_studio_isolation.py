"""Account studio runs remain available to the author without becoming ordinary history."""
from types import SimpleNamespace

from galpi.backend import navigation, runs
from galpi.core.indexing import HistoryIndex
from galpi.core.tools import Sources
from galpi.onedit.review import answer
from tests.galpi.test_account_continuity import say
from tests.galpi.test_accounts import SECOND, SIDEBAR, browsers, register
from tests.galpi.test_application import action, result
from tests.galpi.test_personal_skills import member
from tests.galpi.test_skill_creation import RUN, request
from tests.galpi.test_website import LUNA, SOLAR, _thread, site
from tests.galpi.test_writing import compose


def run(c, *, model="luna", workspace="", **spec):
    if spec["studio"] == "create":
        spec.update(turns=[], roles=[], skills=[])
    payload = request(text="orchard STUDIO_INPUT", model=model)
    response = c.post(RUN, json=dict(payload, onedit=compose(**spec), workspace=workspace))
    response.raise_for_status()
    cid = response.headers["X-Galpi-Chat"]
    chat = c.get(LUNA + "/chats/" + cid).json()
    turn, = chat["turns"]
    assert chat["studio"] and turn["status"] == "completed"
    return cid, turn["id"]


def history(c):
    response = c.post(LUNA + "/onedit/studio-history", json=dict(offset=0))
    response.raise_for_status()
    return {r["chat"]: r["id"] for r in response.json()["items"]}


def test_runs_are_only_listed_in_studio_and_can_still_open_in_onedit(browsers, site):
    c, other = browsers(), browsers()
    register(c)
    register(other, SECOND)
    site.models[0].replies = ["DRAFT", "CONTROL"]
    site.models[1].replies = ["TRIAL_OUTPUT"]
    initial = c.get(LUNA + "/memories").json()
    draft = run(c, studio="create")
    control = run(c, studio="control")
    space = c.post(LUNA + "/workspaces", json=dict(title="현장 운영")).json()["name"]
    cid, tid = run(c, studio="test", prompt="검토한 지침", model="solar", workspace=space)
    hub = LUNA + "/workspace-hub"
    assert not c.get(hub, params=dict(workspace=space)).json()["chats"]
    assert c.put(hub, json=dict(workspace=space, chat=cid)).status_code == 404
    assert not c.get(LUNA + "/chats").json()
    assert not c.get(SOLAR + "/chats", params=dict(q="orchard")).json()
    page = c.get(SIDEBAR, headers={"x-sidebar-pages": "1", "x-sidebar-focus": cid}).json()
    assert not any(page[key] for key in ("chats", "focused", "activity", "running"))
    assert c.get(LUNA + "/memories").json() == initial
    assert c.get(LUNA + "/turns/" + tid + "/origin").status_code == 404
    assert history(c) == dict([draft, control, (cid, tid)])
    assert not history(other)
    path = LUNA + "/chats/" + cid
    assert other.get(path).status_code == 404
    assert c.post(path + "/send", json=dict(text="next", approve=True, model="luna", parent=tid)).status_code == 404
    assert c.post(path + "/branch", json=dict(before=tid, explicit=True)).status_code == 404
    assert c.delete(path).status_code == 404
    with c.web.db() as db:
        assert not runs.pending(db, member(c))
        session = SimpleNamespace(chat=cid, owner=member(c))
        assert answer(c.web.work.state.store, db, session, tid) == "TRIAL_OUTPUT"


def test_personalized_search_reads_and_index_recovery_skip_studio(browsers, site):
    c = browsers()
    register(c)
    one, two = site.models
    one.replies = ["STUDIO_OUTPUT", "ordinary orchard answer"]
    cid, tid = run(c, studio="control")
    prior = say(c, _thread(c), "luna", "ordinary orchard question")
    two.replies = [action("search_in", "past", collection="conversations", source=None, query="orchard"),
                   action("read", "direct", source=tid, start=1, count=1), "done"]
    last = say(c, _thread(c), "solar", "다른 대화에 있는 orchard 자료")
    assert prior in str(result(two, "past"))
    assert "STUDIO_OUTPUT" not in str(result(two, "direct"))
    assert "STUDIO_" not in str(two.inputs)
    store = c.web.work.state.store
    with c.web.db() as db:
        row = db.execute("SELECT epoch,provider FROM turns WHERE id=?", (tid,)).fetchone()
        dest, _, policy = row["provider"].partition("/history=")
        ev = Sources(store, member(c), row["epoch"], True, True, dest)
        ev.policy_id = policy
        assert {r["id"] for r in ev.history_records(db, visible_ids=[tid, prior])} == {prior}
        assert not ev.history_records(db, tid, recall_before=last).fetchone()
        assert not store.admitted(db, member(c), tid, row["epoch"], row["provider"])
    scan = SimpleNamespace(store=store, closed=False)
    assert {job.key for job in HistoryIndex._recover(scan) if job.kind == "turn"} == {prior, last}
    assert cid not in str(c.get(SIDEBAR).json())


def test_upgrade_keeps_originals_and_user_followups(browsers, site):
    c = browsers()
    register(c)
    site.models[0].replies = ["OLD_DRAFT", "OLD_TRIAL", "regular answer", "plain text"]
    plain, draft = run(c, studio="create")
    mixed, trial = run(c, studio="control")
    # Recreate the previous release's records without a marker, including
    # an ordinary follow-up authored after a studio run.
    with c.web.db() as db:
        db.execute("DELETE FROM settings WHERE name='navigation.studio.v1' OR starts_with(name,'studio.turn.')")
    followup = say(c, LUNA + "/chats/" + mixed, "luna", "ordinary followup")
    regular = _thread(c)
    say(c, regular, "luna", '스킬 시험 · "studio"')
    with c.web.db() as db:
        navigation.initialize(db)
    assert history(c) == {plain: draft}
    assert {t["id"] for t in c.get(LUNA + "/chats").json()} == {mixed, regular.split("/")[-1]}
    assert c.get(LUNA + "/chats/" + plain).json()["turns"][0]["answer"] == "OLD_DRAFT"
    path = LUNA + "/chats/" + mixed
    detail = c.get(path).json()
    assert c.post(path + "/branch", json=dict(before=followup, explicit=True)).status_code == 404
    retry = dict(text="orchard STUDIO_INPUT", approve=True, model="luna", parent=followup, retry_of=trial)
    assert c.post(path + "/send", json=retry).status_code == 409
    assert not detail.get("studio")
    assert [t["answer"] for t in detail["turns"]] == ["OLD_TRIAL", "regular answer"]
    assert not c.get(LUNA + "/chats", params=dict(q="OLD_TRIAL")).json()
    # A UIUX search hit and its jump target must refer to the ordinary
    # follow-up, even when the recovered conversation has a studio root.
    hit, = c.get(LUNA + "/chats", params=dict(q="regular answer")).json()
    assert hit["id"] == mixed and hit["match"]["kind"] == "answer"
    assert hit["match"]["turnId"] == followup and hit["match"]["hit"] == "regular answer"
    page = c.get(path, params=dict(at=hit["match"]["turnId"], snapshot=hit["head"], limit=1)).json()
    assert [t["answer"] for t in page["turns"]] == ["regular answer"]
    store = c.web.work.state.store
    with c.web.db() as db:
        row = db.execute("SELECT epoch,provider FROM turns WHERE id=?", (followup,)).fetchone()
        admitted = store.admitted(db, member(c), followup, row["epoch"], row["provider"])
        assert [t["id"] for t in admitted] == [followup]
