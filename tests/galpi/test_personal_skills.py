"""Private stores, real account cookies and synthetic text only."""
from concurrent.futures import ThreadPoolExecutor

from fastapi import HTTPException
import pytest

from galpi.backend.runtime import limits
from galpi.backend.store import dump
from galpi.shared import Member
from galpi.writing import personal
from tests.core.test_app import send
from tests.galpi.test_accounts import EMAIL, SECOND, LUNA, SOLAR, browsers, site, register
from tests.galpi.test_onedit import api, isolated, post
from tests.galpi.test_teams import group
from tests.galpi.test_writing import compose, doc

SKILL = dict(title="행사 준비", description="개막식 일정 작성", prompt="이벤트를 오전과 오후로 구분합니다.")


@pytest.fixture
def global_skill_sharing(site):
    """Only tests of an explicitly authorized whole-member share opt in."""
    with site.web.db() as db:
        db.execute("INSERT OR REPLACE INTO settings VALUES('market.allow_global_sharing','1')")


def pin(item):
    return {k: item[k] for k in ("key", "sha256")}


def act(c, name, base=LUNA, **kw):
    return c.post(base + "/onedit/personal-" + name, json=kw)


def member(c):
    return Member("@account-" + c.headers["X-Galpi-Workspace"], "luna", {})


def upload(c, name, text):
    r = c.post(LUNA + "/files", content=text.encode(), headers={"x-filename": name})
    r.raise_for_status()
    return r.json()["id"]


def test_local_skill_lifecycle_and_racing_edits(api):
    initial = post(api, "personal-list")
    assert "no-store" in initial.headers["cache-control"]
    assert initial.json() == dict(canShare=False, items=[], teams=[])
    assert post(api, "personal-save", **SKILL, audience="all").status_code == 403
    for extra in (dict(turn="T1"), dict(title=" "), dict(prompt=""), dict(attachments=[{"role": "example"}]),
                  dict(attachments=[{"role": "example", "share": 1, "source": "D1"}]), dict(sha256="bogus")):
        assert post(api, "personal-save", **(SKILL | extra)).status_code == 422
    f = api.post("/api/files", headers={"x-filename": "test.txt"}, content=b"example").json()["id"]
    assert post(api, "personal-save", **SKILL, attachments=[dict(source=f, role="example")]).status_code == 403
    original = post(api, "personal-save", **SKILL).json()
    assert post(api, "personal-get", key=original["key"]).json() == original
    assert SKILL["prompt"] not in post(api, "personal-list").text
    assert api.post("/api/onedit/personal-get", headers={"Authorization": api.other},
                    json=dict(key=original["key"])).status_code == 403
    with api.app.state.store.db() as db, pytest.raises(HTTPException):
        owner = db.execute("SELECT id FROM users WHERE org='one'").fetchone()[0]
        personal.bind(db, owner, dict(key=original["key"], sha256=None), "행사", "manual")
    with ThreadPoolExecutor(2) as pool:
        edits = list(pool.map(lambda p: post(api, "personal-save", **pin(original),
                                             title="수정", prompt=p), ["수정본 1", "수정본 2"]))
    assert sorted(r.status_code for r in edits) == [200, 409]
    current = next(r.json() for r in edits if r.is_success)
    assert current["sha256"] != original["sha256"]
    assert post(api, "personal-delete", **pin(original)).status_code == 409
    assert post(api, "personal-delete", **pin(current)).is_success
    assert not post(api, "personal-list").json()["items"]


def test_role_boundaries_and_excerpt_budget(api):
    sources = [
        doc(api, "knowledge.txt", "비공개할 내용\n" + "A" * 1100 + "\n개막식 시작시각 9시"),
        doc(api, "template.txt", "구분\n부서\n예산"),
        doc(api, "example.txt", "모범 문체 예시"),
    ]
    role_assets = [dict(source=s, role=r) for s, r in zip(sources, ("knowledge", "template", "example"))]
    item = post(api, "personal-save", **SKILL, attachments=role_assets).json()
    with api.app.state.store.db() as db:
        owner = db.execute("SELECT id FROM users WHERE org='one'").fetchone()[0]
        # ThreadView restricts unrelated searches with a temporary view of this name.
        db.scope("CREATE TEMP VIEW sources AS SELECT * FROM main.sources WHERE false", (), (), ())
        assert db.execute("SELECT 1 FROM sources").fetchone() is None
        guide, proof = personal.bind(db, owner, pin(item), "개막식 일정을 작성", "auto")
        assert all(x in guide for x in ("지식 자료", "개막식 시작시각 9시", "출력 서식", "부서", "모범 사례", "모범 문체 예시"))
        assert "비공개할 내용" not in guide
        assert personal.origins(db, owner, proof) == set(sources)
        assert not any(s in str(proof) for s in sources)
        included = set()
        assert "지식 자료" not in personal.bind(db, owner, pin(item), "비행장", "manual", included=included)[0]
        assert "knowledge" not in included
    long_file = doc(api, "dense.txt", "개막식 " + '"' * 1200)
    item = post(api, "personal-save", title="분량", prompt="가" * 4000,
                attachments=role_assets + [dict(source=long_file, role="knowledge")]).json()
    with api.app.state.store.db() as db:
        guide, _ = personal.bind(db, owner, pin(item), "개막식", "auto")
        assert "가" * 4000 in guide and limits(dump(guide)) <= item["reserve"] <= personal.GUIDE_LIMIT


