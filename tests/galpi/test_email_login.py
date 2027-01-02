from tests.galpi.test_accounts import (
    browsers,
    site,
    register,
    EMAIL,
    SECOND,
    SESSION,
    LUNA,
)

BASE = "/work/account/"


class Mail:
    otp = True

    def __init__(self):
        self.sent = {}

    def notify(self, email, code=None):
        self.sent[email] = code


def enable(c):
    a = c.web.accounts
    c.web.accounts = type(a)(a.db, a.archive, a.models, mailer=Mail())
    return c.web.accounts.mailer


def verify(c, email, mail):
    start = c.post(BASE + "send-code", json=dict(email=email))
    assert start.status_code == 200, start.text
    args = dict(email=email, challenge=start.json()["challenge"], otp=mail.sent[email])
    r = c.post(BASE + "verify-code", json=args)
    assert r.status_code == 200, r.text
    assert c.post(BASE + "verify-code", json=args).status_code == 401
    return dict(email=email, challenge=r.json()["challenge"])


def test_transition(browsers):
    c = browsers()
    password = register(c)
    uid = c.headers["X-Galpi-Workspace"]
    m = enable(c)
    b = browsers()
    args = verify(b, EMAIL, m)
    assert b.post(BASE + "complete", json=args).status_code == 401
    assert (
        b.post(BASE + "login", json=dict(email=EMAIL, password=password)).status_code
        == 403
    )
    r = b.post(BASE + "complete", json=dict(args, password=password))
    assert r.status_code == 200, r.text
    assert b.get(SESSION).json()["workspace"] == uid
    assert not c.get(SESSION).json()["workspace"]
    assert b.post(BASE + "complete", json=args).status_code == 401


def test_join_and_admin(browsers, monkeypatch):
    a, b = browsers(), browsers()
    m = enable(a)
    for c, email in ((a, EMAIL), (b, SECOND)):
        args = verify(c, email, m)
        r = c.post(
            BASE + "complete",
            json=dict(args, name="가상", code=c.invite, remember=True),
        )
        assert r.status_code == 200, r.text
        c.headers["X-Galpi-Workspace"] = c.get(SESSION).json()["workspace"]
        assert c.get("/work/solar/api/experience").json()["installed"]
    monkeypatch.setenv("GALPI_OPS_ADMINS", a.headers["X-Galpi-Workspace"])

    def call(c, action, **kw):
        return c.post(BASE + "manage", json=dict(action=action, **kw))

    assert call(b, "members").status_code == 403
    assert len(call(a, "members").json()["members"]) == 2
    assert call(b, "devices").json()["devices"][0]["current"]
    uid = b.headers["X-Galpi-Workspace"]
    assert call(a, "models", id=uid, models=["solar"]).status_code == 200
    assert b.get(SESSION).json()["models"] == ["solar"]
    assert b.get(LUNA + "/chats").status_code in (401, 403)
    assert call(a, "policy", mode="domain", domains="example.org").status_code == 200
    assert call(a, "invite", email="outside@test.invalid").status_code == 200
    assert "outside@test.invalid" in m.sent
    assert call(a, "suspend", id=uid, enabled=True).status_code == 200
    assert not b.get(SESSION).json()["workspace"]


def test_attempts(browsers):
    a = browsers()
    m = enable(a)
    r = a.post(BASE + "send-code", json=dict(email=EMAIL))
    assert a.post(BASE + "send-code", json=dict(email=EMAIL)).status_code == 429
    args = dict(email=EMAIL, challenge=r.json()["challenge"])
    for i in range(5):
        wrong = "000000" if m.sent[EMAIL] != "000000" else "000001"
        assert (
            a.post(BASE + "verify-code", json=dict(args, otp=wrong)).status_code == 401
        )
    assert (
        a.post(BASE + "verify-code", json=dict(args, otp=m.sent[EMAIL])).status_code
        == 401
    )


