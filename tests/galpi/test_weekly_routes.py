"""An invitation authorizes a single round. Future rounds require the owner's active grant."""

import json
import os
from uuid import uuid4

import pytest

from galpi import collection_weekly
from tests.galpi.test_accounts import EMAIL, LUNA, SECOND, register
from tests.galpi.test_collection import JOBS, ROOT, browsers, invitation, manager, site
from tests.galpi.test_collection_weekly import BASE, change, clock, current, rounds
from tests.galpi.test_weekly_comparison import path
from tests.galpi.test_weekly_department import VISIT, model
from tests.galpi.test_weekly_handoff import HANDOFF, edit, personal, prepare, send, start
from tests.galpi.test_weekly_organization import _connection, _destinations, _tasks
from tests.galpi.test_weekly_plan import PATH as PERSONAL, answer, command, hwpx, space


@pytest.fixture
def owner(browsers):
    client = browsers()
    register(client, SECOND)
    return client


def _request(sender, plan, owner, target, **fields):
    _, request = prepare(sender, plan, target, remember=True, **fields)
    old = _tasks(owner)["connections"]
    receipt = send(sender, request)
    assert receipt["sent"] and receipt["route"] == "pending"
    new, = [c for c in _tasks(owner)["connections"] if c not in old]
    assert not new["active"] and new["name"] == target["name"]
    assert not _destinations(sender, plan)
    return new["id"]


def _connected(sender, owner, model):
    plan = personal(sender, model)
    board = start(owner, "담당")
    route = _request(sender, plan, owner, board["targets"][0])
    _connection(owner, route, "accept")
    return plan, board, route


def _another(sender, model, plan, text, *, folder=None):
    folder = folder or plan["workspace"]
    sid = hwpx(sender, folder, name=uuid4().hex + ".hwpx", text=text)
    model.replies = [answer(text)]
    response = sender.post(PERSONAL, json=command(sender, folder, sid))
    assert response.is_success, response.text
    return response.json()


def test_one_time_preview_and_opt_out_never_enroll(manager, owner, model):
    plan = personal(manager, model)
    board = start(owner, "담당")
    target, = board["targets"]
    prepare(manager, plan, target, remember=True)
    assert not owner.get(path(board)).json()["applied"]
    assert not _tasks(owner)["connections"] and not _tasks(manager)["outgoing"]
    _, once = prepare(manager, plan, target, remember=False)
    changed = manager.post(HANDOFF, json=dict(once, remember=True))
    assert changed.status_code == 409 and not _tasks(owner)["connections"]
    assert send(manager, once)["sent"]
    assert owner.get(path(board)).json()["applied"] == 1
    assert not _destinations(manager, plan) and not _tasks(owner)["connections"]
    assert len(model.inputs) == 1


def _directory(sender, plan):
    result = sender.get(BASE + "/destinations", params=dict(source=plan["source"]))
    assert result.is_success, result.text
    return result.json()


def test_one_time_receipt_shows_only_my_sent_edition_and_follows_private_edits(manager, owner, model, browsers):
    original = personal(manager, model)
    board = start(owner, "개인 담당자")
    target, = board["targets"]
    _, request = prepare(manager, original, target, remember=False)
    assert _directory(manager, original) == {"items": [], "number": 1}
    sent = send(manager, request)
    receipt = dict(number=1, time=sent["time"], same=True)
    assert _directory(manager, original) == dict(items=[], number=1, delivery=receipt)
    # A colleague's correction doesn't reveal the live application or the
    # colleague's document to the holder of a past one-time receipt.
    colleague = browsers()
    register(colleague, "other-writer@example.org")
    other, _ = edit(colleague, personal(colleague, model), VISIT + " 별도 업무")
    assert _directory(colleague, other) == {"items": [], "number": 2}
    _, second = prepare(colleague, other, target)
    send(colleague, second)
    assert _directory(manager, original) == dict(items=[], number=1, delivery=receipt)
    changed, _ = edit(manager, original, VISIT + " 수정")
    assert _directory(manager, changed) == dict(items=[], number=2, delivery=dict(receipt, same=False))
    preview, _ = prepare(manager, changed, target)
    assert preview["delivery"] == dict(receipt, same=False, state="replaced")
    assert not _tasks(manager)["outgoing"]
    assert len(owner.get(path(board)).json()["targets"][0]["history"]) == 2


