"""One-page verification of native Onedit output, using synthetic manuscripts only."""

from io import BytesIO
import os
from pathlib import Path
import shutil
from types import SimpleNamespace
import time
from zipfile import ZipFile

import pytest

from galpi.backend.extraction import _xml
from galpi.onedit import collection_report as engine
from galpi.onedit.assets import Config


def test_unmeasured_or_changed_layout_is_not_a_verified_page():
    layout = dict(
        pageCount=1,
        overflow=False,
        pageFit=dict(status="unchanged", resultPages=1),
        blockLines=[{"index": 0}],
    )
    assert not engine._problem(layout, 1)
    assert engine._problem(layout, 2) == "layout"
    assert engine._problem(dict(layout, overflow=None), 1) == "layout"
    assert engine._problem(dict(layout, pageFit={}), 1) == "layout"
    assert engine._problem(dict(layout, pageFit={"status": "unstable"}), 1) == "integrity"
    assert engine._problem(dict(layout, pageCount=2), 1) == "overflow"
    assert engine._problem(dict(layout, overflow=True), 1) == "overflow"


def test_scratch_permission_cannot_open_edit_or_replace_another_document(monkeypatch):
    monkeypatch.setattr(engine, "_sdk", lambda _: {})
    local = engine._Scratch(
        SimpleNamespace(config=Config("https://test.invalid", "https://editor.invalid"), assets={})
    )
    args = dict(origin=local.host, protocol="onedit-host", **local.credentials)
    assert local.allowed(dict(args, method="connect"))
    assert not local.allowed(dict(args, method="openDocument"))
    assert not local.allowed(dict(args, method="applyProposal"))
    assert not local.allowed(dict(args, method="connect", permissions=["read", "edit"]))
    assert not local.allowed(dict(args, method="prepareDocument", sessionId="other"))
    approval = dict(expiresAt=time.time() * 1000 + 60000)
    local.commit = dict(operationId="one", approval=approval)
    local.destination = dict(documentId="scratch")
    commit = dict(
        args,
        method="commitPreparedDocument",
        approval=approval,
        destination=local.destination,
        operation={"id": "one"},
    )
    assert local.allowed(commit)
    assert not local.allowed(dict(commit, destination={"documentId": "other"}))
    assert not local.allowed(dict(commit, operation={"id": "two"}))
    assert not local.allowed(dict(commit, approval={}))


def test_different_release_keeps_existing_result_off_limits(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path("dist").mkdir()
    Path("dist/onedit.json").write_text("{}")
    with pytest.raises(ValueError, match="release"):
        engine._sdk(SimpleNamespace(release="different"))


@pytest.fixture(scope="module")
def native():
    pytest.importorskip("playwright.sync_api")
    config = Config("https://host.invalid", "https://editor.invalid")
    if not (config.kit / "releases").exists() or not Path("dist/onedit.json").is_file():
        pytest.skip("Stage Onedit and the matching Galpi web build for this offline check")
    if not (os.getenv("CHROME_BIN") or shutil.which("google-chrome") or shutil.which("chromium")):
        pytest.skip("Offline report check needs Chrome or Chromium")
    release, assets = config.assets()
    return SimpleNamespace(config=config, release=release, assets=assets)


def test_report_export_reopens_with_manuscript_and_one_page(native):
    title = "2027년 교육 **실적** 1~3 중간결과"
    literal = "자료 **원문** [제목](링크) 1~3구간"
    numbers = "47개 기관 중 30개 기관(63.8%) 제출, 가람시 교육 25명"
    draft = f"## {title}\n\n□ **제출 현황**\n\n○ {literal}\n\n○ {numbers}"
    result = engine.render(native, draft)
    assert "error" not in result and result["pages"] == 1 and result["overflow"] is False
    assert result["fit"]["status"] == "unchanged"
    with ZipFile(BytesIO(result["hwpx"])) as package:
        root = _xml(package, "Contents/section0.xml")
        text = "".join(item.text or "" for item in root.iterfind(".//{*}t"))
    assert title in text and literal in text and numbers in text


def test_onedit_uniform_fit_and_overflow_do_not_return_incomplete_bytes(native):
    def manuscript(count):
        return "## 전 기관 현황 중간결과\n\n" + "\n\n".join(
            "□ **조사 개요**\n\n○ 대상 기관의 총 교육 실적" if i < 4 else f"○ 가람시 {i}회 조사 결과"
            for i in range(count)
        )

    result = engine.render(native, manuscript(16))
    fit = result["fit"]
    assert fit["status"] == "fitted" and fit["originalPages"] == 2 and fit["resultPages"] == 1
    assert fit["originalPercent"] > fit["resultPercent"] >= fit["minPercent"]
    assert result["pages"] == 1 and result["overflow"] is False
    with ZipFile(BytesIO(result["hwpx"])) as package:
        root = _xml(package, "Contents/section0.xml")
        assert "가람시 15회 조사 결과" in "".join(item.text or "" for item in root.iterfind(".//{*}t"))
    too_long = engine.render(native, manuscript(32))
    assert too_long["error"] == "overflow" and too_long["pages"] > 1 and "hwpx" not in too_long


def test_retry_identical_offline_preview_only_on_timeout(monkeypatch):
    seen = []
    outcomes = iter([{"error": "timeout"}, {"pages": 1}, {"error": "integrity"},
                     {"error": "timeout"}, {"error": "timeout"}])

    def render(_, text):
        seen.append(text)
        return next(outcomes)

    monkeypatch.setattr(engine, "_render_once", render)
    assert engine.render(None, "원고") == {"pages": 1}
    assert engine.render(None, "불일치") == {"error": "integrity"}
    assert engine.render(None, "지연") == {"error": "timeout"}
    assert seen == ["원고", "원고", "불일치", "지연", "지연"]