def test_previous_browser_keeps_content_and_membership(browsers, site):
    from tests.galpi.test_teams import group
    from tests.galpi.test_account_continuity import upload, say, _thread

    _, c, _, team = group(browsers)
    uid = c.headers["X-Galpi-Workspace"]
    doc = upload(c, LUNA, "original document")
    assert c.put(
        LUNA + "/memories/new",
        json=dict(body="always use tables", scope="global", confirmed=True),
    ).is_success
    thread = _thread(c, LUNA)
    site.models[0].replies = ["fixture"]
    say(c, thread, "luna", "old chat", files=[doc])
    before = c.get(team).json()
    m = enable(c)
    assert c.get(team).status_code in (401, 403)
    args = verify(c, SECOND, m)
    assert c.post(BASE + "complete", json=args).is_success
    assert c.get(SESSION).json()["workspace"] == uid
    assert c.get(team).json() == before
    assert c.get(LUNA + "/files").json()[0]["id"] == doc
    assert c.get(LUNA + "/chats").json()[0]["id"] == thread.split("/")[-1]
    assert c.get(LUNA + "/memories").json()[0]["body"] == "always use tables"
    import pytest

    a = c.web.accounts
    with pytest.raises(ValueError, match="email_login_configuration_required"):
        type(a)(a.db, a.archive, a.models)


def test_devices_and_expiry(browsers, monkeypatch):
    import time

    a, b = browsers(), browsers()
    m = enable(a)
    start = a.post(BASE + "send-code", json=dict(email=EMAIL))
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now + 301)
    assert (
        a.post(
            BASE + "verify-code",
            json=dict(
                email=EMAIL, challenge=start.json()["challenge"], otp=m.sent[EMAIL]
            ),
        ).status_code
        == 401
    )
    for c in (a, b):
        now += 61
        args = verify(c, EMAIL, m)
        assert c.post(
            BASE + "complete", json=dict(args, name="가상", code=c.invite)
        ).is_success
        c.headers["X-Galpi-Workspace"] = c.get(SESSION).json()["workspace"]
    assert a.post(BASE + "send-code", json=dict(email=EMAIL)).status_code == 429
    items = a.post(BASE + "manage", json={"action": "devices"}).json()["devices"]
    assert len(items) == 2
    assert a.post(
        BASE + "manage",
        json={
            "action": "revoke",
            "id": next(d["id"] for d in items if not d["current"]),
        },
    ).is_success
    assert not b.get(SESSION).json()["workspace"]
    assert a.get(SESSION).json()["workspace"]


def test_gmail_adapter(tmp_path, monkeypatch):
    from unittest.mock import patch
    from galpi.account_mail import MailDelivery
    import pytest

    secret = tmp_path / "app-password"
    secret.write_text("aaaa bbbb cccc dddd")
    secret.chmod(0o644)
    monkeypatch.setenv("GALPI_ACCOUNT_DELIVERY", "gmail")
    monkeypatch.setenv("GALPI_SMTP_USER", EMAIL)
    monkeypatch.setenv("GALPI_SMTP_PASSWORD_FILE", str(secret))
    with pytest.raises(ValueError):
        MailDelivery.configured()
    secret.chmod(0o600)
    with patch("galpi.account_mail.smtplib.SMTP_SSL") as conn:
        MailDelivery.configured().notify(SECOND, "010203")
        assert conn.call_args.args == ("smtp.gmail.com", 465)
        client = conn.return_value.__enter__.return_value
        client.login.assert_called_once_with(EMAIL, "aaaabbbbccccdddd")
        msg = client.send_message.call_args.args[0]
        assert msg["To"] == SECOND and "010203" in msg.get_content()


def test_registration_modes_and_delivery_failure(browsers, monkeypatch):
    a, b = browsers(), browsers()
    m = enable(a)
    args = verify(a, EMAIL, m)
    assert a.post(
        BASE + "complete", json=dict(args, name="관리자", code=a.invite)
    ).is_success
    uid = a.get(SESSION).json()["workspace"]
    a.headers["X-Galpi-Workspace"] = uid
    monkeypatch.setenv("GALPI_OPS_ADMINS", uid)

    def policy(mode):
        assert a.post(
            BASE + "manage",
            json=dict(action="policy", mode=mode, domains="example.org"),
        ).is_success

    policy("invite")
    b.web.ops.enabled = True
    assert b.post(BASE + "send-code", json=dict(email=SECOND)).is_success
    assert SECOND not in m.sent
    assert b.web.ops.q.queue[-1][2] == "auth.send-code.blocked"
    other = "invite@sample.invalid"
    assert a.post(BASE + "manage", json=dict(action="invite", email=other)).is_success
    assert b.post(
        BASE + "complete", json=dict(verify(b, other, m), name="초대")
    ).is_success
    policy("domain")
    assert b.post(BASE + "send-code", json=dict(email="deny@sample.invalid")).is_success
    assert "deny@sample.invalid" not in m.sent
    permitted = "member@example.org"
    assert b.post(
        BASE + "complete", json=dict(verify(b, permitted, m), name="소속")
    ).is_success
    policy("open")
    with monkeypatch.context() as scoped:

        def fail(*args):
            raise OSError("mail service diagnostic")

        scoped.setattr(m, "notify", fail)
        r = b.post(BASE + "send-code", json=dict(email="fresh@sample.invalid"))
        assert r.status_code == 503 and "diagnostic" not in r.text
        assert b.web.ops.q.queue[-1][2] == "auth.send-code.delivery"
    assert b.post(
        BASE + "complete", json=dict(verify(b, "fresh@sample.invalid", m), name="신규")
    ).is_success


