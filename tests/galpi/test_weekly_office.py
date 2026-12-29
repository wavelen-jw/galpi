"""Both direct bureaus and an intermediate office can contribute to one agency plan."""

from galpi import collection_weekly, weekly_department
from tests.galpi.test_accounts import LUNA, register
from tests.galpi.test_collection import browsers, manager, site
from tests.galpi.test_collection_weekly import clock
from tests.galpi.test_weekly_comparison import path
from tests.galpi.test_weekly_department import VISIT, detail, draft, model, reply, view, write
from tests.galpi.test_weekly_handoff import HANDOFF, TITLE, prepare, send, start
from tests.galpi.test_weekly_manager import AUTO, at, schedule, tick
from tests.galpi.test_weekly_organization import _connection, _destinations, _tasks
from tests.galpi.test_weekly_plan import hwpx, space
from tests.galpi.test_weekly_routes import _request


def _from_folder(sender, folder, model, level="bureau", text=VISIT):
    unit = "민원과" if level == "bureau" else "행정국"
    sid = hwpx(sender, folder, name=f"{unit} {collection_weekly.today()}.hwpx", text=text)
    page = view(sender, level=level, workspace=folder)
    assert next(f for f in page["files"] if f["id"] == sid)["unit"] == unit
    model.replies = [reply(detail(text))]
    return write(sender, dict(draft(page, sid, workspace=folder), title=TITLE, level=level))


def test_office_and_direct_bureau_join_one_agency_plan(manager, browsers, model, at):
    bureau, office, direct = browsers(), browsers(), browsers()
    for i, client in enumerate((bureau, office, direct)):
        register(client, f"office{i}@example.org")
    lower = start(office, "행정국")
    upper = start(manager, "기획조정실", "복지국")
    plan = _from_folder(bureau, space(bureau), model)
    target, = lower["targets"]
    legacy, _ = prepare(bureau, plan, target)
    preview, submit = prepare(bureau, plan, target, level="office", remember=True)
    assert legacy["level"] == "agency" and preview["level"] == "office"
    changed = bureau.post(HANDOFF, json=dict(submit, level="agency"))
    assert changed.status_code == 409 and not office.get(path(lower)).json()["applied"]
    assert send(bureau, submit)["route"] == "pending"
    assert office.get(path(lower)).json()["weekly"]["level"] == "office"
    route, = _tasks(office)["connections"]
    _connection(office, route["id"], "accept")
    destination, = _destinations(bureau, plan)
    assert destination["id"] == route["id"] and destination["level"] == "office"
    assert send(bureau, dict(source=plan["source"], route=route["id"], level="office"))["same"]
    task, = _tasks(bureau)["outgoing"]
    assert (task["level"], task["inputLevel"], task["state"]) == ("office", "bureau", "submitted")

    # The office uses the same consent and scheduling controls as the other levels.
    scheduled = office.post(AUTO, json=schedule(office, lower, level="office"))
    assert scheduled.is_success, scheduled.text
    model.replies = [reply()]
    at()
    tick(manager)
    assert model.inputs[-1][0]["content"].startswith(weekly_department.OFFICE_PROMPT + weekly_department.OFFICE_MARKER)
    combined, = view(office, level="office", job=lower["id"])["plans"]
    assert combined["automatic"] and combined["tasks"][0]["details"] == [f"(행정국) {VISIT}"]
    doc, = office.post(LUNA + "/account/library/lookup", json={"ids": [combined["source"]]}).json()
    assert doc["weeklyPlan"] == "office"

    first, second = upper["targets"]
    route_id = _request(office, combined, manager, first)
    _connection(manager, route_id, "accept")
    task, = _tasks(office)["outgoing"]
    assert (task["level"], task["inputLevel"], task["source"]) == ("agency", "office", combined["source"])
    assert task["state"] == "submitted" and task["job"] == lower["id"]
    direct_plan = _from_folder(direct, space(direct), model)
    legacy, send_direct = prepare(direct, direct_plan, second)
    assert legacy["level"] == "agency" and send(direct, send_direct)["sent"]
    received = manager.get(path(upper)).json()
    assert received["weekly"]["level"] == "agency" and received["applied"] == 2
    page = view(manager, job=upper["id"], level="agency")
    model.replies = [reply(detail(VISIT, "D1:6", "D2:6"))]
    final = write(manager, dict(draft(page, job=upper["id"]), level="agency"))
    task, = final["tasks"]
    assert task["merged"] and task["details"] == [f"(기획조정실·복지국) {VISIT}"]
    assert len(task["evidence"]) == 2


def test_same_folder_route_rejects_other_level_even_after_week_change(manager, browsers, model, clock):
    sender = browsers()
    register(sender, "coordinator@example.org")
    folder = space(sender)
    upper = start(manager, "기획조정실", "행정국")
    routes = {}
    for level, target in zip(("office", "bureau"), upper["targets"], strict=True):
        plan = _from_folder(sender, folder, model, level)
        routes[level] = _request(sender, plan, manager, target)
        _connection(manager, routes[level], "accept")
    # An upgraded direct route has no input_level. It must remain bureau-only.
    with manager.web.db() as db:
        db.execute("UPDATE weekly_routes SET input_level='' WHERE id=?", (routes["bureau"],))
    clock("2027-03-15")
    collection_weekly.tick(manager.web.work.state.store)
    for level, other in (("bureau", "office"), ("office", "bureau")):
        plan = _from_folder(sender, folder, model, level, "3월 24일 민원창구 합동 점검")
        dest, = _destinations(sender, plan)
        assert dest["level"] == "agency" and dest["id"] == routes[level]
        assert not sender.post(HANDOFF, json=dict(source=plan["source"], route=routes[other])).is_success
        request = dict(source=plan["source"], route=routes[level])
        preview = send(sender, request)
        assert not preview["previous"]
        assert send(sender, dict(request, version=preview["version"], confirm=True))["sent"]
    tasks = _tasks(sender)["outgoing"]
    assert {item["inputLevel"]: item["id"] for item in tasks} == routes
    assert all(item["state"] == "submitted" for item in tasks)
    assert _tasks(manager)["managed"][0]["applied"] == 2
