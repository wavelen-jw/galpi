"""Forward the reviewed HWPX, not the inputs or an editable library reference."""

from concurrent.futures import ThreadPoolExecutor
import json
from urllib.parse import quote
from uuid import uuid4

from tests.galpi.test_accounts import EMAIL, LUNA, SECOND, register
from tests.galpi.test_collection import JOBS, browsers, invitation, manager, site
from tests.galpi.test_collection_review import form
from tests.galpi.test_collection_weekly import clock
from tests.galpi.test_editions import files
from tests.galpi.test_teams import API
from tests.galpi.test_weekly_comparison import path
from tests.galpi.test_weekly_department import PATH as COMBINE, VISIT, detail, download, draft, model, reply, view, write
from tests.galpi.test_weekly_plan import PATH as PERSONAL, answer, command, hwpx, space


HANDOFF = API + "/weekly/handoff"
TITLE = "주간업무계획"


def start(client, *names, deadline="2027-03-11", weekly=True):
    fields = dict(requestId=uuid4().hex, title=TITLE, deadline=deadline, names=json.dumps(names))
    if weekly:
        fields["weekly"] = json.dumps(dict(time="16:00"))
    response = client.post(JOBS, data=fields, files={"file": ("계획.hwpx", form(title=TITLE))})
    assert response.is_success, response.text
    return response.json()


def personal(client, model):
    folder = space(client)
    source = hwpx(client, folder, text=VISIT)
    model.replies = [answer(VISIT)]
    result = client.post(PERSONAL, json=command(client, folder, source))
    assert result.is_success, result.text
    return result.json()


def edit(client, plan, text):
    doc = files(client)[plan["source"]]
    body = form(text, title=TITLE)
    result = client.post(LUNA + "/files", params=dict(workspace=plan["workspace"]), content=body, headers={
        "x-filename": quote(doc["name"]), "x-version-base": doc["id"], "x-version-token": doc["historyToken"]})
    assert result.is_success, result.text
    return dict(plan, source=result.json()["id"]), body


def send(sender, data):
    response = sender.post(HANDOFF, json=data)
    assert response.is_success, response.text
    return response.json()


def prepare(sender, plan, target, **extra):
    payload = dict(source=plan["source"], **invitation(target), **extra)
    preview = send(sender, payload)
    assert preview["name"] == target["name"] and preview["title"] == TITLE
    assert (preview["start"], preview["end"]) == (plan["start"], plan["end"])
    assert target["token"] not in json.dumps(preview)
    return preview, dict(payload, confirm=True, version=preview["version"])