def test_only_one_browser_can_use_challenge(browsers):
    from concurrent.futures import ThreadPoolExecutor

    a, b = browsers(), browsers()
    m = enable(a)
    challenge = a.post(BASE + "send-code", json=dict(email=EMAIL)).json()["challenge"]

    def submit(c):
        return c.post(
            BASE + "verify-code",
            json=dict(email=EMAIL, challenge=challenge, otp=m.sent[EMAIL]),
        )

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(submit, (a, b)))
    assert sorted(r.status_code for r in results) == [200, 401]
    ticket = next(r.json()["challenge"] for r in results if r.is_success)

    def finish(c):
        return c.post(
            BASE + "complete",
            json=dict(email=EMAIL, challenge=ticket, name="시험", code=a.invite),
        )

    with ThreadPoolExecutor(2) as pool:
        assert sorted(r.status_code for r in pool.map(finish, (a, b))) == [200, 401]


def test_trial_login(browsers, monkeypatch):
    import time
    emails = ["galpi-qa-" + str(i)*14 + "@example.org" for i in (1, 2)]
    members = [browsers(), browsers()]
    passwords = [register(c, e) for c, e in zip(members, emails)]
    mail = enable(members[0])
    client = browsers()
    def login(i):
        return client.post(BASE+"login", json={"email":emails[i],"password":passwords[i]})
    assert login(0).status_code == 403
    monkeypatch.setenv("GALPI_TRIAL_EMAILS", ",".join(emails))
    monkeypatch.setenv("GALPI_TRIAL_UNTIL", str(int(time.time())+3600))
    for i, email in enumerate(emails):
        assert client.post(BASE+"send-code",json={"email":email}).json()["step"]=="trial"
        assert client.post(BASE+"login",json={"email":email,"password":passwords[1-i]}).status_code==401
        assert login(i).status_code==200
        session=client.get(SESSION).json()
        assert session["workspace"]==members[i].headers["X-Galpi-Workspace"]
        assert not session["verified"]
        # A valid trial session is still ineligible for verified device management.
        for action in ("devices", "revoke"):
            response = client.post(
                BASE+"manage", json={"action":action,"id":"others"},
                headers={"X-Galpi-Workspace":session["workspace"]},
            )
            assert response.status_code==403
        assert client.get(SESSION).json()["workspace"]==session["workspace"]
    assert not mail.sent
    monkeypatch.setenv("GALPI_OPS_ADMINS",members[0].headers["X-Galpi-Workspace"])
    assert login(0).status_code==401
    assert client.post(BASE+"login",json={"email":EMAIL,"password":passwords[0]}).status_code==403
    monkeypatch.setenv("GALPI_TRIAL_UNTIL","1000000000")
    assert login(1).status_code==403


def test_fixed_trial_week(browsers, monkeypatch):
    import time
    from galpi.email_login import trial_remaining

    email = "galpi-qa-" + "a" * 14 + "@example.org"
    member = browsers()
    password = register(member, email)
    mail = enable(member)
    client = browsers()
    start = int(time.time())
    end = start + 7 * 86400
    now = start
    monkeypatch.setattr(time, "time", lambda: now)
    monkeypatch.setenv("GALPI_TRIAL_EMAILS", email)
    monkeypatch.setenv("GALPI_TRIAL_UNTIL", str(end))
    monkeypatch.delenv("GALPI_TRIAL_FROM", raising=False)
    assert not trial_remaining(email)
    for value in ("", "invalid", str(start + 1), str(start - 1)):
        monkeypatch.setenv("GALPI_TRIAL_FROM", value)
        assert not trial_remaining(email)
    monkeypatch.setenv("GALPI_TRIAL_FROM", str(start))
    assert trial_remaining(email) == 7 * 86400
    assert not trial_remaining(EMAIL)
    now = end - 60
    data = dict(email=email, password=password)
    login = client.post(BASE + "login", json=data)
    assert login.status_code == 200
    assert "max-age=60" in login.headers["set-cookie"].lower()
    assert client.get(SESSION).json()["workspace"] == member.headers["X-Galpi-Workspace"]
    now = end
    assert not trial_remaining(email)
    assert not client.get(SESSION).json().get("workspace")
    assert client.post(BASE + "login", json=data).status_code == 403
    assert not mail.sent


