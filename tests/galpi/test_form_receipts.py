"""Exercise real validation and acknowledgement against an isolated synthetic job."""
import json
from pathlib import Path
from uuid import uuid4

import pytest

from galpi import form_links, form_receipts, market_access
from galpi.backend.store import dump
from tests.galpi.test_collection import JOBS, SECOND, manager, register, start, invitation
from tests.galpi.test_teams import API, browsers, site

GUEST = "/work/guest/forms"
MEMBER = API + "/forms"
SAMPLE = Path("scripts/form_lab/examples/plan.hwpx").read_bytes()


def upload(c, url, link, raw=SAMPLE):
    return c.post(url, data={"link": json.dumps(link)}, files={"file": ("신청서.hwpx", raw)})


def verify_recovery(c, base, link):
    first = c.post(base+"/receive", json=link).json()
    attempt = dict(link, version=first["version"], attempt=uuid4().hex)
    check = lambda data: c.post(base+"/status", json=data).json()
    assert check(attempt) == dict(version=attempt["version"], latest=None)
    result = upload(c, base+"/submit", attempt)
    assert result.is_success
    receipt = result.json()["receipt"]
    assert receipt["organization"] == "교육과"
    assert receipt["filename"] == "신청서.hwpx"
    assert receipt["id"].startswith("S") and receipt["time"] > 0 and receipt["number"] == 1

    # The server committed but the connection closed before the client read the receipt.
    status = check(attempt)
    assert "file" not in status and status["latest"]["confirmed"] is True
    assert status["latest"]["receipt"] == receipt
    assert upload(c, base+"/submit", attempt).json()["receipt"] == receipt
    assert upload(c, base+"/submit", attempt, SAMPLE+b"other").status_code == 409
    other = dict(attempt, attempt=uuid4().hex)
    assert check(other)["latest"]["confirmed"] is False
    assert upload(c, base+"/submit", other).status_code == 409
    assert c.post(base+"/receive", json=link).json()["latest"]["receipt"] == receipt

    # Deliberately submitting the same bytes as a correction gets a new number.
    correction = dict(other, version=status["version"])
    corrected = upload(c, base+"/submit", correction).json()["receipt"]
    assert corrected["id"] != receipt["id"] and corrected["number"] == 2
    assert check(attempt)["latest"]["confirmed"] is False
    assert upload(c, base+"/submit", attempt).status_code == 409
    return correction


@pytest.mark.parametrize("base", (GUEST, MEMBER))
def test_submission_receipt_bound_to_invitation_and_attempt(manager, browsers, base):
    job = start(manager, names=["교육과"]).json()
    target = job["targets"][0]
    c = browsers()
    if base == MEMBER:
        register(c, SECOND)
    proof = verify_recovery(c, base, invitation(target))
    job_url = JOBS+"/"+job["id"]
    assert len(manager.get(job_url).json()["targets"][0]["history"]) == 2
    if base == MEMBER:
        other = browsers().post(GUEST+"/status", json=proof).json()
        assert "receipt" not in other["latest"]
    assert manager.post(job_url+"/"+target["id"]+"/reissue", json=dict(previous=target["token"], stop=True)).is_success
    assert c.post(base+"/status", json=proof).status_code == 410
    assert upload(c, base+"/submit", proof).status_code == 410


def test_exercise_receipt_expires_with_invitation(manager, browsers):
    base = GUEST+"/trial"
    with manager.web.work.state.store.db() as db:
        db.execute("INSERT OR REPLACE INTO settings(name,value) VALUES(?,?)",
                   (market_access.POLICY, dump(dict(revision=1,rules={"":{"intake":dict(form_links.DEFAULTS,trial=True)}}))))
    owner, c = browsers(), browsers()
    for browser in (owner,c):
        assert browser.post(base+"/list", json={}).is_success
    create = dict(request=str(uuid4()), title="검증", names=["교육과"])
    job = upload(owner,base+"/create",create).json()["jobs"][0]
    proof = verify_recovery(c, base, invitation(job["targets"][0]))
    assert owner.post(base+"/delete", json={"job":job["id"]}).is_success
    assert c.post(base+"/status",json=proof).status_code == 410


