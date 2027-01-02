"""Exercise approved and queued personal skill pins through authenticated routes."""
from pathlib import Path

from galpi.writing import personal
from tests.core.test_app import send
from tests.galpi.test_accounts import LUNA, browsers
from tests.galpi.test_personal_skills import act, member, pin, upload
from tests.galpi.test_tool_market import SKILL, find, four, market, publish
from tests.galpi.test_website import site
from tests.galpi.test_writing import compose


def save(owner, previous=None, **changes):
    data = {**SKILL, **changes}
    if previous:
        data.update(pin(previous))
    response = act(owner, "save", **data)
    response.raise_for_status()
    return response.json()


def test_snapshot_reuse_after_edit_review_promotes_only_submitted_edition(four, site):
    owner, reader, _, admin = four
    original = upload(owner, "annual.txt", "공개 회의비 820만원")
    first = save(owner, attachments=[dict(source=original, role="knowledge")], tags=["결산"])
    key = first["key"]
    publish(owner, find(owner, key), scope="all", assets=[first["attachments"][0]["id"]])
    act(reader, "add", **pin(first), added=True).raise_for_status()
    market(admin, "approval", approval=True, ops=True)
    newer = upload(owner, "replacement.txt", "심사 중 회의비 570만원")
    second = save(owner, first, title="중간 보고", prompt="심사 지침", tags=["검토 중"],
                  attachments=[dict(source=newer, role="example")])
    publish(owner, find(owner, key), scope="all", assets=[second["attachments"][0]["id"]])
    waiting = find(admin, key, ops=True)
    assert waiting["version"] == second["sha256"] and waiting["live"]["version"] == first["sha256"]
    assert "replacement.txt" in str(waiting["materials"])
    latest = save(owner, second, title="다음 미공개", description="비공개 설명", prompt="작성 중")
    assert "다음 미공개" not in str(market(admin, ops=True))
    assert "심사 지침" not in str(market(reader)) and "중간 보고" not in str(market(reader))
    listing = find(reader, key)
    assert listing["installed"] and "annual.txt" in str(listing)
    before = act(reader, "get", key=key).json()
    assert before["tags"] == ["결산"] and before["prompt"] == SKILL["prompt"]
    with reader.web.db() as db:
        candidate, = (s for s in personal.candidates(db, member(reader)) if s["key"] == key)
        assert candidate["sha256"] == first["sha256"] and "prompt" not in candidate
    chat = LUNA + "/chats/" + reader.post(LUNA + "/chats").json()["id"]
    send(reader, chat, "공개 회의비 알려줘", onedit=compose(**pin(first)))
    payload = str(site.models[0].inputs[-1])
    assert "820만원" in payload and SKILL["prompt"] in payload
    assert not any(value in payload for value in ("570만원", "심사 지침", "작성 중", "다음 미공개"))
    copied = act(reader, "copy", **pin(first)).json()
    assert copied["prompt"] == SKILL["prompt"] and copied["attachments"][0]["name"] == "annual.txt"
    inspected = market(admin, "inspect", waiting, ops=True)
    assert inspected["instructions"] == "심사 지침"
    assert [f["name"] for f in inspected["files"]] == ["replacement.txt"]
    market(admin, "approve", waiting, ops=True, reviewToken=inspected["reviewToken"])
    after = act(reader, "get", key=key).json()
    assert after["sha256"] == second["sha256"] and after["updatedEdition"] and not after["automatic"]
    assert "작성 중" not in str(after) and "비공개 설명" not in str(after)
    assert act(reader, "add", **pin(first), added=True).status_code == 409
    act(reader, "add", **pin(second), added=True).raise_for_status()
    assert find(reader, key)["installed"]
    with reader.web.db() as db:
        spec, = (s for s in personal.candidates(db, member(reader)) if s["key"] == key)
        guide, _ = personal.bind(db, member(reader), spec, "", "auto")
        assert "570만원" in guide and "820만원" not in guide
    act(owner, "delete", **pin(latest)).raise_for_status()
    assert not find(reader, key)
    assert act(reader, "get", key=copied["key"]).json()["title"] == SKILL["title"] + " (사본)"