def test_issued_password_requires_proof_and_preserves_workspace(browsers):
    from galpi import web_access
    a, b = browsers(), browsers()
    mail = enable(a)
    args = dict(verify(a, EMAIL, mail), name="시험", code=a.invite, issuePassword=True)
    first = a.post(BASE+"complete", json=args)
    assert first.status_code == 200 and "no-store" in first.headers["cache-control"]
    password = first.json()["password"]
    assert len(password) == 23
    uid = a.get(SESSION).json()["workspace"]
    assert a.post(BASE+"complete", json=args).status_code == 401
    login = dict(email=EMAIL, password=password, method="password", remember=True)
    assert b.post(BASE+"login", json=dict(login, password="incorrect")).status_code == 401
    mail.sent.clear()
    result = b.post(BASE+"login", json=login)
    assert result.json() == {"ok": True} and not mail.sent
    assert "max-age=7776000" in result.headers["set-cookie"].lower()
    assert b.get(SESSION).json()["workspace"] == uid
    with a.web.db() as db:
        assert password not in db.execute("SELECT verifier FROM galpi_accounts WHERE email=?", (EMAIL,)).fetchone()[0]
        db.execute("DELETE FROM settings WHERE name=?", (web_access.key("email-otp", EMAIL),))
    ticket = verify(a, EMAIL, mail)
    assert a.post(BASE+"complete", json=ticket).json() == {"ok": True}
    assert b.post(BASE+"login", json=login).is_success
    with a.web.db() as db:
        db.execute("DELETE FROM settings WHERE name=?", (web_access.key("email-otp", EMAIL),))
    renewed = a.post(BASE+"complete", json=dict(verify(a, EMAIL, mail), issuePassword=True))
    assert renewed.is_success and renewed.json()["password"] != password
    assert not b.get(SESSION).json()["workspace"]
    assert b.post(BASE+"login", json=login).status_code == 401
    login["password"] = renewed.json()["password"]
    assert b.post(BASE+"login", json=login).is_success
    assert b.get(SESSION).json()["workspace"] == uid
    with a.web.db() as db:
        db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", ("work.suspended."+uid, "1"))
    assert b.post(BASE+"login", json=login).status_code == 401


def test_local_id_cannot_bypass_email_verification(browsers):
    old = browsers()
    password = register(old, "local_123")
    mail = enable(old)
    fresh = browsers()
    assert fresh.post(BASE+"register", json=dict(email="local_123",name="가상",code=fresh.invite)).status_code == 403
    assert fresh.post(BASE+"send-code", json=dict(email="local_123")).status_code == 400
    assert fresh.post(BASE+"login", json=dict(email="local_123",password=password)).status_code >= 400
    assert not fresh.get(SESSION).json()["workspace"]
    assert not mail.sent


def test_previous_screen_password_after_verified_transition(browsers, monkeypatch):
    member = browsers()
    password = register(member)
    uid = member.headers["X-Galpi-Workspace"]
    mail = enable(member)
    monkeypatch.setenv("GALPI_OPS_ADMINS", uid)
    fresh = browsers()
    login = dict(email=EMAIL, method="password", password=password)
    assert fresh.post(BASE+"login", json=login).status_code == 401
    args = verify(fresh, EMAIL, mail)
    assert fresh.post(BASE+"complete", json=dict(args, password=password)).is_success
    mail.sent.clear()
    other = browsers()
    assert other.post(BASE+"login", json=dict(login, password="wrong")).status_code == 401
    assert other.post(BASE+"login", json=login).is_success
    state = other.get(SESSION).json()
    assert state["workspace"] == uid and state["manageAccounts"] and not mail.sent
    with member.web.db() as db:
        from galpi.email_login import write
        write(db, "work.password-enabled." + uid, "0")
    assert browsers().post(BASE+"login", json=login).status_code == 401