def test_direct_grant_published_passages_only_and_private_copy(browsers, site, global_skill_sharing):
    a, b, stranger = browsers(), browsers(), browsers()
    for who, email in zip((a, b, stranger), (EMAIL, SECOND, "stranger@example.org")):
        register(who, email)
    public = upload(a, "agenda.txt", "개막식 시작시각 9시")
    private = upload(a, "author-only.txt", "가상 작성자 메모")
    assert a.put(LUNA + "/memories/new", json=dict(body="가상 개인 기억", scope="global", confirmed=True)).is_success
    chat = LUNA + "/chats/" + a.post(LUNA + "/chats").json()["id"]
    send(a, chat, "가상 원본 대화")
    assets = [dict(source=public, role="knowledge", share=True), dict(source=private, role="example")]
    assert act(b, "save", **SKILL, attachments=assets).status_code == 403
    assert act(a, "save", **SKILL, audience="people", emails=["missing@example.org"]).status_code == 422
    skill = act(a, "save", **SKILL, attachments=assets, audience="people", emails=[SECOND]).json()
    assert skill["owned"] and skill["emails"] == [SECOND]
    assert [a["original"] for a in skill["attachments"]] == [public, private]
    assert act(a, "get", SOLAR, key=skill["key"]).json() == skill
    assert all(x["key"] != skill["key"] for x in act(stranger, "list").json()["items"])
    assert act(stranger, "get", key=skill["key"]).status_code == 403
    assert act(stranger, "copy", **pin(skill)).status_code == 403
    assert act(b, "save", **SKILL, **pin(skill)).status_code == 403
    assert act(b, "delete", **pin(skill)).status_code == 403
    assert not next(x for x in act(b, "list").json()["items"] if x["key"]==skill["key"])["added"]
    shared = act(b, "get", key=skill["key"]).json()
    assert not shared["owned"] and not shared["emails"]
    assert [x["name"] for x in shared["attachments"]] == ["agenda.txt"]
    assert not any(x in str(shared) for x in (private, public, "author-only", EMAIL, SECOND))
    with site.web.db() as db:
        assert not any(v["key"] == skill["key"] for v in personal.candidates(db, member(b)))
        with pytest.raises(HTTPException):
            personal.check(db, member(b), pin(skill), "auto")
    chat = SOLAR + "/chats/" + b.post(SOLAR + "/chats").json()["id"]
    send(b, chat, "개막식 일정", onedit=compose(**pin(skill)))
    wire = str(site.models[1].inputs[-1])
    assert "개막식 시작시각 9시" in wire and SKILL["prompt"] in wire
    assert all(x not in wire for x in ("가상 작성자 메모", "가상 개인 기억", "가상 원본 대화", private, public))
    assert not b.get(LUNA + "/files").json()
    assert act(b, "add", **pin(skill), added=True).is_success
    with site.web.db() as db:
        candidates = personal.candidates(db, member(b))
        candidates = [c for c in candidates if c["key"] == skill["key"]]
        assert len(candidates) == 1
        assert not any(k in candidates[0] for k in ("prompt", "attachments", "emails", "team"))
        assert not personal.origins(db, member(b), dict(kind="personal", **pin(skill)))
    assert act(b, "add", **pin(skill), added=False).is_success
    assert act(b, "add", **pin(skill), added=True).is_success
    copy = act(b, "copy", **pin(skill)).json()
    copied = copy["attachments"][0]
    assert copy["owned"] and copy["audience"] == "private" and not copied["share"]
    assert copied["id"] != shared["attachments"][0]["id"]
    assert act(b, "save", **SKILL, attachments=[dict(id=copied["id"], role="template")]).status_code == 403
    changed = act(a, "save", **SKILL, **pin(skill), audience="all", attachments=assets).json()
    assert act(b, "copy", **pin(skill)).status_code == 409
    assert not act(b, "get", key=skill["key"]).json()["added"]
    assert act(stranger, "get", key=changed["key"]).is_success
    assert a.put(LUNA + "/files/" + private + "/permission", json={"enabled": False}).is_success
    assert act(b, "get", key=changed["key"]).is_success
    assert not act(a, "get", key=changed["key"]).json()["available"]
    with site.web.db() as db:
        assert not any(v["key"] == skill["key"] for v in personal.candidates(db, member(a)))
        with pytest.raises(HTTPException):
            personal.bind(db, member(a), pin(changed), "개막식 일정", "manual")
    assert a.delete(LUNA + "/files/" + public).is_success
    assert act(b, "get", key=changed["key"]).status_code == 403
    assert act(a, "delete", **pin(changed)).is_success
    edited = act(b, "save", **pin(copy), title="복제본", prompt="내용 검토",
                 attachments=[dict(id=copied["id"], role="knowledge")]).json()
    with site.web.db() as db:
        guide, proof = personal.bind(db, member(b), pin(edited), "개막식", "auto")
        assert "내용 검토" in guide and "개막식 시작시각 9시" in guide
        assert not personal.origins(db, member(b), proof)
    assert act(b, "delete", **pin(edited)).is_success
    with site.web.db() as db:
        assert not db.execute("SELECT * FROM galpi_skill_passages").fetchone()


