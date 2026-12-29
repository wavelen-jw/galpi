"""Shared document grants and immutable collection forms through the member API."""

from pathlib import Path

from galpi.backend.store import digest
from tests.galpi.test_accounts import LUNA, SECOND, register
from tests.galpi.test_collection import FORM, JOBS, browsers, invitation, manager, site, start
from tests.galpi.test_teams import API, OTHER


def test_target_viewer_and_guest_link_are_independent(manager, browsers):
    viewer, guest = browsers(), browsers()
    register(viewer, SECOND)
    job = start(manager, names=["동부", "서부"]).json()
    first, second = job["targets"]
    path = JOBS + "/" + job["id"]
    team = API + "/" + first["team"]
    doc = team + "/docs/" + first["doc"]
    head = manager.get(team).json()["docs"][0]["head"]
    sibling = manager.get(API + "/" + second["team"]).json()["docs"][0]["head"]
    download = doc + "/" + head + "/download"
    assert head != sibling
    assert [item["id"] for item in manager.get(OTHER + "/collections").json()] == [job["id"]]
    assert manager.post(team + "/members", json=dict(email=SECOND, role="view")).is_success
    grant = team + "/members/" + viewer.get(OTHER).json()[0]["grantId"]
    assert viewer.get(download).status_code == 404
    assert viewer.put(grant, json={"action": "accept"}).is_success
    assert viewer.get(download).content == FORM
    assert viewer.get(doc + "/" + sibling + "/download").status_code == 404
    assert "collectionInfo" not in viewer.get(team).json()
    assert viewer.get(path).status_code == 404
    assert viewer.post(JOBS + "/roster", data={"source": head}).status_code == 404
    assert viewer.delete(doc + "/guest-link").status_code == 403

    # Withdrawing this institution's invitation leaves its member and the other link intact.
    assert manager.delete(doc + "/guest-link").is_success
    assert guest.post("/work/guest", json=invitation(first)).status_code == 410
    assert guest.post("/work/guest", json=invitation(second)).json()["collection"]
    assert viewer.get(download).content == FORM
    assert manager.put(grant, json={"action": "remove"}).is_success
    assert viewer.get(download).status_code == 404
    assert manager.get(download).content == FORM
    assert manager.get(path).json()["applied"] == 0


def test_changed_original_blocks_download_roster_and_template_reuse(manager, monkeypatch):
    source = manager.post(LUNA + "/files", content=FORM, headers={"x-filename": "form.hwpx"}).json()["id"]
    job = start(manager, names=["동부"], source=source).json()
    target = job["targets"][0]
    team = API + "/" + target["team"]
    head = manager.get(team).json()["docs"][0]["head"]
    download = team + "/docs/" + target["doc"] + "/" + head + "/download"
    roster = JOBS + "/roster"
    reuse = dict(previous=job["id"], title="다음 조사", deadline=job["deadline"],
                 names='["서부"]', requestId="repeat")
    # Simulate a same-length read error without modifying even the synthetic original.
    read = Path.read_bytes
    key = digest(FORM)

    def changed(path):
        data = read(path)
        return data[:-1] + bytes([data[-1] ^ 1]) if path.name == key else data

    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_bytes", changed)
        for response in (
            manager.get(download),
            manager.post(roster, data={"source": source}),
            start(manager, key="new", names=["서부"], source=source),
            manager.post(JOBS, data=reuse),
        ):
            assert response.status_code == 409 and response.json()["detail"] == "team_changed"
    assert manager.get(download).content == FORM
    assert manager.post(roster, data={"source": source}).is_success
    assert [item["id"] for item in manager.get(JOBS).json()] == [job["id"]]
    assert manager.post(JOBS, data=reuse).json()["id"] != job["id"]
