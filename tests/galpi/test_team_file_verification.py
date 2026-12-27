from pathlib import Path
from types import SimpleNamespace
import weakref

import pytest
from fastapi import HTTPException

from galpi import team_panel, teams
from galpi.backend.store import digest
from tests.galpi.test_accounts import browsers
from tests.galpi.test_teams import panel_host
from tests.galpi.test_website import site


def test_verify_original_checks_the_whole_file_without_read_bytes(
    tmp_path, monkeypatch
):
    store = SimpleNamespace(file_dir=tmp_path)
    body = b"x" * (512 * 1024) + b"1"
    row = {"hash": digest(body)}
    path = tmp_path / row["hash"]
    path.write_bytes(body)
    assert teams.original(store, row) == body
    monkeypatch.setattr(Path, "read_bytes", lambda self: pytest.fail("whole-file read"))
    assert teams.verify_original(store, row) is None
    with path.open("r+b") as f:
        f.seek(-1, 2)
        f.write(b"2")
    with pytest.raises(HTTPException) as conflict:
        teams.verify_original(store, row)
    assert (conflict.value.status_code, conflict.value.detail) == (409, "team_changed")


def test_snapshot_releases_export_and_rechecks_saved_file(panel_host, monkeypatch):
    h = panel_host
    h.failures["header"] = ""
    generation = h.join(h.a, "save").json()["generation"]
    params = dict(action="save", base=h.item["source"], generation=generation)
    rpc, verify = h.link.rpc, team_panel.verify_original
    exports, checked = [], []

    async def track_export(state, method, **data):
        response = await rpc(state, method, **data)
        if method == "export":
            exports.append(weakref.ref(response))
        return response

    def check_file(store, row):
        assert exports[0]() is None
        checked.append(store.file_dir / row["hash"])
        verify(store, row)

    monkeypatch.setattr(h.link, "rpc", track_export)
    monkeypatch.setattr(team_panel, "verify_original", check_file)
    saved = h.a.post(h.doc + "/live", params=params).json()
    assert saved["number"] == 2
    params.update(action="end", base=saved["source"])
    checked[0].unlink()
    assert h.a.post(h.doc + "/live", params=params).status_code == 409
    assert len(exports) == 1 and checked == [checked[0], checked[0]]
    assert "finish" not in h.calls


def test_open_releases_source_request_before_waiting_for_status(
    panel_host, monkeypatch
):
    h = panel_host
    post = h.link.post
    starts = []
    checked = []

    async def tracked(path, *args, **kwargs):
        if path.endswith("/status") and starts:
            # No asynchronous GC or explicit collect is needed before status.
            assert starts[0]() is None
            checked.append(True)
        response = await post(path, *args, **kwargs)
        if path.endswith("/start"):
            assert response.request.content
            starts.append(weakref.ref(response.request))
        return response

    monkeypatch.setattr(h.link, "post", tracked)
    assert h.join(h.a, "open").is_success
    assert len(starts) == 1 and checked
