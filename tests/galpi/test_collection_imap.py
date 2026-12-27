"""Synthetic mail only, over an actual loopback IMAP/TLS session."""

from email.message import EmailMessage
from pathlib import Path

import pytest

from galpi.collection_imap import MailError, Mailbox, configured, mailbox
from scripts.galpi_test_imap import IMAPLab


USER = "synthetic-workspace"
FORM = (Path(__file__).resolve().parents[2] / "galpi/onedit/blank-1.8.0.hwpx").read_bytes()


def message(key):
    item = EmailMessage()
    item["Subject"] = "교육 실적 · " + key
    item["Message-ID"] = f"<{key}@example.org>"
    item["From"] = "가람시 <office@example.org>"
    item["To"] = "김하늘 <manager@example.org>"
    item.set_content("합성 회신 본문")
    item.add_attachment(FORM, maintype="application", subtype="hwp+zip", filename="교육 실적.hwpx")
    return item


@pytest.fixture
def lab(monkeypatch):
    monkeypatch.delenv("GALPI_COLLECTION_IMAP_FILE", raising=False)
    with IMAPLab() as server:
        server.configure(USER)
        yield server


def test_unconfigured_and_malformed_connections_are_isolated(tmp_path, monkeypatch):
    key = "GALPI_COLLECTION_IMAP_FILE"
    monkeypatch.delenv(key, raising=False)
    assert configured(USER) is None
    with pytest.raises(MailError, match="mail_unconfigured"):
        with mailbox(USER, "inbox"):
            pytest.fail("Unconfigured accounts must not connect")
    path = tmp_path / "settings.json"
    path.write_text("{}")
    monkeypatch.setenv(key, str(path))
    path.chmod(0o600)
    assert configured(USER) is None
    path.chmod(0o644)
    with pytest.raises(MailError, match="mail_configuration"):
        configured(USER)
    path.chmod(0o600)
    for body in ("{", "[]", '{"synthetic-workspace": {}}'):
        path.write_text(body)
        with pytest.raises(MailError, match="mail_configuration"):
            configured(USER)


def test_identity_excludes_secret_rotation_and_requires_same_mailbox(lab):
    identity = configured(USER)
    assert identity and configured("unrelated") is None
    lab.settings.update(password="replacement", ca="/test/new-ca.pem")
    lab.configure(USER)
    assert configured(USER) == identity
    for field, value in (("sent", "New Sent"), ("inbox", "New Inbox"), ("username", "unrelated"),
                         ("host", "localhost"), ("port", lab.port + 1)):
        previous = lab.settings[field]
        lab.settings[field] = value
        lab.configure(USER)
        assert configured(USER) != identity
        lab.settings[field] = previous
    assert not lab.commands


def test_verified_tls_and_login_failure_do_not_leak_secrets(lab, capsys, caplog):
    def unavailable():
        with pytest.raises(MailError, match="^mail_unavailable$"):
            with mailbox(USER, "inbox"):
                pytest.fail("Expected refusal")

    cert = lab.settings.pop("ca")
    lab.configure(USER)
    unavailable()
    assert not lab.commands  # Self-signed certificate rejected before LOGIN.
    lab.settings.update(ca=cert, password=lab.settings["password"] + "x")
    lab.configure(USER)
    unavailable()
    assert lab.commands == ["CAPABILITY", "LOGIN", "LOGOUT"]
    out, err = capsys.readouterr()
    assert lab.settings["password"] not in out + err + caplog.text
    lab.settings["inbox"] = "INBOX\r\nunsafe"
    lab.configure(USER)
    with pytest.raises(MailError, match="mail_configuration"):
        configured(USER)


def test_examine_header_first_then_peek_exact_hwpx(lab):
    uid = lab.append("sent", message("jan"))
    lab.append("sent", message("other"))
    with mailbox(USER, "sent") as box:
        assert box.identity == configured(USER)
        assert box.validity == str(lab.validity["sent"])
        assert box.uids() == [uid, uid + 1]
        header = box.message(uid, headers=True)
        assert isinstance(header, EmailMessage)
        assert str(header["Subject"]) == "교육 실적 · jan"
        assert header["From"].addresses[0].display_name == "가람시"
        assert not header.get_payload()
        assert not list(header.iter_attachments())
        assert lab.fetches == [("sent", uid, True)]
        full = box.message(uid)
        assert full.get_body().get_content().strip() == "합성 회신 본문"
        part, = full.iter_attachments()
        assert part.get_filename() == "교육 실적.hwpx" and part.get_payload(decode=True) == FORM
    assert lab.fetches == [("sent", uid, True), ("sent", uid, False)]
    assert lab.commands == ["CAPABILITY", "LOGIN", "EXAMINE", "UID SEARCH",
                            "UID FETCH", "UID FETCH", "LOGOUT"]


def test_incremental_uid_snapshot_restart_and_uidvalidity_reset(lab):
    with mailbox(USER, "inbox") as box:
        assert box.uids() == []
        before = box.validity
        lab.append("inbox", message("first"))
        lab.after_search("inbox", lambda: lab.append("inbox", message("late")))
        assert box.uids() == [1]
        assert box.uids(1) == [2]
        assert box.uids(2) == []  # The server returns its last UID for the reversed 3:* range.
        assert box.uids(100) == []
        assert not lab.fetches
    lab.restart()
    with mailbox(USER, "inbox") as box:
        assert box.validity == before and box.uids() == [1, 2]
        assert str(box.message(2)["Subject"]) == "교육 실적 · late"
    lab.reset("inbox")
    assert lab.append("inbox", message("new")) == 1
    with mailbox(USER, "inbox") as box:
        assert box.validity != before and box.uids() == [1]
        assert str(box.message(1)["Subject"]) == "교육 실적 · new"


@pytest.mark.parametrize("headers", [False, True])
def test_interrupted_literal_is_not_a_successful_fetch(lab, headers):
    uid = lab.append("inbox", message("partial"))
    lab.drop_next("inbox", uid, headers=headers)
    with mailbox(USER, "inbox") as box, pytest.raises(MailError):
        box.message(uid, headers=headers)
    with mailbox(USER, "inbox") as box:
        assert box.uids() == [uid]
        part, = box.message(uid).iter_attachments()
        assert part.get_payload(decode=True) == FORM
        with pytest.raises(MailError, match="mail_message"):
            box.message(uid + 1)
    lab.stop()
    with pytest.raises(MailError, match="mail_unavailable"):
        with mailbox(USER, "inbox"):
            pytest.fail("Stopped server accepted a connection")


@pytest.mark.parametrize("rows", [
    [(b"1 (UID 4 BODY[] {6}", b" UID 3"), b")"],
    [(b"1 (UID 3 BODY[] {9}", b"partial"), b")"],
    [(b"1 (UID 3 BODY[HEADER] {6}", b" UID 3"), b")"],
    [(b"1 (UID 3 BODY[] {6}", b" UID 3")],
    [(b"1 (BODY[] {6}", b" UID 3"), b")", b"1 (UID 3 FLAGS ())"],
])
def test_mismatched_or_incomplete_fetch_never_counts_as_success(rows):
    class WrongResponse:
        def uid(self, *_):
            return "OK", rows

    with pytest.raises(MailError, match="mail_message"):
        Mailbox("id", "1", WrongResponse()).message(3)