def test_connected_delivery_tracks_each_recipient_separately_and_flags_pending(manager, owner, model):
    plan, first, a = _connected(manager, owner, model)
    second = start(owner, "다른 담당")
    _, enroll = prepare(manager, plan, second["targets"][0], remember=True)
    assert send(manager, enroll)["route"] == "pending"
    b, = [r["id"] for r in _tasks(owner)["connections"] if not r["active"]]
    _connection(owner, b, "accept")
    changed, _ = edit(manager, plan, VISIT + " 수정")

    def deliveries(current):
        return {item["id"]: item["delivery"] for item in _destinations(manager, current)}

    both = deliveries(changed)
    assert set(both) == {a, b}
    assert all(d["number"] == 1 and d["state"] == "applied" and not d["same"] for d in both.values())
    preview, correction = prepare(manager, changed, first["targets"][0])
    assert preview["delivery"] == both[a]
    send(manager, correction)
    updated = deliveries(changed)
    assert updated[b] == both[b] and updated[a]["same"] and updated[a]["number"] == 2
    empty, _ = edit(manager, changed, "")
    _, correction = prepare(manager, empty, first["targets"][0])
    assert send(manager, correction)["review"]
    assert deliveries(empty)[a]["state"] == "review"
    assert deliveries(empty)[b] == both[b]
    assert owner.get(path(first)).json()["applied"] == 1
    _connection(manager, a, "remove")
    assert _directory(manager, empty)["items"][0]["id"] == b
    assert set(deliveries(empty)) == {b}
    assert len(model.inputs) == 1


def test_only_owner_can_accept_and_only_parties_can_remove(manager, owner, browsers, model):
    guest, stranger = browsers(), browsers()
    register(stranger, "stranger@example.org")
    board = start(owner, "담당")
    target, = board["targets"]
    plan = personal(manager, model)
    route = _request(manager, plan, owner, target)
    pending, = _tasks(manager)["outgoing"]
    assert pending["state"] == "pending" and pending["submitted"] and not pending["review"]
    action = BASE + "/routes/" + route
    payload = dict(source=plan["source"], route=route)
    assert manager.post(HANDOFF, json=payload).status_code in (403, 404, 409)
    assert manager.post(action, json={"action": "accept"}).status_code == 403
    assert guest.get(BASE + "/tasks").status_code == 401
    assert guest.post(action, json={"action": "accept"}).status_code == 401
    for verb in ("accept", "remove"):
        assert stranger.post(action, json={"action": verb}).status_code in (403, 404)
    _connection(owner, route, "accept")
    assert not _tasks(stranger)["outgoing"] and not _tasks(stranger)["connections"]
    assert stranger.get(BASE + "/destinations", params=dict(source=plan["source"])).status_code in (403, 404)
    other = personal(stranger, model)
    assert stranger.post(HANDOFF, json=dict(payload, source=other["source"])).status_code in (403, 404, 409)
    item, = _destinations(manager, plan)
    assert item["id"] == route and target["token"] not in json.dumps([item, _tasks(manager), _tasks(owner)])
    _connection(manager, route, "remove")
    assert not _destinations(manager, plan) and not _tasks(owner)["connections"]
    assert owner.get(path(board)).json()["applied"] == 1
    # Removing a route does not remove the old receipt. A new delivery can request a new grant.
    revised, _ = edit(manager, plan, VISIT + " 현장 확인")
    renewed = _request(manager, revised, owner, target)
    assert renewed != route
    _connection(owner, renewed, "accept")
    assert manager.post(HANDOFF, json=dict(payload, source=revised["source"])).status_code in (403, 404, 409)
    assert [r["id"] for r in _destinations(manager, revised)] == [renewed]


def test_second_holder_of_an_invitation_requires_independent_approval(manager, owner, model, browsers):
    plan, board, one = _connected(manager, owner, model)
    target, = board["targets"]
    colleague = browsers()
    register(colleague, "colleague@example.org")
    revised, _ = edit(colleague, personal(colleague, model), VISIT + " 현장 설명")
    two = _request(colleague, revised, owner, target)
    assert _tasks(manager)["outgoing"][0]["state"] == "replaced"
    assert two != one and [r["id"] for r in _destinations(manager, plan)] == [one]
    assert colleague.post(BASE + "/routes/" + two, json={"action": "accept"}).status_code == 403
    assert not _destinations(colleague, revised)
    _connection(owner, two, "accept")
    assert {r["id"] for r in _tasks(owner)["connections"] if r["active"]} == {one, two}
    assert [r["id"] for r in _destinations(colleague, revised)] == [two]
    _connection(owner, two, "remove")
    assert not _destinations(colleague, revised)
    assert [r["id"] for r in _destinations(manager, plan)] == [one]


