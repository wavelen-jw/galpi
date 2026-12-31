import io

from openpyxl import load_workbook
from galpi.form_batch import split, workbook
from tests.galpi.test_collection import manager, start, JOBS, invitation
from tests.galpi.test_form_intake import base, guest, sample, send
from tests.galpi.test_teams import browsers, site


def test_split_preserves_order_and_respects_both_budgets():
    rows = [{"source": str(i)} for i in range(301)]
    parts = split(rows, [(1, 2)]*301, 1000)
    assert list(map(len, parts)) == [100, 100, 100, 1]
    assert sum(parts, []) == [r["source"] for r in rows]
    assert split(rows[:4], [(1, 2), (3, 1), (1, 1), (1, 3)], 3, 3) == [["0"], ["1"], ["2"], ["3"]]


def test_export_user_names_as_literal_cells():
    target = dict(name="=1+1", status="waiting", applied=None, history=[])
    sheet = load_workbook(io.BytesIO(workbook({"targets":[target]}))).active
    assert sheet["B2"].data_type == "s" and sheet["B2"].value == "=1+1"


def test_manager_recheck_and_export_after_replacement(manager, browsers):
    job = start(manager, names=["가상시", "서울"]).json()
    path = base + job["id"]
    client = browsers()
    assert manager.post(path+"/replace", headers={"X-Edition":"1"}, content=sample).status_code == 200
    auth = invitation(job["targets"][0])
    current = client.post(guest+"receive", json=auth).json()
    assert send(client, dict(auth, version=current["version"])).status_code == 200
    version = manager.get(JOBS+"/"+job["id"]).json()["targets"][0]["history"][0]
    ids = [version["source"]]
    query = dict(sources=ids, kind="hwpx")
    for op in ("/recheck", "/partition"):
        assert client.post(path+op, json=query).status_code == 401
        assert manager.post(path+op, json=dict(query, sources=["bad"])).status_code == 409
    assert manager.post(path+"/partition", json=query).json() == [ids]
    assert manager.post(path+"/recheck", json=query).json() == {ids[0]:version["issues"]}
    assert client.get(path+"/status/download").status_code == 401
    file = manager.get(path+"/status/download")
    assert file.status_code == 200
    sheet = load_workbook(io.BytesIO(file.content)).active
    assert (sheet["B2"].value, sheet["D2"].value, sheet["C3"].value) == ("가상시", 1, "미제출")


def test_more_than_eight_references_require_current_applied_versions(manager, browsers):
    job = start(manager, names=[f"지역{i}" for i in range(9)]).json()
    url = base + job["id"]
    client = browsers()
    assert manager.post(url + "/replace", headers={"X-Edition": "1"}, content=sample).is_success

    def submit(target):
        auth = invitation(target)
        current = client.post(guest + "receive", json=auth).json()
        assert send(client, dict(auth, version=current["version"])).is_success

    def applied():
        state = manager.get(JOBS + "/" + job["id"]).json()
        return [next(h["source"] for h in t["history"] if h["id"] == t["applied"])
                for t in state["targets"]]

    for target in job["targets"]:
        submit(target)
    ids = applied()
    query = dict(sources=ids, kind="references")
    assert len(set(ids)) == 9
    assert manager.post(url + "/partition", json=query).json() == [ids]
    assert manager.post(url + "/partition", json=dict(query, sources=ids + ids[:1])).status_code == 422
    submit(job["targets"][0])
    assert manager.post(url + "/partition", json=query).status_code == 409
    fresh = applied()
    assert fresh[0] != ids[0] and fresh[1:] == ids[1:]
    assert manager.post(url + "/partition", json=dict(query, sources=fresh)).json() == [fresh]
