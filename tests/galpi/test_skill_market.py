"""Private skill discovery, edition review and per-recipient selection settings."""
from fastapi import HTTPException
from pydantic import ValidationError
import pytest

from galpi.writing import personal
from tests.galpi.test_accounts import SECOND, browsers, register, site
from tests.galpi.test_connector_admin import FIRST, operator
from tests.galpi.test_connector_use import setup
from tests.galpi.test_personal_skills import global_skill_sharing, SKILL, act, member, pin


def items(c):
    response = act(c, "list")
    response.raise_for_status()
    return [v for v in response.json()["items"] if not v.get("viaMarket")]


def test_public_metadata_requires_visibility_and_only_contains_reference(operator, browsers):
    a, b, stranger = operator, browsers(), browsers()
    register(b, SECOND)
    register(stranger, "other@example.org")
    source, calls = setup(a)
    link = dict(id=source["id"], purpose="합성 자료 조회", required=True)
    fields = dict(**SKILL, tags=[" 업무 ", "검토", "업무"], outputType="표", connection=link)
    original = act(a, "save", **fields, audience="people", emails=[SECOND])
    original.raise_for_status()
    skill = original.json()
    shared, = items(b)
    assert shared["tags"] == ["업무", "검토"] and shared["outputType"] == "표"
    assert shared["connection"] == link
    assert not shared["added"] and not shared["automatic"] and not shared["updatedEdition"]
    assert not {"emails", "team", "prompt", "attachments"} & shared.keys()
    assert not items(stranger)
    for name in ("get", "automatic", "copy", "add"):
        data = {"key":skill["key"]} if name == "get" else pin(skill)
        if name == "automatic":
            data["enabled"] = True
        if name == "add":
            data["added"] = True
        assert act(stranger, name, **data).status_code == 403
    copied = act(b, "copy", **pin(skill)).json()
    assert copied["owned"] and copied["audience"] == "private" and copied["key"] != skill["key"]
    for name in ("tags", "outputType", "connection"):
        assert copied[name] == shared[name]
    assert not calls
    for private in (source["endpoint"], FIRST, "Authorization", SECOND):
        assert private not in str([shared, copied])
    # An independent private copy retains its public metadata on revocation.
    revised = act(a, "save", **pin(skill), **SKILL, connection=None).json()
    assert "connection" not in revised and not revised["tags"] and not revised["outputType"]
    assert act(b, "get", key=skill["key"]).status_code == 403
    assert [item["key"] for item in items(b)] == [copied["key"]]
    assert act(b, "get", key=copied["key"]).json() == copied


def test_per_member_switch_survives_owner_edits_and_forces_shared_review(browsers, site, global_skill_sharing):
    a, b = browsers(), browsers()
    register(a)
    register(b, SECOND)
    original = act(a, "save", **SKILL, audience="all").json()
    def candidates(db, c):
        return [v for v in personal.candidates(db, member(c)) if v["key"] == original["key"]]

    assert original["automatic"] and not original["updatedEdition"]
    assert act(b, "automatic", **pin(original), enabled=True).status_code == 403
    act(b, "add", **pin(original), added=True).raise_for_status()
    act(b, "automatic", **pin(original), enabled=False).raise_for_status()
    act(b, "add", **pin(original), added=True).raise_for_status()
    receiver, = items(b)
    assert receiver["added"] and not receiver["automatic"]
    with site.web.db() as db:
        assert candidates(db, a) == items(a)
        assert not candidates(db, b)
        assert personal.check(db, member(b), pin(original), "manual")
        with pytest.raises(HTTPException):
            personal.check(db, member(b), pin(original), "auto")
    act(b, "automatic", **pin(original), enabled=True).raise_for_status()
    act(a, "automatic", **pin(original), enabled=False).raise_for_status()
    with site.web.db() as db:
        assert not candidates(db, a)
        assert candidates(db, b) == items(b)
    revised = act(a, "save", **pin(original), **SKILL, tags=["수정"], audience="all").json()
    assert not revised["automatic"]
    pending, = items(b)
    assert pending["updatedEdition"] and not pending["added"] and not pending["automatic"]
    assert act(b, "add", **pin(original), added=True).status_code == 409
    assert act(b, "automatic", **pin(revised), enabled=True).status_code == 403
    with site.web.db() as db:
        assert not candidates(db, b)
        with pytest.raises(HTTPException):
            personal.check(db, member(b), pin(revised), "auto")
    act(b, "add", **pin(revised), added=False).raise_for_status()
    assert not items(b)[0]["updatedEdition"]
    act(b, "add", **pin(revised), added=True).raise_for_status()
    assert items(b)[0]["automatic"]
    act(b, "automatic", **pin(revised), enabled=False).raise_for_status()
    private = act(a, "save", **pin(revised), **SKILL, tags=["보존"]).json()
    assert not items(b)
    assert act(b, "get", key=private["key"]).status_code == 403
    with site.web.db() as db:
        assert not candidates(db, b)
    act(a, "delete", **pin(private)).raise_for_status()
    with site.web.db() as db:
        assert not db.execute("SELECT 1 FROM galpi_skill_additions WHERE skill=?", (private["key"],)).fetchone()
        assert not db.execute("SELECT 1 FROM settings WHERE name LIKE ?", ("%"+private["key"]+"%",)).fetchone()


def test_metadata_validation_rejects_secrets_and_endpoint_overrides():
    link = dict(id="a"*32, purpose="조회", required=False)
    assert personal.Save(**SKILL, tags=["가"*24]*8, outputType="나"*40, connection=link)
    for extra in (dict(tags=[" "]), dict(tags=["가"*25]), dict(tags=["업무"]*9),
                  dict(outputType="다"*41), dict(automatic=False), dict(updatedEdition=True)):
        with pytest.raises(ValidationError):
            personal.Save(**SKILL, **extra)
    for extra in (dict(endpoint="https://example.org"), dict(auth="none"), dict(secret=FIRST),
                  dict(result="내용"), dict(id="x"*32), dict(purpose=" "), dict(purpose="가"*161),
                  dict(required=1)):
        with pytest.raises(ValidationError):
            personal.Save(**SKILL, connection=link | extra)
