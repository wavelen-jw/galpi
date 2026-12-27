"""Trial setup security checks with synthetic values, no external requests."""

import getpass
import hashlib
import json
import os
from pathlib import Path
import secrets
import stat
import warnings

import pytest

from galpi import works_auth
from scripts import galpi_works_setup as setup


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.delenv(setup.ENV, raising=False)
    monkeypatch.setenv(setup.ENV, "")
    return tmp_path / "private"


def register(root, monkeypatch):
    values = [secrets.token_urlsafe(32) for _ in range(2)]
    replies = iter(values)
    monkeypatch.setattr(setup, "hidden", lambda label: next(replies))
    setup.configure(root, setup.HOST)
    return values


def test_setup_and_rotation_do_not_print_or_replace_key(root, monkeypatch, capsys):
    first = register(root, monkeypatch)
    path = root / setup.FILE
    installed = works_auth.settings(setup.HOST)
    assert path == Path(os.environ[setup.ENV])
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(root.stat().st_mode) == 0o700
    assert installed.client_id == first[0] and installed.client_secret == first[1]
    assert installed.redirect_uri == "https://galpi.localhost:18443/work/collections/works/callback"
    state = json.loads(path.read_text())
    state["environment"] = "other-test"
    state["mail_url"] = "https://mail.example.org/v1.0/users/me/mail"
    path.write_text(json.dumps(state))
    second = register(root, monkeypatch)
    current = works_auth.settings(setup.HOST)
    assert current.client_id == second[0] and current.client_secret == second[1]
    assert installed.key == current.key
    assert current.mail_url == state["mail_url"] and current.environment == "other-test"
    assert setup.main(["status", "--directory", str(root)]) == 0
    captured = capsys.readouterr()
    activate = (root / "activate.sh").read_text()
    assert activate.startswith("export GALPI_COLLECTION_WORKS_FILE=")
    assert all(x not in captured.out + captured.err + activate for x in [*first, *second, installed.key])
    assert json.loads(captured.out)["실계정 연결"] == "미확인"


def test_check_application_without_changing_or_printing_config(root, monkeypatch, capsys):
    app, secret = register(root, monkeypatch)
    other = secrets.token_urlsafe(32)
    path = root / setup.FILE
    original = path.read_bytes()
    for value, expected in ((other, 2), (app, 0)):
        monkeypatch.setattr(setup, "hidden", lambda label, value=value: value)
        assert setup.main(["match", "--directory", str(root)]) == expected
        output = capsys.readouterr()
        assert all(v not in output.out + output.err for v in (app, secret, other))
        assert path.read_bytes() == original


@pytest.mark.parametrize("problem", ["wrong_origin", "truncated", "permissive", "link", "checkout"])
def test_unsafe_or_broken_configuration_refused_before_prompt(root, problem, monkeypatch):
    register(root, monkeypatch)
    dest = root / setup.FILE
    if problem == "wrong_origin":
        state = json.loads(dest.read_text())
        state["redirect_uri"] = "https://other.example.org" + works_auth.CALLBACK
        dest.write_text(json.dumps(state))
    elif problem == "truncated":
        dest.write_text('{"missing":')
    elif problem == "permissive":
        dest.chmod(0o644)
    elif problem == "link":
        moved = dest.rename(root / "target.json")
        dest.symlink_to(moved)
    elif problem == "checkout":
        (root.parent / ".git").mkdir()
        (root.parent / ".git/HEAD").touch()
    monkeypatch.setattr(setup, "hidden", lambda label: pytest.fail("must fail before prompting"))
    before = dest.read_bytes()
    with pytest.raises((works_auth.Interrupted, ValueError)):
        setup.configure(root, setup.HOST)
    assert dest.read_bytes() == before


def test_prompt_refuses_echo_fallback(monkeypatch, tmp_path):
    import builtins

    terminal = tmp_path / "test"
    actual_open = builtins.open
    monkeypatch.setattr(setup, "open", lambda *args, **kwargs: actual_open(terminal, "w"), raising=False)

    def warn(label, stream):
        warnings.warn("fallback", getpass.GetPassWarning)
        pytest.fail("credentials must not be read")

    monkeypatch.setattr(getpass, "getpass", warn)
    with pytest.raises(getpass.GetPassWarning):
        setup.hidden("synthetic")


def test_status_never_echoes_invalid_input(root, monkeypatch, capsys):
    register(root, monkeypatch)
    secret = secrets.token_urlsafe(32)
    (root / setup.FILE).write_text(secret)
    assert setup.main(["status", "--directory", str(root)]) == 1
    captured = capsys.readouterr()
    assert secret not in captured.err + captured.out


def test_trial_pin_is_last_field_on_its_own_line():
    from scripts.galpi_works_trial import startup_message

    pin = "a" * 43 + "="
    text = startup_message(pin, "test-invite")
    for eol in ("\n", "\r\n"):
        lines = text.replace("\n", eol).split(eol)
        assert lines == [
            f"갈피 시험용 웹 {setup.HOST}",
            f"인증서 공개키 핀 {pin}",
            "이번 실행의 갈피 가입 코드 test-invite",
        ]
        assert lines[1].rsplit(" ", 1)[-1] == pin


def test_trial_accepts_only_the_server_paired_with_the_built_editor(tmp_path, monkeypatch):
    from galpi.team_panel import KITS
    from scripts.galpi_works_trial import verified_version
    from scripts.stage_onedit import DEV_LINKS

    for (app, _), (manifest, _, version) in KITS.items():
        assert version in DEV_LINKS
        payload = version.encode()
        monkeypatch.setitem(DEV_LINKS, version, hashlib.sha256(payload).hexdigest())
        (tmp_path / "onedit.json").write_text(json.dumps({"version": version}))
        (tmp_path / "onedit-live.app").write_text(app)
        (tmp_path / "onedit-live.sha256").write_text(manifest)
        assert verified_version(tmp_path, payload) == version
        with pytest.raises(ValueError):
            verified_version(tmp_path, b"other archive")
        for name, value in (("onedit-live.app", app), ("onedit-live.sha256", manifest)):
            (tmp_path / name).write_text("other")
            with pytest.raises(ValueError):
                verified_version(tmp_path, payload)
            (tmp_path / name).write_text(value)
