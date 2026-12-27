"""Compatibility hints use package bytes only. No execution, remote probing or credentials."""
from pathlib import Path
import socket

import pytest

from galpi import plugin_compat as compat


def inspect(source, **kwargs):
    return compat.inspect_files({"index.html":source.encode()}, **kwargs)


def test_cdn_css_script_imports_report_locations_and_no_sensitive_strings(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_: pytest.fail("unexpected DNS"))
    source = """<!DOCTYPE html>
<script src="https://operator:unpublished@cdn.invalid/hidden/lib.min.js?token=credential"></script>
<link rel="stylesheet" href="//cdn.invalid/theme.css?q=unpublished">
<style>@import url("https://cdn.invalid/theme.css");</style>
<script type="module">
import {x} from 'some-library';
import('https://cdn.invalid/secret.js');
localStorage.setItem('key','unpublished');
window.sessionStorage.getItem('another');
fetch('https://service.invalid/api?signature=unpublished');
</script>
<input type=password value="unpublished">"""
    rows = inspect(source)
    assert [(r["code"],r["line"]) for r in rows] == [
        ("external",2), ("external",3), ("module",6), ("external",7),
        ("storage",8), ("network",10), ("private",12)]
    assert all(row.keys()=={"code","line","file","reason","fix"} and row["file"]=="index.html"
               and row["reason"] and row["fix"] for row in rows)
    assert "lib.min.js" in rows[0]["reason"] and "some-library" in rows[2]["reason"]
    for sensitive in ("operator","unpublished","invalid","hidden","secret.js","token","credential","signature","?"):
        assert sensitive not in str(rows)


def test_real_relative_and_root_paths_comments_and_ordinary_links_need_no_workaround():
    files = {
        "index.html":b"""<a href="https://outside.invalid/">docs</a>
        <!-- <script src="https://outside.invalid/plain.js"></script> -->
        <script src="/js/app.mjs?v=1"></script><link rel="stylesheet" href="css/theme.css">
        <input type=password value=""><img src="data:image/svg+xml,..."><img src="blob:anything">
        <script>/* new Worker('ignore.js') */ const explanation = "localStorage";</script>""",
        "css/theme.css":b"""/* @import "https://cdn.invalid/skip.css" */ @import "common.css";
          body{background:url('../images/a%20b.png#x')}""",
        "css/common.css":b"body{}",
        "images/a b.png":b"not scanned",
        "js/app.mjs":b"""// import "some-library"
          import './lib.js'; fetch('/settings.json'); new URL('../images/a%20b.png', import.meta.url);""",
        "settings.json":b'{"note":"import outside or read localStorage"}',
        "js/lib.js":b"export const answer=1",
    }
    assert compat.inspect_files(files) == []
    del files["images/a b.png"]
    del files["js/lib.js"]
    rows = compat.inspect_files(files)
    assert {(r["file"],r["line"],r["code"]) for r in rows} == {
        ("css/theme.css",2,"missing"), ("js/app.mjs",2,"missing")}
    assert any("lib.js" in row["reason"] for row in rows)


def test_rebased_service_can_use_approved_requests_but_requires_bundled_assets():
    files = {
        "index.html":b'<script src="./assets/app.js"></script>',
        "assets/app.js":b"""fetch('/api/me?q=hidden');
          fetch("https://intranet.invalid/api/me?q=hidden");
          const xhr = new XMLHttpRequest();
          import "./missing.js";
          import "https://outside.invalid/dependency.mjs";"""
    }
    remote = compat.inspect_files(files, remote=True)
    assert [r["code"] for r in remote] == ["missing","external"]
    assert all("관리자" in r["fix"] for r in remote)
    local = compat.inspect_files(files)
    assert [r["code"] for r in local] == ["network","missing","external"]
    assert "hidden" not in str(local) and "outside" not in str(local)


@pytest.mark.parametrize("markup", [
    '<form action="/save"><button>저장</button></form>',
    '<form onsubmit="return submitWork()"></form>',
    '<script>form.onsubmit = submitWork;</script>',
    '''<script>form.addEventListener("submit", submitWork);</script>''',
])
def test_form_submission_requires_an_explicit_click_handler(markup):
    finding, = inspect(markup)
    assert finding["code"] == "form" and 'type="button"' in finding["fix"] and "click" in finding["fix"]
    assert inspect('<form><button type="button">확인</button></form>') == []


def test_other_unsupported_features_and_deduplication():
    rows = inspect("""<iframe src="nested.html"></iframe>
        <script>new Worker('./worker.js'); new SharedWorker('other.js');
        navigator.sendBeacon('/api'); new WebSocket('wss://example.invalid');
        console.log(document.cookie); indexedDB.open('cache');</script>""")
    assert [r["code"] for r in rows] == ["frame","worker","network","storage"]


def test_bounded_scan_limits_source_references_and_warnings(monkeypatch):
    assert len(inspect("".join(f'<img src="missing-{i}.jpg">' for i in range(60)))) == 12
    monkeypatch.setattr(compat,"_MAX_TOKENS",100)
    assert [r["code"] for r in inspect("<img>"*101)] == ["partial"]
    monkeypatch.setattr(compat,"_MAX_BYTES",128)
    assert [r["code"] for r in inspect("<!--"+" "*200+"--><script>localStorage</script>")] == ["partial"]


def test_shipped_handoff_does_not_trigger_warnings():
    page = Path(__file__).resolve().parents[2] / "docs/examples/handoff.html"
    assert compat.inspect_files({"index.html":page.read_bytes()}) == []