def test_three_handoffs_copy_only_saved_bytes_and_require_new_ai_consent(manager, model, browsers):
    person = personal(manager, model)
    private = person["tasks"][0]["evidence"][0]["source"]
    plan, body = edit(manager, person, VISIT + " 직접 검토한 문장")
    lookup = LUNA + "/account/library/lookup"
    mine = manager.post(lookup, json={"ids": [person["source"], plan["source"], private]}).json()
    assert [(r["id"], r["weeklyPlan"]) for r in mine if r.get("weeklyPlan")] == [(plan["source"], "personal")]
    sender = manager
    for i, (level, name) in enumerate((("department", "김담당"), ("bureau", "민원과"), ("agency", "행정국"))):
        recipient = browsers()
        register(recipient, f"owner{i}@example.org")
        board = start(recipient, name)
        target, = board["targets"]
        preview, submit = prepare(sender, plan, target)
        assert preview["level"] == level and not preview["previous"] and not preview["sent"]
        assert not preview["issues"] and not recipient.get(path(board)).json()["applied"]
        assert send(sender, submit)["sent"]
        assert len(model.inputs) == i + 1
        after = recipient.get(path(board)).json()
        current, = after["targets"]
        assert after["applied"] == 1 and current["status"] == "submitted"
        assert not current["revising"] and current["draft"] == target["draft"]
        row, = current["history"]
        copy = row["source"]
        assert row["id"] == current["applied"] and row["channels"] == ["weekly"]
        assert copy != plan["source"] and recipient.get(download(copy)).content == body
        received = recipient.post(lookup, json={"ids": [copy, plan["source"], private]}).json()
        assert len(received) == 1 and received[0]["id"] == copy and "weeklyPlan" not in received[0]
        assert sender.get(download(copy)).status_code == 404
        assert recipient.get(download(plan["source"])).status_code == 404
        assert recipient.get(download(private)).status_code == 404
        assert sender.get(path(board)).status_code == 404
        scope = dict(job=board["id"])
        round_info, = view(recipient)["rounds"]
        assert round_info["id"] == board["id"] and round_info["level"] == level
        page = view(recipient, level=level, **scope)
        request = dict(draft(page, **scope), title=TITLE, level=level)
        assert request["sources"] == [copy]
        assert recipient.post(COMBINE, json=dict(request, fullText=False)).status_code == 403
        assert len(model.inputs) == i + 1
        model.replies = [reply(detail(VISIT + " 직접 검토한 문장"))]
        plan = write(recipient, request)
        assert "직접 검토한 문장" in model.inputs[-1][0]["content"]
        generated, = recipient.post(lookup, json={"ids": [plan["source"]]}).json()
        assert generated["weeklyPlan"] == level
        sender = recipient
        body = sender.get(download(plan["source"])).content
    assert len(model.inputs) == 4
    # The agency plan is the last output even if a further valid invitation exists.
    other = start(manager, "행정국")["targets"][0]
    result = sender.post(HANDOFF, json=dict(source=plan["source"], **invitation(other)))
    assert result.status_code in (409, 422) and result.json()["detail"] == "weekly_handoff_level"


def test_two_people_with_identical_plans_keep_distinct_receipts_and_joint_evidence(manager, model, browsers):
    job = start(manager, "민원담당", "현장담당")
    for index, target in enumerate(job["targets"]):
        sender = browsers()
        register(sender, f"staff{index}@example.org")
        _, submit = prepare(sender, personal(sender, model), target)
        assert send(sender, submit)["sent"]
    board = manager.get(path(job)).json()
    assert board["weekly"]["level"] == "department" and board["applied"] == 2
    scope = dict(job=job["id"])
    command = draft(view(manager, **scope), **scope)
    assert len(set(command["sources"])) == 2
    model.replies = [reply(detail(VISIT, "D1:6", "D2:6"))]
    plan = write(manager, command)
    task, = plan["tasks"]
    assert task["merged"] and task["details"] == [VISIT]
    assert {r["source"] for r in task["evidence"]} == set(command["sources"])


def test_confirmation_pins_source_destination_and_previous_application(manager, model, browsers):
    recipient = browsers()
    register(recipient, SECOND)
    original = personal(manager, model)
    board = start(recipient, "가람", "누리")
    first, other = board["targets"]
    _, old = prepare(manager, original, first)
    assert manager.post(HANDOFF, json=dict(old, **invitation(other))).status_code == 409
    revision, reviewed = edit(manager, original, VISIT + " 오전 회의")
    assert manager.post(HANDOFF, json=old).status_code == 409
    assert manager.post(HANDOFF, json=dict(old, source=revision["source"])).status_code == 409
    assert not recipient.get(path(board)).json()["applied"]
    preview, submit = prepare(manager, revision, first)
    assert preview["number"] == 2
    with ThreadPoolExecutor(2) as pool:
        receipts = list(pool.map(lambda _: send(manager, submit), range(2)))
    assert all(item["sent"] and not item["review"] for item in receipts)
    assert send(manager, submit)["sent"]
    duplicate, _ = prepare(manager, revision, first)
    assert duplicate["sent"] and duplicate["same"]
    newer, updated = edit(manager, revision, VISIT + " 오후 회의")
    before, empty = recipient.get(path(board)).json()["targets"]
    assert not empty["history"]
    one, = before["history"]
    assert recipient.get(download(one["source"])).content == reviewed
    preview, correction = prepare(manager, newer, first)
    assert preview["previous"] and not preview["same"]
    assert send(manager, correction)["sent"]
    assert manager.post(HANDOFF, json=submit).status_code == 409
    current = recipient.get(path(board)).json()
    assert current["applied"] == 1
    target = current["targets"][0]
    two, previous = target["history"]
    assert previous["id"] == one["id"] and target["applied"] == two["id"]
    assert recipient.get(download(two["source"])).content == updated
    assert recipient.get(download(previous["source"])).content == reviewed
    assert manager.get(download(revision["source"])).content == reviewed


