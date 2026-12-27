"""Whole-members direct skill grants are independent of publication and targeted sharing."""
import pytest
from fastapi import HTTPException

from galpi.writing import personal
from tests.galpi.test_accounts import SECOND, browsers
from tests.galpi.test_personal_skills import act, member, pin, upload
from tests.galpi.test_teams import group
from tests.galpi.test_tool_market import SKILL, find, four, market, publish
from tests.galpi.test_website import site


def global_policy(c, value):
    with c.web.db() as db:
        db.execute("DELETE FROM settings WHERE name='market.allow_global_sharing'")
        if value is not None:
            db.execute("INSERT INTO settings VALUES('market.allow_global_sharing',?)", (value,))


def test_default_rejects_global_but_keeps_private_targeted_and_workspace_shares(browsers):
    owner, recipient, other, path = group(browsers)
    for value in (None, "0", "invalid"):
        global_policy(owner, value)
        catalog = act(owner, "list").json()
        assert catalog["canShare"] and not catalog["canShareAll"]
        assert act(owner, "save", **SKILL, audience="all").status_code == 403
    private = act(owner, "save", **SKILL).json()
    assert act(recipient, "get", key=private["key"]).status_code == 403
    targeted = act(owner, "save", **pin(private), **SKILL, audience="people", emails=[SECOND]).json()
    assert act(recipient, "get", key=targeted["key"]).is_success
    assert act(other, "get", key=targeted["key"]).status_code == 403
    team = act(owner, "save", **pin(targeted), **SKILL, audience="workspace", team=path.split("/")[-1]).json()
    assert act(other, "get", key=team["key"]).is_success


def test_disable_global_rechecks_old_pins_and_retains_only_market_materials(four):
    owner, recipient, outside, _ = four
    global_policy(owner, "1")
    assert act(owner, "list").json()["canShareAll"]
    files = [upload(owner, name, text) for name, text in
             [("direct.txt", "직접 공유 문서"), ("market.txt", "마켓 공개 문서")]]
    skill = act(owner, "save", **SKILL, audience="all", attachments=[
        dict(source=k, role="knowledge", share=i == 0) for i, k in enumerate(files)]).json()
    key = skill["key"]
    before = act(outside, "copy", **pin(skill)).json()
    assert act(outside, "add", **pin(skill), added=True).is_success
    with owner.web.db() as db:
        db.execute("INSERT OR REPLACE INTO settings VALUES('market.approval','0')")
    publish(owner, find(owner, key), assets=[skill["attachments"][1]["id"]])
    assert find(recipient, key)["direct"] and find(outside, key)["direct"]
    global_policy(owner, "0")
    assert not find(outside, key)
    assert not act(outside, "list").json()["canShareAll"]
    assert act(outside, "get", key=key).status_code == 403
    assert act(outside, "copy", **pin(skill)).status_code == 403
    assert act(outside, "get", key=before["key"]).is_success
    with owner.web.db() as db:
        assert key not in {item["key"] for item in personal.candidates(db, member(outside))}
        with pytest.raises(HTTPException):
            personal.bind(db, member(outside), pin(skill), "문서", "manual")
    allowed = act(recipient, "get", key=key).json()
    assert allowed["viaMarket"] and not find(recipient, key)["direct"]
    assert [a["name"] for a in allowed["attachments"]] == ["market.txt"]
    assert act(owner, "get", key=key).json()["sharingPaused"]
    assert act(owner, "save", **pin(skill), **SKILL, audience="all").status_code == 403
    global_policy(owner, "1")
    assert act(outside, "get", key=key).json()["added"]
    assert len(act(recipient, "get", key=key).json()["attachments"]) == 2
    global_policy(owner, "0")
    private = act(owner, "save", **pin(skill), **SKILL, audience="private",
                  attachments=[dict(id=a["id"], role=a["role"]) for a in skill["attachments"]]).json()
    assert private["audience"] == "private"
    global_policy(owner, "1")
    assert not find(outside, key) and find(recipient, key)["published"]
    market(owner, "stop", find(owner, key))
    assert not find(recipient, key)


def test_global_share_events_do_not_record_private_revisions_or_recipient_emails(four):
    owner, *_ = four
    global_policy(owner, "1")
    skill = act(owner, "save", **SKILL, audience="all").json()
    again = act(owner, "save", **pin(skill), **SKILL, audience="all").json()
    private = act(owner, "save", **pin(again), title="비공개 제목", prompt="비공개 지침",
                  audience="people", emails=[SECOND]).json()
    assert private["audience"] == "people"
    with owner.web.db() as db:
        events = db.execute("""SELECT action,version,name,reason FROM galpi_market_events
            WHERE kind='skill' AND source=?""", (skill["key"],)).fetchall()
        assert len(events) == 2
        assert {tuple(row) for row in events} == {
            ("전체 직접 공유", skill["sha256"], SKILL["title"], ""),
            ("전체 직접 공유 해제", again["sha256"], SKILL["title"], ""),
        }