def test_workspace_membership_at_use(browsers, site):
    a, b, c, path = group(browsers)
    team = path.split("/")[-1]
    assert act(a, "save", **SKILL, audience="workspace", team="임의 이름").status_code == 422
    assert act(a, "list").json()["teams"] == [dict(id=team, title="민원팀")]
    skill = act(a, "save", **SKILL, audience="workspace", team=team).json()
    assert act(c, "get", key=skill["key"]).is_success
    assert act(b, "add", **pin(skill), added=True).is_success
    grant = b.get(LUNA + "/teams").json()[0]["grantId"]
    assert a.put(path + "/members/" + grant, json=dict(action="remove")).is_success
    assert act(b, "get", key=skill["key"]).status_code == 403
    with site.web.db() as db:
        assert not any(v["key"] == skill["key"] for v in personal.candidates(db, member(b)))
        with pytest.raises(HTTPException):
            personal.check(db, member(b), pin(skill), "manual")
    assert act(c, "get", key=skill["key"]).is_success


def test_blocked_file_and_previous_private_cannot_be_published(browsers, site, global_skill_sharing):
    a = browsers()
    register(a)
    source = upload(a, "input.txt", "internal")
    asset = dict(source=source, role="example", share=True)
    with site.web.db() as db:
        db.execute("INSERT INTO galpi_originals VALUES(?,?,?)", (source, member(a), "luna"))
    assert act(a, "save", **SKILL, audience="all", attachments=[asset]).status_code == 403
    with site.web.db() as db:
        db.execute("DELETE FROM galpi_originals WHERE record=?", (source,))
        db.execute("INSERT INTO galpi_live_use VALUES(?,?,?)", (member(a), source, "connection"))
    assert act(a, "save", **SKILL, audience="all", attachments=[asset]).status_code == 403


def test_additive_postgres_upgrade_matches_installation():
    from galpi.pg_primary import SCHEMA_FILE
    script = SCHEMA_FILE.parents[1] / "scripts/galpi_personal_skills_upgrade.sql"
    definitions = script.read_text().split("END $scope$;")[1].split("COMMIT;")[0]
    definitions = definitions.replace(" IF NOT EXISTS ", " ").replace("CREATE OR REPLACE ", "CREATE ")
    assert definitions.count("CREATE TABLE ") == 5
    for ddl in definitions.strip().split(";"):
        assert ddl.strip() in SCHEMA_FILE.read_text()


def test_owner_link_status_does_not_upgrade_or_publish_newer_source(browsers, site):
    a, b = browsers(), browsers()
    register(a)
    register(b, SECOND)
    first = upload(a, "agenda.txt", "original")
    item = act(a, "save", **SKILL, audience="people", emails=[SECOND],
               attachments=[dict(source=first, role="knowledge", share=True)]).json()
    second = upload(a, "agenda.txt", "replacement")

    def link():
        return act(a, "get", key=item["key"]).json()["attachments"][0]
    assert link()["original"] == first and link()["edition"]["newer"] == second
    with site.web.db() as db:
        db.execute("UPDATE sources SET name='private-name.txt' WHERE id=?", (first,))
        db.execute("INSERT INTO galpi_work_files VALUES(?,?)", (first, "office"))
    state = link()["edition"]
    assert state["renamed"] and state["moved"] and "newer" not in state
    shared = act(b, "get", key=item["key"])
    assert "private-name" not in shared.text and "edition" not in shared.json()["attachments"][0]
    a.put(LUNA + "/files/" + first + "/permission", json={"enabled": False}).raise_for_status()
    assert link()["edition"]["blocked"] and not link()["available"]
    a.delete(LUNA + "/files/" + first).raise_for_status()
    assert link()["edition"]["missing"]
    new = act(a, "save", **SKILL, **pin(item), attachments=[dict(source=second, role="knowledge")]).json()
    assert new["attachments"][0]["original"] == second and not new["attachments"][0]["share"]