def test_local_signup_on_mixed_site(browsers):
    a, b = browsers(), browsers()
    mail = enable(a)
    account = dict(method="id", email="Local_123")
    form = dict(account, code=a.invite, name="시험")
    assert a.post(BASE+"register", json=dict(form,email=EMAIL)).status_code == 400
    assert a.post(BASE+"register", json=dict(form,code="")).status_code == 400
    r = a.post(BASE+"register", json=form)
    assert r.status_code == 201 and "no-store" in r.headers["cache-control"]
    login = dict(email="local_123", password=r.json()["password"], method="password")
    state = a.get(SESSION).json()
    uid = state["workspace"]
    assert uid and state["localId"] and not state["verified"] and not state["manageAccounts"]
    assert b.post(BASE+"login", json=login).is_success
    assert b.get(SESSION).json()["workspace"] == uid
    assert b.post(BASE+"register", json=dict(form,email="local_123")).status_code == 409
    assert b.post(BASE+"recovery-code", json=dict(account,workspace=uid)).status_code == 403
    recovery = a.post(BASE+"recovery-code", json=dict(account,workspace=uid)).json()["recovery"]
    reset = b.post(BASE+"recover", json=dict(account,recovery=recovery))
    assert reset.is_success and not a.get(SESSION).json()["workspace"]
    assert a.post(BASE+"login", json=login).status_code == 401
    assert a.post(BASE+"login", json=dict(login,password=reset.json()["password"])).is_success
    enable(a)
    assert a.get(SESSION).json()["workspace"] == uid and not mail.sent


def test_local_signup_honors_policy(browsers):
    from galpi.email_login import write
    a = browsers()
    enable(a)
    for mode in ("invite","domain","open"):
        with a.web.db() as db:
            write(db,"work.enrollment",'{"mode":"'+mode+'","domains":[]}')
        r = a.post(BASE+"register", json=dict(method="id",email="local",name="시험"))
        assert r.status_code == (201 if mode == "open" else 403)


def test_managed_enrollment_codes(browsers, monkeypatch):
    admin, local, mail, other = (browsers() for _ in range(4))
    outbox = enable(admin)
    args = verify(admin, EMAIL, outbox)
    assert admin.post(BASE+"complete", json=dict(args, name="관리", code=admin.invite)).is_success
    uid = admin.get(SESSION).json()["workspace"]
    admin.headers["X-Galpi-Workspace"] = uid
    monkeypatch.setenv("GALPI_OPS_ADMINS", uid)

    def manage(action, **fields):
        return admin.post(BASE+"manage", json=dict(action=action, **fields))

    assert manage("issue-code", days=0, uses=5).status_code == 400
    code = manage("issue-code", days=1, uses=2).json()["issued"]
    form = dict(method="id", email="local_test", name="가상", code=code)
    assert local.post(BASE+"register", json=form).status_code == 201
    info = manage("members")
    assert code not in info.text and info.json()["codes"][0]["remaining"] == 1
    proof = verify(mail, SECOND, outbox)
    assert mail.post(BASE+"complete", json=dict(proof, name="가상", code=code)).is_success
    assert other.post(BASE+"register", json=dict(form,email="third_test")).status_code == 403
    revoked = manage("issue-code", days=1, uses=1).json()["issued"]
    ident = manage("members").json()["codes"][0]["id"]
    assert manage("discard-code", id=ident).is_success
    assert other.post(BASE+"register", json=dict(form,email="third_test",code=revoked)).status_code == 403


def test_ordinary_password_and_email_sessions_expire_at_next_one_kst(browsers, monkeypatch):
    import time
    from datetime import datetime, timedelta, timezone

    korea = timezone(timedelta(hours=9))
    today = datetime.now(korea) + timedelta(days=1)
    clock = int(today.replace(hour=0, minute=30, second=0, microsecond=0).timestamp())
    cutoff = clock + 24 * 3600 + 1800
    a, b = browsers(), browsers()
    mail = enable(a)
    monkeypatch.setattr(time, "time", lambda: clock)
    args = dict(verify(a, EMAIL, mail), name="시험", code=a.invite, issuePassword=True)
    email = a.post(BASE+"complete", json=args)
    assert "max-age=88200" in email.headers["set-cookie"].lower()
    clock = cutoff - 3601
    password = b.post(BASE+"login", json=dict(email=EMAIL, password=email.json()["password"], method="password"))
    assert "max-age=3601;" in password.headers["set-cookie"].lower()
    clock = cutoff - 1
    for client in (a,b):
        assert client.get(SESSION).json()["workspace"]
    clock = cutoff
    for client in (a,b):
        assert not client.get(SESSION).json()["workspace"]