def test_same_pin_asset_grants_survive_rejection_withdrawal_and_scope_reduction(four):
    owner, inside, outside, admin = four
    docs = [upload(owner, name, text) for name, text in
            [("public.txt", "전체"), ("agency.txt", "기관"), ("hidden.txt", "비공개")]]
    skill = save(owner, attachments=[dict(source=s, role="example") for s in docs])
    key = skill["key"]
    first, second, _ = [a["id"] for a in skill["attachments"]]
    publish(owner, find(owner, key), scope="all", assets=[first])
    market(admin, "approval", approval=True, ops=True)
    for action in ("reject", "withdraw", "approve"):
        publish(owner, find(owner, key), scope="org", assets=[second])
        assert not find(outside, key)
        assert [a["name"] for a in act(inside, "get", key=key).json()["attachments"]] == ["public.txt"]
        pending = find(admin, key, ops=True)
        preview = market(admin, "inspect", pending, ops=True)
        assert [a["name"] for a in preview["files"]] == ["agency.txt"] and "hidden.txt" not in str(preview)
        if action == "withdraw":
            market(owner, "withdraw", find(owner, key))
        elif action == "reject":
            market(admin, action, pending, ops=True, feedback="표기 보완")
        else:
            market(admin, action, pending, ops=True, reviewToken=preview["reviewToken"])
        assert not find(outside, key)
        market(admin, "approve", pending, ops=True, reviewToken=preview["reviewToken"], status=409)
    assert [a["name"] for a in act(inside, "get", key=key).json()["attachments"]] == ["agency.txt"]
    with owner.web.db() as db:
        assert db.execute("SELECT id FROM galpi_market_skill_assets WHERE skill=?", (key,)).fetchall() == [(second,)]


def test_source_permission_and_direct_audience_checked_independently(four):
    owner, inside, outside, admin = four
    source = upload(owner, "use.txt", "승인본 예산 자료")
    first = save(owner, attachments=[dict(source=source, role="knowledge")])
    key = first["key"]
    publish(owner, find(owner, key), assets=[first["attachments"][0]["id"]])
    direct = save(owner, first, title="직접 공유본", audience="people", emails=["other@example.org"])
    assert find(outside, key)["direct"] and find(outside, key)["name"] == "직접 공유본"
    assert find(inside, key)["name"] == SKILL["title"]
    permission = LUNA + "/files/" + source + "/permission"
    owner.put(permission, json={"enabled": False}).raise_for_status()
    assert not find(inside, key) and not find(admin, key, ops=True)["available"]
    assert act(inside, "get", key=key).status_code == 403
    assert act(outside, "get", key=key).json()["sha256"] == direct["sha256"]
    owner.put(permission, json={"enabled": True}).raise_for_status()
    assert find(inside, key)["published"]
    market(owner, "stop", find(owner, key))
    assert not find(inside, key) and find(outside, key)["direct"]


def test_detached_copy_text_lasts_until_last_reference(four):
    owner, editor, reader, admin = four
    original = upload(owner, "plan.txt", "승인된 사본 내용")
    shared = save(owner, audience="people", emails=["other@example.org"],
                  attachments=[dict(source=original, role="example", share=True)])
    copy = act(reader, "copy", **pin(shared)).json()
    key = copy["key"]
    publish(reader, find(reader, key), scope="all", assets=[copy["attachments"][0]["id"]])
    act(owner, "delete", **pin(shared)).raise_for_status()
    save(reader, copy, title="개인 초안")
    with editor.web.db() as db:
        guide, _ = personal.bind(db, member(editor), pin(copy), "", "manual")
        assert "승인된 사본 내용" in guide
    market(admin, "stop", find(admin, key, ops=True), ops=True)
    assert not find(editor, key)
    with editor.web.db() as db:
        assert not db.execute("SELECT 1 FROM galpi_skill_passages").fetchone()


def test_backfill_from_exact_legacy_pin_only(four):
    owner, reader, _, admin = four
    original = upload(owner, "previous.txt", "재사용")
    current = save(owner, attachments=[dict(source=original, role="example")])
    edited = save(owner, title="다른 기존 스킬")
    for skill in (current, edited):
        publish(owner, find(owner, skill["key"]), assets=[a["id"] for a in skill["attachments"]])
    updated = save(owner, edited, title="신청하지 않은 개인 수정")
    migration = (Path(__file__).resolve().parents[2] / "galpi/market_skill_editions.sql").read_text()
    with owner.web.db() as db:
        db.pg.execute("DROP TABLE galpi_market_skills, galpi_market_skill_assets CASCADE")
        db.pg.execute("ALTER TABLE galpi_market DROP COLUMN skill_review")
        db.pg.execute(migration)
        db.pg.execute(migration)
    assert "previous.txt" in str(find(reader, current["key"]))
    assert not find(reader, edited["key"]) and find(owner, edited["key"])["status"] == "outdated"
    assert "신청하지 않은 개인 수정" not in str(market(admin, ops=True))
    # Reapplying after a mismatched legacy pin starts a fresh review.
    # There is no approved snapshot for a comparison or to revive.
    market(admin, "approval", approval=True, ops=True)
    publish(owner, find(owner, edited["key"]))
    current_review = find(admin, edited["key"], ops=True)
    assert current_review["status"] == "pending" and not current_review.get("live")
    assert not find(reader, edited["key"])
    market(admin, "approve", current_review, ops=True)
    assert find(reader, edited["key"])["version"] == updated["sha256"]
