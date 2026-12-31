"""Authenticated form handoffs with synthetic data and disposable PostgreSQL."""
import json
from pathlib import Path

from galpi import form_portable
from galpi.backend.store import digest
from scripts.form_lab.fixtures import line, package
from tests.galpi.test_collection import manager, register, SECOND, JOBS, invitation, start
from tests.galpi.test_teams import API, browsers, site
from tests.galpi.test_tool_market import four, market, find

PATH = API + "/forms"


def test_market_form_visibility_and_policy(four):
    a, b, c, admin = four
    item = find(a, "form-fill")
    assert item["kind"] == "agent" and item["installed"] and item["pinned"]
    market(a, "pin", item, pinned=False)
    assert "form-fill" not in a.get(PATH+"/pins").json()
    assert "form-fill" in b.get(PATH+"/pins").json()
    raw = package(line("지울 제목",1)+line("제거할 문장"))
    mapping = dict(handle="source",sha256=digest(raw),slots={"P0_0":"제목","P0_1":"본문"})
    data = form_portable.prepare(raw, mapping, "교육사업", False)[2]["file"]
    def save(kind, content):
        return a.post(PATH+"/save",json=dict(kind=kind,name="교육사업",file=content))
    assert save("form","private").status_code == 422
    draft = save("draft","private").json()["id"]
    share = dict(action="share",email=SECOND)
    assert a.post(PATH+"/item/"+draft,json=share).status_code == 422
    assert b.get(PATH+"/item/"+draft).status_code == 404
    first = save("form",data).json()
    assert first["version"] == 1 and save("form",data).json()["version"] == 2
    path = PATH+"/item/"+first["id"]
    assert a.post(path,json=share).is_success
    assert len(b.get(PATH).json()) == 1
    assert b.get(path).is_success and c.get(path).status_code == 404
    assert a.post(path,json=dict(share,email="other@example.org")).is_success
    market(admin,"policy",ops=True,org="",skill="open",plugin="open",form="org",reason="시험",policyRevision=0)
    assert c.get(path).status_code == 404 and c.get(PATH).json()==[]
    assert b.get(path).is_success
    assert a.post(path,json=dict(action="revoke")).is_success
    assert b.get(path).status_code == 404 and a.get(path).is_success
    assert len(a.get(PATH).json()) == 3


def test_form_handoff_rechecks_link_and_version(manager,browsers):
    staff=browsers()
    register(staff,SECOND)
    job=start(manager,names=["교육과"]).json()
    row=job["targets"][0]
    auth=invitation(row)
    def receive():
        return staff.post(PATH+"/receive",json=auth)
    version=receive().json()["version"]
    raw=(Path(__file__).resolve().parents[2]/"scripts/form_lab/examples/plan.hwpx").read_bytes()
    def send(v):
        return staff.post(PATH+"/submit",data={"link":json.dumps(dict(auth,version=v))},
                          files={"file":("교육.hwpx",raw)})
    assert send(version).is_success
    assert send(version).status_code == 409
    fresh=receive().json()["version"]
    assert fresh != version
    jobpath=JOBS+"/"+job["id"]
    tab=manager.get(jobpath).json()["targets"][0]
    assert tab["history"][0]["channels"] == ["form"]
    url=jobpath+"/files/"+tab["history"][0]["source"]+"/download"
    assert manager.get(url).content == raw and staff.get(url).status_code == 404
    assert manager.post(jobpath+"/"+row["id"]+"/reissue",json=dict(previous=row["token"],stop=True)).is_success
    assert send(fresh).status_code == 410 and receive().status_code == 410


def test_upgrade_retains_forms_and_grants():
    from uuid import uuid4
    from galpi.pg_primary import SCHEMA_FILE
    from galpi.pg_transfer import postgres, statement

    sql=(Path(__file__).resolve().parents[2]/"scripts/galpi_forms_upgrade.sql").read_text()
    assert sql.split("BEGIN;\n")[1].split("\nCOMMIT;")[0] in SCHEMA_FILE.read_text()
    schema="forms_"+uuid4().hex
    with postgres() as pg:
        pg.autocommit=True
        pg.execute(statement("CREATE SCHEMA {}",schema))
        try:
            pg.execute(statement("SET search_path TO {},pg_temp",schema))
            pg.execute(sql)
            pg.execute("""INSERT INTO galpi_forms (id,owner,kind,name,version,content,created)
                          VALUES ('F1','author','form','서식',1,'saved',0)""")
            pg.execute("INSERT INTO galpi_form_grants(form,recipient) VALUES ('F1','member')")
            pg.execute(sql)
            assert pg.execute("""SELECT content FROM galpi_forms f JOIN galpi_form_grants g
                              ON f.id=g.form WHERE g.recipient='member'""").fetchone()[0]=="saved"
            pg.execute("DELETE FROM galpi_forms WHERE id='F1'")
            assert not pg.execute("SELECT 1 FROM galpi_form_grants").fetchone()
        finally:
            pg.execute("ROLLBACK")
            pg.execute(statement("DROP SCHEMA {} CASCADE",schema))


def test_plain_heading_after_grid_must_be_entirely_structural():
    from galpi import form_reply
    from galpi.onedit import layout_map

    raw = Path("scripts/form_lab/examples/plan.hwpx").read_bytes()
    scan = layout_map.describe(raw, "fixture", digest(raw), cell_geometry=True)
    fields, keep = form_reply._structure(scan)
    heading, body = scan["items"][-2:]
    assert heading["id"] in keep and fields[body["id"]] == "세부추진내용"
    for text, expected in [("향후 계획", "향후계획"), ("세부 추진 내용 (김담당)", ""),
                           ("주요 실적 10건", ""), ("가상기관장", "")]:
        heading.update(sample=text, length=len(text))
        assert form_reply._after_grid(scan["items"], len(scan["items"])-2) == expected