def test_public_claim_duplicate_is_private_and_never_reuses_access(manager, browsers):
    a,b = browsers(), browsers()
    job = start(manager, names=["기관"]).json()
    path = MEMBER+"/collection/"+job["id"]+"/access"
    group = manager.post(path,json={"action":"issue"}).json()["group"]
    info = dict(job=job["id"], group=group, email="Sample@example.org", name="직원", dept="담당부서")
    url = GUEST+"/claim"
    first = a.post(url, json=info).json()
    info["email"] = info["email"].lower()
    repeated = a.post(url,json=info)
    assert repeated.status_code == 409 and repeated.json() == {"duplicate":True}
    assert len(manager.get(JOBS+"/"+job["id"]).json()["targets"]) == 2
    # Someone else typing that email cannot discover who has already participated.
    independent = b.post(url,json=info).json()
    assert not independent.get("duplicate") and independent["doc"] != first["doc"]
    acknowledged = a.post(url,json=dict(info,acknowledgeDuplicate=True)).json()
    assert acknowledged["doc"] not in (first["doc"],independent["doc"])
    res = manager.post(path,json={"action":"read"})
    assert res.json()["duplicates"] == [[2,3,4]]
    assert "example.org" not in res.text


def test_receipt_filenames_cannot_add_paths_or_forge_fields():
    assert form_receipts.filename("C:\\docs\\임시\n문서.hwpx") == "임시문서.hwpx"
    assert form_receipts.filename("a/../name\u202e.hwpx") == "name.hwpx"
    assert form_receipts.filename("x.txt") == "제출본.hwpx"
    assert len(form_receipts.filename("a"*200+".hwpx")) == 160


def test_receipt_survives_worker_restart(manager, browsers):
    """Read the durable acknowledgement in a new interpreter with no inherited pool."""
    import os
    import subprocess
    import sys
    from scripts.galpi_eval_store import isolated_host

    isolated_host()
    job = start(manager, names=["교육과"]).json()
    client = browsers()
    link = invitation(job["targets"][0])
    attempt = dict(link, version=client.post(GUEST+"/receive", json=link).json()["version"],
                   attempt=uuid4().hex)
    receipt = upload(client, GUEST+"/submit", attempt).raise_for_status().json()["receipt"]
    store = manager.web.work.state.store
    src = Path(__file__).resolve().parents[2]
    child = """
import json, sys
from datetime import date
from scripts.galpi_eval_store import isolated_host
from galpi.backend.store import Store
from galpi import form_agent, collection

isolated_host()
collection.today = lambda: date(2026, 12, 28)
data = json.load(sys.stdin)
store = Store(data["root"])
status = form_agent.exchange(store, "", form_agent.Probe(**data["attempt"]))
assert status["latest"]["confirmed"]
assert status["latest"]["receipt"] == data["receipt"]
"""
    # Keep the invitation and receipt off the process command line and test logs.
    clean = {k: v for k, v in os.environ.items() if k in (
        "PATH", "LD_LIBRARY_PATH", "PGHOST", "PGDATABASE", "PGUSER", "GALPI_TEST_PG", "PYTHONPATH",
    )}
    clean.update(CHATNEXT_EMBEDDING="lexical", HF_HUB_OFFLINE="1", OPENBLAS_NUM_THREADS="1")
    result = subprocess.run([sys.executable, "-B", "-c", child], cwd=src, env=clean,
                            input=json.dumps(dict(root=str(store.root), attempt=attempt, receipt=receipt)),
                            text=True, timeout=40)
    assert result.returncode == 0
    assert upload(client, GUEST+"/submit", attempt).json()["receipt"] == receipt
    assert len(manager.get(JOBS+"/"+job["id"]).json()["targets"][0]["history"]) == 1