def test_rejected_links_and_out_of_scope_files_never_affect_round(manager, model, browsers):
    recipient = browsers()
    register(recipient, SECOND)
    plan = personal(manager, model)
    board = start(recipient, "가람")
    target, = board["targets"]
    payload = dict(source=plan["source"], **invitation(target))
    assert browsers().post(HANDOFF, json=payload).status_code == 401
    assert recipient.post(HANDOFF, json=payload).status_code in (403, 404)
    assert manager.post(HANDOFF, json=dict(payload, confirm=True)).status_code == 409
    malformed = manager.post(HANDOFF, json=dict(payload, token=target["token"] + "!"))
    assert malformed.status_code == 422 and target["token"] not in malformed.text
    private = plan["tasks"][0]["evidence"][0]["source"]
    assert manager.post(HANDOFF, json=dict(payload, source=private)).status_code in (403, 404, 422)
    for wrong, code in ((start(recipient, "일반", weekly=False), "round"),
                        (start(recipient, "다음 회차", deadline="2027-03-18"), "period")):
        other = wrong["targets"][0]
        failed = manager.post(HANDOFF, json=dict(payload, **invitation(other)))
        assert failed.status_code in (409, 422) and failed.json()["detail"] == "weekly_handoff_" + code
        assert not recipient.get(path(wrong)).json()["applied"]
    _, pending = prepare(manager, plan, target)
    members = API + "/" + target["team"] + "/members"
    assert recipient.post(members, json=dict(email=EMAIL, role="view")).is_success
    assert manager.post(HANDOFF, json=pending).status_code == 403
    with manager.web.db() as db:
        key = "galpi.guest." + target["doc"]
        record = json.loads(db.execute("SELECT value FROM settings WHERE name=?", (key,)).fetchone()[0])
        db.execute("UPDATE settings SET value=? WHERE name=?", (json.dumps(dict(record, expires=1)), key))
    assert manager.post(HANDOFF, json=pending).status_code == 410
    assert not recipient.get(path(board)).json()["applied"] and len(model.inputs) == 1


def test_reissued_protected_and_closed_links_are_rechecked_at_submission(manager, model, browsers):
    recipient = browsers()
    register(recipient, SECOND)
    plan = personal(manager, model)
    board = start(recipient, "가람")
    target, = board["targets"]
    _, old = prepare(manager, plan, target)
    link = path(board) + "/" + target["id"] + "/reissue"
    password = uuid4().hex
    change = dict(previous=target["token"], password=password)
    protected, = recipient.post(link, json=change).json()["targets"]
    assert manager.post(HANDOFF, json=old).status_code == 410
    missing = manager.post(HANDOFF, json=dict(source=plan["source"], **invitation(protected)))
    assert missing.status_code == 403 and missing.json()["detail"] == "weekly_handoff_password"
    wrong = dict(source=plan["source"], **invitation(protected), password=uuid4().hex)
    assert manager.post(HANDOFF, json=wrong).status_code == 403
    preview, submit = prepare(manager, plan, protected, password=password)
    assert password not in json.dumps(preview)
    assert manager.post(HANDOFF, json=dict(submit, password=uuid4().hex)).status_code == 403
    assert send(manager, submit)["sent"]
    correction, _ = edit(manager, plan, VISIT + " 변경")
    _, pending = prepare(manager, correction, protected, password=password)
    with manager.web.db() as db:
        db.execute("INSERT INTO collection_closures(job,closed,receipt) VALUES(?,1,?)",
                   (board["id"], json.dumps({"id": "sealed"})))
    assert manager.post(HANDOFF, json=pending).status_code == 423
    assert recipient.post(path(board) + "/closing", json=dict(action="reopen", receipt="sealed")).is_success
    assert recipient.post(link, json=dict(previous=protected["token"], stop=True)).is_success
    assert manager.post(HANDOFF, json=pending).status_code == 410
    assert len(recipient.get(path(board)).json()["targets"][0]["history"]) == 1


