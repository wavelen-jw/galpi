"""Offline regressions for malformed input at integration boundaries."""
import asyncio
import tarfile

import httpx
import pytest

from galpi.backend import mcp
from galpi.backend.extraction import _number
from scripts.stage_onedit import member_bytes


@pytest.mark.parametrize("reply", [None, [], {"id": 1, "result": {"protocolVersion": 123}}])
def test_invalid_mcp_handshake_closes_session(reply):
    methods = []

    def handle(request):
        methods.append(request.method)
        if request.method == "DELETE":
            assert request.headers["Mcp-Session-Id"] == "fixture"
            return httpx.Response(204)
        return httpx.Response(200, json=reply, headers={"Mcp-Session-Id": "fixture"},
                              content=b"null" if reply is None else None)

    with pytest.raises(ValueError, match="mcp_remote_error"):
        asyncio.run(mcp.docs("fixture", httpx.MockTransport(handle)))
    assert methods == ["POST", "DELETE"]


def test_release_directory_is_not_an_asset(tmp_path):
    item = tarfile.TarInfo("directory")
    item.type = tarfile.DIRTYPE
    with tarfile.open(tmp_path / "archive.tar", "w") as archive:
        archive.addfile(item)
    with tarfile.open(tmp_path / "archive.tar") as archive:
        with pytest.raises(ValueError, match="missing release file"):
            member_bytes(archive, archive.getmembers()[0])


def test_section_number_requires_numeric_suffix():
    assert _number("Contents/section13.xml") == 13
    with pytest.raises(ValueError, match="invalid_section_path"):
        _number("Contents/section.xml")


@pytest.mark.parametrize("payload", [[], None, {"sessionId": "expired"}])
def test_editor_rejects_missing_or_invalid_session(payload, tmp_path):
    from types import SimpleNamespace
    from galpi.backend.store import Store
    from galpi.onedit.policy import Policy

    policy = Policy(SimpleNamespace(assets=lambda: (None, None)), Store(tmp_path))
    assert policy.authorize(payload, "fixture") is False


def test_partial_embedding_batch_is_not_silently_truncated(monkeypatch):
    import numpy as np
    from galpi.backend import materials

    vector = np.zeros(2)
    batches = iter([[vector, vector], [vector]])
    monkeypatch.setattr(materials, "embed", lambda texts, role: next(batches))
    with pytest.raises(ValueError, match="shorter"):
        materials.document_vectors("fixture", ["first", "second"])


def test_bandit_gate_detects_changes_and_scan_errors(tmp_path):
    from scripts.bandit_check import findings

    source = tmp_path / "sample.py"
    source.write_text("value = 1\n")
    issue = dict(issue_severity="MEDIUM", filename=str(source), test_id="example", line_range=[1])
    report = dict(metrics={"_totals": {"loc": 1}}, results=[issue], errors=[])
    baseline = findings(report)
    source.write_text("value = 2\n")
    assert findings(report) - baseline
    with pytest.raises(ValueError, match="Unexpected severity"):
        findings(dict(report, results=[dict(issue, issue_severity="HIGH")]))
    with pytest.raises(ValueError, match="Incomplete"):
        findings(dict(report, errors=["scan failed"]))


@pytest.mark.parametrize("frames,reason", [
    ([("delta", "part")], "stream_interrupted"),
    ([("delta", ["text"])], "invalid_text_delta"),
    ([("response", [])], "invalid_response"),
    ([("response", {}), ("delta", "late")], "events_after_end"),
])
def test_unfinished_replacement_preserves_visible_text(frames, reason):
    from types import SimpleNamespace
    import time
    from galpi.core.engine import Run

    closed = []

    async def stream():
        try:
            for frame in frames:
                yield frame
        finally:
            closed.append(True)

    run = SimpleNamespace(answer="original", started=time.monotonic())
    with pytest.raises(RuntimeError, match=reason):
        asyncio.run(Run.consume_stream(run, stream(), True))
    assert run.answer == "original" and closed == [True]


def test_direct_upload_is_not_in_default_schema():
    from galpi.backend.request_models import DirectSend, Send
    data = dict(text="fixture", use_attached=True, model="solar")
    assert "use_attached" not in Send(**data).model_dump()
    assert DirectSend(**data).use_attached
