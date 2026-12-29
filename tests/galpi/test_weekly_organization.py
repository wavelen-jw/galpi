"""Three reporting weeks with 19 separate accounts, real receipts and synthetic HWPX."""

from contextlib import ExitStack
import asyncio
from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from galpi import collection_text, collection_weekly, weekly_auto, weekly_manager
from tests.galpi.test_accounts import HOST, register
from tests.galpi.test_collection import JOBS, browsers, invitation, manager, site
from tests.galpi.test_collection_weekly import BASE, clock, rounds
from tests.galpi.test_weekly_comparison import path
from tests.galpi.test_weekly_department import PATH, detail, download, draft, model, reply, view, write
from tests.galpi.test_weekly_handoff import HANDOFF, TITLE, edit, send, start
from tests.galpi.test_weekly_plan import PATH as PERSONAL, answer, command, hwpx, options, space


PEOPLE = range(12)
STAFF = ("현장 담당", "점검 담당", "안내 담당")
DEPARTMENTS = ("민원과", "행정과", "시설과", "교통과")
BUREAUS = ("행정국", "안전국")
AGENCY = "해솔시"


@pytest.fixture
def accounts(manager):
    # Each member signs up from a separate simulated device with its own cookies.
    members = {AGENCY: manager}
    with ExitStack() as close:
        for i, key in enumerate([*PEOPLE, *DEPARTMENTS, *BUREAUS], 1):
            client = TestClient(manager.web, base_url=HOST, headers={"Origin": HOST},
                                client=(f"192.0.2.{i}", 50000))
            close.callback(client.close)
            client.invite = manager.invite
            register(client, f"weekly{i}@example.org")
            members[key] = client
        yield members


def _tasks(client):
    response = client.get(BASE + "/tasks")
    assert response.is_success, response.text
    return response.json()


def _destinations(client, plan):
    response = client.get(BASE + "/destinations", params={"source": plan["source"]})
    assert response.is_success, response.text
    return response.json()["items"]


def _connection(client, route, action):
    response = client.post(BASE + "/routes/" + route, json={"action": action})
    assert response.is_success and response.json()["ok"], response.text


def _deliver(sender, plan, owner, board, target, route, *, correction=False):
    if route:
        # No link or token from this week's board is used to send a plan.
        item, = _destinations(sender, plan)
        assert item["id"] == route and item["name"] == target["name"]
        payload = dict(source=plan["source"], route=route)
    else:
        assert not _destinations(sender, plan)
        payload = dict(source=plan["source"], **invitation(target), remember=True)
    preview = send(sender, payload)
    assert preview["name"] == target["name"] and preview["start"] == plan["start"]
    assert not preview["sent"] and preview["previous"] is correction
    receipt = send(sender, dict(payload, confirm=True, version=preview["version"]))
    assert receipt["sent"] and not receipt["review"]
    if not route:
        assert receipt["route"] == "pending"
        assert not _destinations(sender, plan)
        pending, = [c for c in _tasks(owner)["connections"] if not c["active"]]
        assert pending["name"] == target["name"]
        route = pending["id"]
        _connection(owner, route, "accept")
    tasks = _tasks(sender)
    assert not tasks["saved"]
    outgoing, = tasks["outgoing"]
    assert outgoing["id"] == route and outgoing["state"] == "submitted"
    assert outgoing["name"] == target["name"] and outgoing["deadline"].startswith(board["deadline"])
    return route


def _compile(owner, board, level, event, inputs, model, *, scheduled=False):
    received = owner.get(path(board)).json()
    assert received["applied"] == len(inputs) == len(received["targets"])
    for target, expected in zip(received["targets"], inputs, strict=True):
        latest = next(s for s in target["history"] if s["id"] == target["applied"])
        assert latest["channels"] == ["weekly"]
        assert owner.get(download(latest["source"])).content == expected
    scope = dict(job=board["id"])
    page = view(owner, level=level, **scope)
    request = dict(draft(page, **scope), title=TITLE, level=level)
    assert len(set(request["sources"])) == len(inputs)
    # The same joint action is cited once, with evidence from each actual recipient.
    refs = [f"D{i}:6" for i in range(1, len(inputs) + 1)]
    model.replies = [reply(detail(event, *refs))]
    if scheduled:
        if not page["automation"]["enabled"]:
            assert page["start"] == "2027-03-15"
            response = owner.post(PATH + "/automation", json=dict(action="save", expected="", level=level,
                                  version=page["version"], model=page["model"], job=board["id"],
                                  weekday=0, time="11:00", early=True, updates=True, fullText=True))
            assert response.is_success, response.text
        asyncio.run(weekly_manager.tick(owner.app.work))
        ready = view(owner, **scope, level=level)
        assert ready["automation"]["state"] == "ready", ready["automation"]
        plan, = ready["plans"]
        assert plan["automatic"] and ready["automation"]["merged"] == 1
    else:
        plan = write(owner, request)
    task, = plan["tasks"]
    assert task["merged"] and {e["source"] for e in task["evidence"]} == set(request["sources"])
    item, = _tasks(owner)["managed"]
    assert item["job"] == board["id"] and item["applied"] == item["total"] == len(inputs)
    assert not item["changed"] and item["plans"] and item["source"] == plan["source"]
    return plan