def test_pending_revision_does_not_replace_applied_or_allow_a_stale_choice(manager, model, browsers):
    recipient = browsers()
    register(recipient, SECOND)
    board = start(recipient, "가람")
    target, = board["targets"]
    plan = personal(manager, model)
    _, first = prepare(manager, plan, target)
    assert send(manager, first)["sent"]
    applied = recipient.get(path(board)).json()["targets"][0]["applied"]
    # A second reviewer can prepare a different plan with the same valid invitation.
    other = browsers()
    register(other, "other@example.org")
    alternative, _ = edit(other, personal(other, model), VISIT + " 별도 원고")
    _, stale = prepare(other, alternative, target)
    empty, _ = edit(manager, plan, "")
    preview, pending = prepare(manager, empty, target)
    assert preview["issues"] and not preview["sent"]
    assert send(manager, pending)["review"]
    assert send(manager, pending)["review"]
    assert other.post(HANDOFF, json=stale).status_code == 409
    current = recipient.get(path(board)).json()["targets"][0]
    assert current["status"] == "review" and current["applied"] == applied and len(current["history"]) == 2
    fixed, _ = edit(manager, empty, VISIT + " 변경된 일정")
    _, correction = prepare(manager, fixed, target)
    assert not send(manager, correction)["review"]
    latest = recipient.get(path(board)).json()["targets"][0]
    assert latest["status"] == "submitted" and latest["applied"] != applied and len(latest["history"]) == 3


def test_linked_content_restrictions_rechecked_even_after_preview(manager, model, browsers):
    recipient = browsers()
    register(recipient, SECOND)
    board = start(recipient, "가람")
    plan = personal(manager, model)
    _, submit = prepare(manager, plan, board["targets"][0])
    owner = "@account-" + manager.headers["X-Galpi-Workspace"]
    sid = plan["source"]
    with manager.web.db() as db:
        db.execute("INSERT INTO galpi_originals VALUES(?,?,?)", (sid, owner, "luna"))
    assert manager.post(HANDOFF, json=submit).status_code == 403
    with manager.web.db() as db:
        db.execute("DELETE FROM galpi_originals WHERE record=?", (sid,))
        db.execute("INSERT INTO galpi_live_use VALUES(?,?,?)", (owner, sid, "connection"))
    assert manager.post(HANDOFF, json=submit).status_code == 403
    assert not recipient.get(path(board)).json()["applied"]


def test_plan_level_belongs_to_one_target_and_a_round_cannot_feed_itself(manager, model):
    person = personal(manager, model)
    board = start(manager, "기획담당", "민원과")
    first, second = board["targets"]
    _, send_person = prepare(manager, person, first)
    assert send(manager, send_person)["sent"]
    job = dict(job=board["id"])
    model.replies = [reply()]
    combined = write(manager, dict(draft(view(manager, **job), **job), title=TITLE))
    assert manager.post(HANDOFF, json=dict(source=combined["source"], **invitation(second))).status_code in (409, 422)
    # A different round with two targets can receive different levels.
    next_round = start(manager, "별도 담당", "별도 과")
    a, b = next_round["targets"]
    _, one = prepare(manager, person, a)
    assert send(manager, one)["sent"]
    conflict = manager.post(HANDOFF, json=dict(source=combined["source"], **invitation(a)))
    assert conflict.status_code in (409, 422)
    preview, two = prepare(manager, combined, b)
    assert preview["level"] == "bureau"
    assert send(manager, two)["sent"]
    assert manager.get(path(next_round)).json()["applied"] == 2
    mixed = next(r for r in view(manager)["rounds"] if r["id"] == next_round["id"])
    assert not mixed.get("level")


