"""Member session, HTTPS OAuth, durable replay and cross-mailbox checks. Loopback only."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import json
import ssl
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from galpi import works_auth
from scripts.galpi_test_works import WorksLab
from tests.galpi.test_accounts import register, SECOND
from tests.galpi.test_collection import JOBS, HOST, manager, browsers, site, start
from tests.galpi.test_collection_messages import SENT, SUBJECT, table

MAIL = JOBS + "/mail"
CONNECT = MAIL + "/works/connect"
DISCONNECT = MAIL + "/works/disconnect"
CALLBACK = works_auth.CALLBACK
PERSON = ("가람시", "garam@example.org")


@pytest.fixture
def works():
    with WorksLab() as lab:
        lab.configure(HOST)
        yield lab


def redirect(client, lab):
    response = client.post(CONNECT)
    assert response.status_code == 200 and lab.secret not in response.text
    url = response.json()["url"]
    assert url.startswith(lab.base + "/")
    approval = httpx.get(url, verify=ssl.create_default_context(cafile=lab.ca), trust_env=False)
    assert approval.status_code == 302
    return approval.headers["Location"]


def authenticate(client, lab):
    url = redirect(client, lab)
    assert client.get(url).status_code == 200
    assert client.post(CALLBACK).status_code == 204
    assert client.get(MAIL).json()["works"]["connected"]


def test_callback_single_use_bound_to_login(manager, browsers, works):
    other = browsers()
    register(other, SECOND)
    abandoned = redirect(manager, works)
    url = redirect(manager, works)
    assert manager.get(MAIL).json()["works"]["step"] == "waiting"
    assert not other.get(MAIL).json()["works"]["step"]
    store = manager.web.work.state.store
    user = manager.headers["X-Galpi-Workspace"]
    assert not works_auth.status(store, user, HOST, "another-login")["step"]
    assert manager.get(abandoned).status_code == 403
    assert manager.get(CALLBACK + "?code=bad&state=wrong").status_code == 403
    landing = manager.get(url, headers={"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate"})
    assert landing.status_code == 200
    assert manager.get(MAIL).json()["works"]["step"] == "returned"
    assert "no-store" in landing.headers["cache-control"]
    assert all(v in landing.headers["set-cookie"].lower() for v in ("secure", "httponly", "samesite=strict"))
    assert manager.get(url).status_code == 403
    assert manager.post(CALLBACK, headers={"Origin": "https://elsewhere.test"}).status_code == 403
    other.cookies.set(works_auth.COOKIE, manager.cookies.get(works_auth.COOKIE))
    assert other.post(CALLBACK).status_code == 403
    assert not works.calls["authorization_code"]
    assert manager.post(CALLBACK).status_code == 204
    assert not manager.get(MAIL).json()["works"]["step"]
    assert manager.post(CALLBACK).status_code == 403
    assert works.calls["authorization_code"] == 1
    assert not other.get(MAIL).json()["works"]["connected"]
    assert other.get(MAIL + "/sent?provider=works").status_code == 503
    with manager.web.db() as db:
        row = db.execute("SELECT * FROM collection_works_grants").fetchone()
        assert row["sealed"]
        assert db.execute("SELECT COUNT(*) FROM collection_works_state").fetchone()[0] == 0
    visible = landing.text + str(dict(row)) + manager.get(MAIL).text
    assert not any(
        value in visible for value in (works.secret, *works.access, *works.refresh, urlsplit(url).query)
    )
    pending = redirect(manager, works)
    assert not manager.post(DISCONNECT).json()["works"]["connected"]
    assert manager.get(pending).status_code == 403
    assert works.calls["revoke"] == 1 and not works.refresh and not works.access


def test_oauth_events_only_identify_stages(manager, works):
    ops = manager.web.ops
    ops.enabled = True
    url = redirect(manager, works)
    assert manager.get(url).status_code == 200
    receipt = manager.cookies.get(works_auth.COOKIE)
    assert manager.post(CALLBACK).status_code == 204
    events = list(ops.q.queue)
    assert [(row[2], row[3]) for row in events if "works_" in row[2]] == [
        ("teams.works_connect.POST", 200),
        ("web.works_callback.GET", 200),
        ("web.works_callback.POST", 204),
    ]
    query = parse_qs(urlsplit(url).query)
    sensitive = (query["state"][0], query["code"][0], receipt, works.secret, *works.access, *works.refresh)
    assert not any(value in str(events) for value in sensitive)


def test_rotation_is_single_flight_and_no_silent_account_reuse(manager, works):
    authenticate(manager, works)
    user = manager.headers["X-Galpi-Workspace"]
    store = manager.web.work.state.store
    callers = [works_auth.Session(store, user) for _ in range(4)]
    first = next(iter(works.access))
    works.expired.add(first)
    with ThreadPoolExecutor(4) as pool:
        replies = list(pool.map(lambda s: s.get("/mailfolders"), callers))
    assert all(r["mailFolders"] for r in replies)
    assert works.calls["refresh_token"] == 1 and works.calls["invalid_grant"] == 0
    assert works_auth.Session(store, user).access() != first
    works.expired.update(works.access)
    works.refresh.clear()
    assert manager.get(MAIL + "/sent?provider=works").status_code == 503
    assert manager.get(MAIL).json()["works"]["reauth"]
    authenticate(manager, works)
    with pytest.raises(works_auth.Interrupted):
        callers[0].get("/mailfolders")
    assert manager.get(MAIL + "/sent?provider=works").json() == []


def test_real_mail_recovery_uses_original_request_and_job(manager, works):
    authenticate(manager, works)
    works.add(1, SENT, SUBJECT, table(2), recipients=[PERSON])
    item = manager.get(MAIL + "/sent?provider=works&q=교육").json()[0]
    url = MAIL + "/sent/" + item["id"]
    detail = manager.get(url).json()
    path = JOBS + "/" + start(manager).json()["id"]
    link = dict(id=item["id"], recipients=detail["recipients"])
    assert manager.post(path + "/mail", json=link).status_code == 200
    body = table(2, "교육 20명")
    works.add(2, SENT + timedelta(hours=1), SUBJECT, body, author=PERSON, thread=1)
    works.broken.add(2)
    check = path + "/check"
    failed = manager.post(check).json()
    assert not failed["applied"] and failed["mail"]["pending"] == 1
    works.broken.clear()
    works.restart()
    initial = manager.post(check).json()
    assert initial["applied"] == 1 and not initial["mail"]["error"]
    original = works.account
    works.account = "another@example.org"
    works.add(1, SENT, SUBJECT, table(2), recipients=[PERSON])
    works.add(3, SENT + timedelta(hours=2), SUBJECT, table(2, "다른 기관"), author=PERSON, thread=1)
    authenticate(manager, works)
    assert manager.get(url).status_code == 409
    stop = manager.post(check).json()
    assert "다시 연결" in stop["mail"]["error"] and stop["targets"] == initial["targets"]
    assert (3, 1) not in works.downloads
    works.account = original
    authenticate(manager, works)
    works.add(3, SENT + timedelta(hours=3), SUBJECT, body, author=PERSON, thread=1, limited=True)
    works.add(4, SENT + timedelta(hours=4), SUBJECT, body, author=PERSON, thread=1, limited="expired")
    one = manager.post(check).json()
    two = manager.post(check).json()
    assert one["applied"] == two["applied"] == 1
    assert two["mail"]["pending"] == 1 and "만료" in two["mail"]["error"]
    assert two["mail"]["last"] == initial["mail"]["last"]
    assert works.downloads.count((3, -1)) == 1 and (4, -1) not in works.downloads
    assert not works.calls["leaked_authorization"]
    with manager.web.db() as db:
        assert db.execute("SELECT count(*) FROM collection_mail_items").fetchone()[0] == 2
        assert db.execute("SELECT count(*) FROM hwpx_submissions").fetchone()[0] == 1


@pytest.mark.parametrize("marker", ["", " [취합-abcdef0123456789]"])
def test_weekly_selected_request_rejects_other_rounds(manager, works, monkeypatch, marker):
    from galpi import collection, collection_messages, collection_weekly

    monkeypatch.setattr(collection_weekly, "today", collection.today)
    authenticate(manager, works)
    title = SUBJECT + marker
    works.add(1, SENT, title, table(2), recipients=[PERSON])
    item = manager.get(MAIL + "/sent?provider=works").json()[0]
    detail = manager.get(MAIL + "/sent/" + item["id"]).json()
    fields = dict(title=title, requestId="weekly-selected", deadline="2027-01-08",
                  names=json.dumps([PERSON[0]]), weekly=json.dumps(dict(time="16:00")),
                  mail=json.dumps(dict(id=item["id"], recipients=detail["recipients"])),
                  attachment=detail["files"][0]["id"])
    created = manager.post(JOBS, files={k: (None, v) for k, v in fields.items()}).json()
    path = JOBS + "/" + created["id"]
    preview = manager.get(path + "/dispatch?mode=request").json()["subject"]
    assert preview == f"[자료 제출 요청] {SUBJECT} [{collection_messages.reference(created['id'])}]"
    wrong = "Re: " + SUBJECT + " · 2027-01-11 주간 [취합-1234567890abcdef]"
    works.add(2, SENT + timedelta(days=7), wrong, table(2, "다음 주"), author=PERSON)
    works.add(3, SENT + timedelta(days=7), SUBJECT, table(2, "주차 미상"), author=PERSON)
    check = path + "/check"
    board = manager.post(check).json()
    assert not board["applied"] and board["mail"]["ignored"] == 1
    assert (2, 1) not in works.downloads
    candidate, = board["candidates"]
    assert "해당 주" in candidate["reason"]

    # A matching request number can replace missing REST thread metadata.
    original = table(2, "교육 20명")
    works.add(4, SENT + timedelta(days=8), "Re: " + title, original, author=PERSON,
              thread=None if marker else 1)
    for _ in range(2):
        board = manager.post(check).json()
        assert board["applied"] == 1 and len(board["candidates"]) == 1
        source = next(h["source"] for h in board["targets"][0]["history"] if h["state"] == "applied")
        assert manager.get(path + "/files/" + source + "/download").content == original


def test_self_addressed_request_skips_inbox_copy_but_keeps_reply(manager, works):
    authenticate(manager, works)
    author = ("김하늘", works.account)
    works.add(1, SENT, SUBJECT, table(2), recipients=[author])
    mailbox = works.mail[works.account]
    mailbox[2] = dict(mailbox[1], mailId=2, folderId=0)
    # Same sender, subject and second as the request, but a completed attachment.
    reply = table(2, "교육 20명")
    works.add(3, SENT, SUBJECT, reply, author=author, thread=1)
    mailbox[3]["file"]["filename"] = mailbox[1]["file"]["filename"]
    item = manager.get(MAIL + "/sent?provider=works").json()[0]
    detail = manager.get(MAIL + "/sent/" + item["id"]).json()
    path = JOBS + "/" + start(manager, names=[author[0]]).json()["id"]
    link = dict(id=item["id"], recipients=detail["recipients"])
    assert manager.post(path + "/mail", json=link).status_code == 200
    for _ in range(2):
        board = manager.post(path + "/check").json()
        assert not board["mail"]["pending"] and not board["mail"]["error"]
        assert board["applied"] == 1 and not board["candidates"]
        (entry,) = board["targets"][0]["history"]
        assert manager.get(path + "/files/" + entry["source"] + "/download").content == reply
        assert board["mail"]["ignored"] == 1
    assert sorted(works.downloads) == [(1, 1), (1, 1), (2, 1), (3, 1)]


def test_trial_app_replacement_reloads_without_restart(manager, works):
    abandoned = redirect(manager, works)
    works.client, works.secret = "replacement-app", "replacement-credential"
    works.path.write_text(json.dumps(dict(works.settings, client_id=works.client, client_secret=works.secret)))
    assert not manager.get(MAIL).json()["works"]["step"]
    assert manager.get(abandoned).status_code == 403
    authenticate(manager, works)
    assert works.calls["authorization_code"] == 1
    assert manager.get(abandoned).status_code == 403
    assert manager.get(MAIL).json()["works"]["connected"]


def test_environment_and_callback_isolation(manager, works):
    authenticate(manager, works)
    original = works.settings.copy()
    for key, change in (
        ("environment", "another"),
        ("client_id", "different"),
        ("mail_url", works.base + "/other"),
    ):
        works.path.write_text(json.dumps({**original, key: change}))
        assert not manager.get(MAIL).json()["works"]["connected"]
        assert manager.get(MAIL + "/sent?provider=works").status_code == 503
    for callback in (HOST.replace("https:", "http:") + CALLBACK, "https://other.test" + CALLBACK):
        works.path.write_text(json.dumps({**original, "redirect_uri": callback}))
        assert manager.post(CONNECT).status_code == 503
    works.path.write_text(json.dumps(original))
    assert manager.get(MAIL).json()["works"]["connected"]
    works.path.chmod(0o644)
    assert manager.post(CONNECT).status_code == 503


@pytest.mark.parametrize("value, seconds", [
    ("0", 1), (" 2 ", 2), ("86400", 86400), ("86401", 86400),
    ("9" * 5000, 86400), ("0" * 5000 + "30", 30), ("-1", 60),
])
def test_works_pause_bounds(value, seconds):
    assert works_auth._retry_seconds(value) == seconds


def test_works_rejects_invalid_endpoint_ports(works):
    for port in ("0", "65536", "bad", ""):
        url = f"https://127.0.0.1:{port}/token"
        works.path.write_text(json.dumps({**works.settings, "token_url": url}))
        with pytest.raises(works_auth.Interrupted, match=works_auth.LOGIN):
            works_auth.settings(HOST)


def test_untrusted_mail_certificate_preserves_grant(manager, works):
    authenticate(manager, works)
    session = works_auth.Session(manager.web.work.state.store, manager.headers["X-Galpi-Workspace"])
    with WorksLab() as unrelated:
        config = works_auth.Settings(**{**works.settings, "ca": unrelated.ca})
        before = works.calls.copy()
        with pytest.raises(works_auth.Interrupted, match=works_auth.UNAVAILABLE):
            works_auth.request(config, config.mail_url, token=session.access())
        assert works.calls == before
    assert manager.get(MAIL + "/sent?provider=works").json() == []
    assert works.calls["refresh_token"] == 0


@pytest.mark.parametrize("delay, expected", [(30, 30), ("invalid", 60), (10**20, 86400)])
def test_rate_limit_survives_restart_and_refresh_without_rotation(manager, works, monkeypatch, delay, expected):
    authenticate(manager, works)
    store = manager.web.work.state.store
    workspace = manager.headers["X-Galpi-Workspace"]
    works.rotate = False
    first = set(works.refresh)
    for _ in range(2):
        works.expired.update(works.access)
        assert manager.get(MAIL + "/sent?provider=works").json() == []
    assert works.calls["refresh_token"] == 2 and set(works.refresh) == first
    works.add(7, SENT, SUBJECT, table(2), recipients=[PERSON])
    works.limited.add(7)
    works.rate_delay = delay
    clock = works_auth.now()
    monkeypatch.setattr(works_auth, "now", lambda: clock)
    path = "/7/attachments/1"
    with pytest.raises(works_auth.Limited) as limited:
        works_auth.Session(store, workspace).get(path)
    assert limited.value.seconds == expected
    works.restart()
    clock += expected - 1
    with pytest.raises(works_auth.Interrupted, match=works_auth.LIMIT):
        works_auth.Session(store, workspace).get(path)
    assert works.calls["attachment"] == 1
    clock += 2
    assert works_auth.Session(store, workspace).get(path)["data"]
    assert works.calls["attachment"] == 2


def test_oauth_cancellation_and_timeout_invalidate_state(manager, works, monkeypatch):
    url = redirect(manager, works)
    state = parse_qs(urlsplit(url).query)["state"][0]
    assert manager.get(CALLBACK, params=dict(state=state, error="access_denied")).status_code == 403
    assert manager.get(url).status_code == 403
    assert manager.get(MAIL).json()["works"]["step"] == "rejected"
    fresh = redirect(manager, works)
    clock = works_auth.now() + 601
    monkeypatch.setattr(works_auth, "now", lambda: clock)
    assert manager.get(MAIL).json()["works"]["step"] == "expired"
    assert manager.get(fresh).status_code == 403
    assert manager.post(CALLBACK).status_code == 403
    assert not works.calls["authorization_code"]
    clock += 90
    assert not manager.get(MAIL).json()["works"]["step"]


def test_failed_exchange_is_visible_and_cannot_overwrite_retry(manager, works, monkeypatch):
    authenticate(manager, works)
    initial = manager.get(MAIL).json()["works"]
    exchange = works_auth.exchange

    def observe(*args, **kwargs):
        assert manager.get(MAIL).json()["works"]["step"] == "exchange"
        return exchange(*args, **kwargs)

    monkeypatch.setattr(works_auth, "exchange", observe)
    url = redirect(manager, works)
    assert manager.get(url).status_code == 200
    works.codes.clear()
    assert manager.post(CALLBACK).status_code == 403
    assert manager.get(MAIL).json()["works"] == dict(initial, step="failed")
    assert manager.get(url).status_code == 403
    assert manager.post(CALLBACK).status_code == 403
    assert works.calls["invalid_grant"] == 1

    retry = []

    def restart(*args, **kwargs):
        retry.append(redirect(manager, works))
        raise works_auth.Interrupted(works_auth.UNAVAILABLE)

    assert manager.get(redirect(manager, works)).status_code == 200
    monkeypatch.setattr(works_auth, "exchange", restart)
    assert manager.post(CALLBACK).status_code == 403
    assert manager.get(MAIL).json()["works"] == dict(initial, step="waiting")
    monkeypatch.setattr(works_auth, "exchange", observe)
    assert manager.get(retry.pop()).status_code == 200
    assert manager.post(CALLBACK).status_code == 204
    result = manager.get(MAIL).json()["works"]
    assert result["connected"] and not result["step"] and result["generation"] != initial["generation"]