def test_reissue_password_and_expiry_revoke_availability(manager, owner, model):
    plan, board, route = _connected(manager, owner, model)
    target, = board["targets"]
    revised, _ = edit(manager, plan, VISIT + " 현장 확인")
    payload = dict(source=revised["source"], route=route)
    preview = send(manager, payload)
    url = path(board) + "/" + target["id"] + "/reissue"
    password = uuid4().hex
    new, = owner.post(url, json=dict(previous=target["token"], password=password)).json()["targets"]
    assert not _tasks(owner)["connections"] and not _destinations(manager, revised)
    stale = manager.post(HANDOFF, json=dict(payload, confirm=True, version=preview["version"]))
    assert stale.status_code in (403, 404, 409, 410)
    assert not manager.post(HANDOFF, json=dict(source=revised["source"], **invitation(new))).is_success
    replacement = _request(manager, revised, owner, new, password=password)
    _connection(owner, replacement, "accept")
    assert replacement != route
    assert password not in json.dumps(_tasks(manager))
    fields = dict(source=revised["source"], route=replacement)
    assert manager.post(HANDOFF, json=fields).status_code == 403
    assert send(manager, dict(fields, password=password))["same"]
    with manager.web.db() as db:
        key = "galpi.guest." + target["doc"]
        row = db.execute("SELECT value FROM settings WHERE name=?", (key,)).fetchone()
        db.execute("UPDATE settings SET value=? WHERE name=?", (json.dumps(dict(json.loads(row[0]), expires=1)), key))
    assert not _destinations(manager, revised)
    assert not manager.post(HANDOFF, json=dict(fields, password=password)).is_success
    assert len(owner.get(path(board)).json()["targets"][0]["history"]) == 2


def test_closed_and_stopped_link_never_accept_pending_corrections(manager, owner, model):
    plan, board, route = _connected(manager, owner, model)
    revised, _ = edit(manager, plan, VISIT + " 주관 부서 변경")
    payload = dict(source=revised["source"], route=route)
    preview = send(manager, payload)
    with manager.web.db() as db:
        db.execute("INSERT INTO collection_closures(job,closed,receipt) VALUES(?,1,?)",
                   (board["id"], json.dumps({"id": "sealed"})))
    assert not _destinations(manager, revised)
    assert not manager.post(HANDOFF, json=dict(payload, confirm=True, version=preview["version"])).is_success
    assert owner.post(path(board) + "/closing", json=dict(action="reopen", receipt="sealed")).is_success
    assert [r["id"] for r in _destinations(manager, revised)] == [route]
    target, = board["targets"]
    link = path(board) + "/" + target["id"] + "/reissue"
    assert owner.post(link, json=dict(previous=target["token"], stop=True)).is_success
    assert not _tasks(owner)["connections"] and not _destinations(manager, revised)
    assert len(owner.get(path(board)).json()["targets"][0]["history"]) == 1


def test_workspace_and_series_roster_identity_survive_calendar_gaps(manager, owner, model, clock):
    plan, board, route = _connected(manager, owner, model)
    other = _another(manager, model, plan, VISIT, folder=space(manager, "다른 업무"))
    assert not _destinations(manager, other)
    assert not manager.post(HANDOFF, json=dict(source=other["source"], route=route)).is_success
    assert change(owner, current(owner), "skip").is_success
    store = manager.web.work.state.store
    clock("2027-03-15")
    collection_weekly.tick(store)
    gap = _another(manager, model, plan, "3월 24일 설명회")
    assert rounds(owner)["2027-03-15"]["state"] == "skipped"
    assert not _destinations(manager, gap)
    assert not manager.post(HANDOFF, json=dict(source=gap["source"], route=route)).is_success
    clock("2027-03-22")
    collection_weekly.tick(store)
    resumed = _another(manager, model, plan, "3월 31일 설명회")
    assert [r["id"] for r in _destinations(manager, resumed)] == [route]
    assert not _destinations(manager, plan)
    # A different template with identical names, title and ordinal carries no old permission.
    base = start(owner, "담당", weekly=False, deadline="2027-03-26")
    assert change(owner, current(owner), "schedule", deadline="2027-04-01", time="16:00", base=base["id"]).is_success
    clock("2027-03-29")
    collection_weekly.tick(store)
    another = _another(manager, model, plan, "4월 7일 설명회")
    assert not _destinations(manager, another)
    assert not manager.post(HANDOFF, json=dict(source=another["source"], route=route)).is_success
    job = rounds(owner)["2027-03-29"]["job"]
    assert not owner.get(JOBS + "/" + job).json()["applied"]
    assert owner.get(path(board)).json()["applied"] == 1