def test_lower_round_correction_invalidates_upper_plan_before_confirmation(manager, model):
    person = personal(manager, model)
    lower = start(manager, "기획담당")
    target, = lower["targets"]
    _, first = prepare(manager, person, target)
    assert send(manager, first)["sent"]
    job = dict(job=lower["id"])
    model.replies = [reply()]
    combined = write(manager, dict(draft(view(manager, **job), **job), title=TITLE))
    upper = start(manager, "기획과")
    _, pending = prepare(manager, combined, upper["targets"][0])
    corrected, _ = edit(manager, person, VISIT + " 변경 일정")
    _, change = prepare(manager, corrected, target)
    assert send(manager, change)["sent"]
    rejected = manager.post(HANDOFF, json=pending)
    assert rejected.status_code == 409 and rejected.json()["detail"] == "weekly_handoff_stale"
    assert not manager.get(path(upper)).json()["applied"]
    assert len(model.inputs) == 2


def test_edit_received_weekly_as_shared_copy_preserves_original_and_sender(manager, model, browsers):
    owner = browsers()
    register(owner, SECOND)
    initial = personal(manager, model)
    board = start(owner, "담당")
    link, = board["targets"]
    _, submit = prepare(manager, initial, link)
    send(manager, submit)
    target, = owner.get(path(board)).json()["targets"]
    endpoint = path(board) + "/" + target["id"] + "/draft"
    args = dict(id=target["applied"], base=target["draft"], previous=target["applied"], stamp=target["stamp"])
    assert manager.post(endpoint, json=args).status_code == 404
    assert owner.post(endpoint, json=dict(args, base="stale")).status_code == 409
    response = owner.post(endpoint, json=args)
    assert response.is_success, response.text
    copied, = response.json()["targets"]
    assert copied["token"] == target["token"] and not copied["dirty"]
    assert copied["applied"] == target["applied"] and copied["draft"] != target["draft"]
    original = manager.get(download(initial["source"])).content
    assert owner.get(path(board) + "/files/" + copied["draft"] + "/download").content == original
    assert owner.get(download(copied["history"][0]["source"])).content == original

    amended, _ = edit(manager, initial, VISIT + " 수정")
    _, resubmit = prepare(manager, amended, link)
    send(manager, resubmit)
    latest, = owner.get(path(board)).json()["targets"]
    assert latest["applied"] != copied["applied"] and latest["draft"] == copied["draft"]
    assert owner.post(endpoint, json=dict(args, previous=latest["applied"], base=latest["draft"])).status_code == 404
    assert manager.get(download(initial["source"])).content == original


def test_plan_text_is_local_to_latest_owner_edition(manager, model, browsers):
    other = browsers()
    register(other, SECOND)
    plan = personal(manager, model)
    prefix = PERSONAL + "/"
    older = prefix + plan["source"] + "/text"
    assert manager.get(older).is_success
    assert other.get(older).status_code == 404
    private = plan["tasks"][0]["evidence"][0]["source"]
    assert manager.get(prefix + private + "/text").status_code == 403
    new, _ = edit(manager, plan, VISIT + " 온편집에서 추가")
    assert manager.get(older).status_code == 409
    current = prefix + new["source"] + "/text"
    assert other.get(current).status_code == 404
    response = manager.get(current)
    assert response.is_success, response.text
    assert "온편집에서 추가" in " ".join(response.json()["paragraphs"])
    assert len(model.inputs) == 1