@pytest.mark.parametrize("scheduled", [False, True])
def test_three_weeks_of_individual_department_bureau_and_agency_plans(manager, accounts, clock, model,
                                                                     monkeypatch, scheduled):
    monkeypatch.setattr(weekly_auto, "now", lambda: datetime.combine(
        collection_weekly.today(), datetime.min.time(), tzinfo=collection_weekly.KST).replace(hour=11))
    # All departments ask for the same three roles, and all seven series share a title.
    # A name-based join would deliver at least one report to the wrong owner.
    folders = {i: space(accounts[i]) for i in PEOPLE}
    tree = {name: list(PEOPLE[i*3:i*3 + 3]) for i, name in enumerate(DEPARTMENTS)}
    tree.update({name: DEPARTMENTS[i*2:i*2 + 2] for i, name in enumerate(BUREAUS)})
    tree[AGENCY] = BUREAUS
    for unit, children in tree.items():
        start(accounts[unit], *(STAFF if unit in DEPARTMENTS else children))

    previous, routes, completed, jobs = {}, {}, [], set()
    for week in range(3):
        monday = date(2027, 3, 8) + timedelta(weeks=week)
        clock(monday.isoformat())
        collection_weekly.tick(manager.web.work.state.store)
        event = f"3월 {17 + 7 * week}일 민원창구 합동 점검"
        plans, boards = {}, {}
        for i in PEOPLE:
            client = accounts[i]
            text = f"{event} 현장 {i + 1}구역"
            source = hwpx(client, folders[i], name=f"{monday} 점검안.hwpx", text=text)
            prior = options(client, folders[i])["previous"]
            assert prior == previous.get(i, "")
            files = [prior, source] if prior else [source]
            model.replies = [answer(text, (f"D{len(files)}:6",))]
            response = client.post(PERSONAL, json=command(client, folders[i], *files, previous=prior))
            assert response.is_success, response.text
            plans[i] = response.json()
            if not week:
                saved, = _tasks(client)["saved"]
                assert saved["workspace"] == folders[i] and saved["level"] == "mine"
                assert saved["source"] == plans[i]["source"]
        for unit in tree:
            client = accounts[unit]
            job = rounds(client)[monday.isoformat()]["job"]
            assert job and job not in jobs
            jobs.add(job)
            boards[unit] = client.get(JOBS + "/" + job).json()
            assert boards[unit]["applied"] == 0

        if week == 2:
            # Two people change departments, keeping exactly the same role label.
            # Even a confirmation opened before removal cannot be replayed.
            a, b = DEPARTMENTS[:2]
            for unit in (a, b):
                employee = tree[unit][0]
                sender = accounts[employee]
                route = routes.pop(employee)
                payload = dict(source=plans[employee]["source"], route=route)
                preview = send(sender, payload)
                _connection(accounts[unit], route, "remove")
                assert not _destinations(sender, plans[employee])
                denied = sender.post(HANDOFF, json=dict(payload, confirm=True, version=preview["version"]))
                assert denied.status_code in (403, 404, 409, 410)
                board = boards[unit]
                target = board["targets"][0]
                response = accounts[unit].post(path(board) + "/" + target["id"] + "/reissue",
                                               json={"previous": target["token"]})
                assert response.is_success, response.text
                boards[unit] = response.json()
                assert not boards[unit]["applied"] and boards[unit]["targets"][0]["token"] != target["token"]
                assert sender.post(HANDOFF, json=dict(source=plans[employee]["source"],
                                                      **invitation(target))).status_code == 410
            tree[a][0], tree[b][0] = tree[b][0], tree[a][0]

        for unit, children in tree.items():
            client, board = accounts[unit], boards[unit]
            level = "agency" if unit == AGENCY else "bureau" if unit in BUREAUS else "department"
            originals = []
            for key, target in zip(children, board["targets"], strict=True):
                sender, plan = accounts[key], plans[key]
                routes[key] = _deliver(sender, plan, client, board, target, routes.get(key))
                originals.append(sender.get(download(plan["source"])).content)
            plans[unit] = _compile(client, board, level, event, originals, model, scheduled=scheduled)
            if week == 1 and unit == DEPARTMENTS[0]:
                # Changing the lower receipt must alert the owner, not overwrite their plan.
                key = children[0]
                sender = accounts[key]
                before = plans[unit]
                raw = client.get(download(before["source"])).content
                revised, originals[0] = edit(sender, plans[key], event + " 점검 장소 변경")
                plans[key] = revised
                _deliver(sender, revised, client, board, board["targets"][0], routes[key], correction=True)
                item, = _tasks(client)["managed"]
                assert item["changed"] == [STAFF[0]] and item["applied"] == 3
                assert client.get(download(before["source"])).content == raw
                plans[unit] = _compile(client, board, level, event, originals, model)
                assert plans[unit]["source"] != before["source"]
        assert len(set(routes.values())) == 18
        previous = {i: plans[i]["source"] for i in PEOPLE}
        final = plans[AGENCY]
        assert final["start"] == (monday + timedelta(weeks=1)).isoformat()
        raw = manager.get(download(final["source"])).content
        body = " ".join(collection_text.paragraphs(collection_text.roots(raw)))
        assert body.count(event) == 1 and all(name in body for name in BUREAUS)
        completed.append((final["source"], raw))

    assert len(jobs) == 21 and len(model.inputs) == 3 * 19 + 1
    for sid, raw in completed:
        assert manager.get(download(sid)).content == raw