def test_recreating_a_deleted_workspace_does_not_inherit_its_route(manager, owner, model):
    first, board, _ = _connected(manager, owner, model)
    name = first["workspace"]
    archived = manager.post(LUNA + "/workspace-bin", json=dict(workspace=name))
    assert archived.is_success, archived.text
    assert not _tasks(manager)["outgoing"] and not _tasks(owner)["connections"]
    assert space(manager, name) == name
    second = _another(manager, model, first, VISIT + " 새 업무")
    assert not _destinations(manager, second)
    assert owner.get(path(board)).json()["applied"] == 1


def test_read_only_member_has_no_reusable_destination(manager, owner, model):
    plan, board, route = _connected(manager, owner, model)
    target, = board["targets"]
    members = BASE.removesuffix("/weekly") + "/" + target["team"] + "/members"
    assert owner.post(members, json=dict(email=EMAIL, role="view")).is_success
    assert not _destinations(manager, plan)
    assert manager.post(HANDOFF, json=dict(source=plan["source"], route=route)).status_code in (403, 409)
    assert _tasks(manager)["outgoing"][0]["state"] == "waiting"


@pytest.mark.skipif(os.getenv("GALPI_TEST_PG") != "1", reason="isolated PostgreSQL required")
def test_upgrade_keeps_existing_plans_and_routes():
    from galpi.pg_primary import SCHEMA_FILE
    from galpi.pg_transfer import postgres, statement

    scripts = ROOT / "scripts"
    sql = (scripts / "galpi_weekly_routes_upgrade.sql").read_text()
    ddl = sql.partition("BEGIN;\n")[2].partition("\nCOMMIT;")[0]
    assert ddl and ddl in SCHEMA_FILE.read_text()
    namespace = "routes_" + uuid4().hex
    with postgres() as db:
        db.autocommit = True
        db.execute(statement("CREATE SCHEMA {}", namespace))
        try:
            db.execute(statement("SET search_path TO {},pg_temp", namespace))
            db.execute("CREATE TABLE sources(id TEXT PRIMARY KEY)")
            db.execute((scripts / "galpi_weekly_department_upgrade.sql").read_text())
            db.execute("INSERT INTO sources VALUES('plan')")
            db.execute("""INSERT INTO weekly_department_plans(source,job,space,week,request,plan)
                       VALUES('plan','job','','2027-01-18','request','{}')""")
            db.execute(sql)
            db.execute("""INSERT INTO weekly_routes(id,sender,series,origin,level,input_series,space,receipt,submitted_source)
                       VALUES('id','sender','upper','role','bureau','lower','','receipt','plan')""")
            db.execute(sql)
            assert db.execute("SELECT source FROM weekly_department_plans").fetchall() == [("plan",)]
            office = (scripts / "galpi_weekly_office_upgrade.sql").read_text()
            db.execute(office)
            db.execute(office)
            db.execute("CREATE TABLE hwpx_submissions(id TEXT PRIMARY KEY)")
            deliveries = (scripts / "galpi_weekly_deliveries_upgrade.sql").read_text()
            assert deliveries.partition("BEGIN;\n")[2].partition("\nCOMMIT;")[0] in SCHEMA_FILE.read_text()
            db.execute(deliveries)
            db.execute("INSERT INTO hwpx_submissions VALUES('receipt')")
            db.execute("INSERT INTO weekly_deliveries(receipt,sender,source) VALUES('receipt','sender','plan')")
            db.execute(deliveries)
            assert db.execute("SELECT receipt,sender,source FROM weekly_deliveries").fetchall() == [
                ("receipt", "sender", "plan")]
            assert db.execute("SELECT sender,active,input_level FROM weekly_routes").fetchall() == [("sender", 0, "")]
        finally:
            db.rollback()
            db.execute(statement("DROP SCHEMA {} CASCADE", namespace))
