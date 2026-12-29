"""Members and operators use different routes even on the same tool."""
from tests.galpi.test_accounts import browsers
from tests.galpi.test_personal_skills import act, pin, upload
from tests.galpi.test_plugins import FRAME, upload as app_upload
from tests.galpi.test_plugin_versions import publish as release
from tests.galpi.test_tool_market import SKILL, account, find, four, market, publish
from tests.galpi.test_website import site


def test_new_site_default_review_and_global_grant_are_separate(four):
    a, b, c, admin = four
    with a.web.db() as db:
        db.execute("DELETE FROM settings WHERE name IN ('market.approval','market.allow_global_sharing')")
    settings = market(admin, ops=True)
    assert settings["approval"] and not settings["allowGlobalSharing"]
    market(b, "sharing", ops=True, allowGlobalSharing=True, status=403)
    market(admin, "sharing", ops=True, allowGlobalSharing="1", status=400)
    market(admin, "sharing", ops=True, allowGlobalSharing=True)
    direct = act(a, "save", **SKILL, audience="all").json()
    source = direct["key"]
    publish(a, find(a, source))
    assert find(c, source)["direct"]
    market(admin, "sharing", ops=True, allowGlobalSharing=False)
    assert not find(b, source) and not find(c, source)
    pending = find(admin, source, ops=True)
    assert pending["status"] == "pending"
    market(admin, "approve", pending, ops=True)
    assert find(b, source)["published"] and not find(b, source)["direct"]
    assert not find(c, source)
    assert "history" not in market(a) and "editions" not in market(b)


def test_only_selected_extracted_material_and_live_review_authorize_approval(four, monkeypatch):
    a, b, c, admin = four
    market(admin, "approval", approval=True, ops=True)
    private = upload(a, "private.txt", "DIRECT_ONLY_BODY")
    public = upload(a, "public.txt", "공개 자료 " + "가" * 13000 + " 끝부분")
    skill = act(a, "save", **SKILL, attachments=[
        dict(source=private, role="knowledge", share=True),
        dict(source=public, role="example", share=False)]).json()
    source = skill["key"]
    publish(a, find(a, source), assets=[skill["attachments"][1]["id"]])
    row = find(admin, source, ops=True)
    assert "private.txt" not in str(row) and "public.txt" in str(row)
    market(b, "inspect", row, ops=True, status=403)
    market(admin, "approve", row, ops=True, status=409)
    content = market(admin, "inspect", row, ops=True)
    assert content["instructions"] == SKILL["prompt"]
    assert [f["name"] for f in content["files"]] == ["public.txt"]
    market(admin, "inspect", row, ops=True, file=1, status=409)
    market(admin, "inspect", row, ops=True, file=0, status=409)
    page = market(admin, "inspect", row, ops=True, file=0, reviewToken=content["reviewToken"])
    assert "공개 자료" in page["text"] and page["next"]
    last = market(admin, "inspect", row, ops=True, file=0, offset=page["next"], reviewToken=content["reviewToken"])
    assert "끝부분" in last["text"] and last["next"] is None
    assert "DIRECT_ONLY_BODY" not in str((page, last))
    receipt = content["reviewToken"]
    monkeypatch.setenv("GALPI_OPS_ADMINS", account(c))
    market(c, "approve", row, ops=True, reviewToken=receipt, status=409)
    monkeypatch.setenv("GALPI_OPS_ADMINS", account(admin))
    market(admin, "reject", row, ops=True, reason="재검토")
    market(admin, "inspect", find(admin, source, ops=True), ops=True, status=403)
    publish(a, find(a, source), assets=[])
    new = find(admin, source, ops=True)
    market(admin, "approve", new, ops=True, reviewToken=receipt, status=409)
    assert act(a, "save", **pin(skill), **{**SKILL, "title":"개인 수정본"}).is_success
    dashboard = str(market(admin, ops=True))
    for secret in ("개인 수정본", SKILL["prompt"], "DIRECT_ONLY_BODY", receipt):
        assert secret not in dashboard


def test_exact_static_package_warning_preview_and_block_invalidate_review(four):
    a, b, c, admin = four
    app = app_upload(a, "create", body=b'<html><p>v1</p><script>const password="synthetic-demo"</script></html>').json()
    source = app["id"]
    assert not market(admin, ops=True)["editions"]
    market(admin, "approval", approval=True, ops=True)
    publish(a, find(a, source))
    pending = find(admin, source, ops=True)
    assert release(a, app, name="비공개 후속판", confirm="true").is_success
    panel = market(admin, ops=True)
    assert "비공개 후속판" not in str(panel) and "synthetic-demo" not in str(panel)
    edition, = panel["editions"]
    assert edition["version"] == "1"
    checked = market(admin, "inspect", pending, ops=True)
    assert "인증정보" in str(checked["warnings"]) and "synthetic-demo" not in str(checked)
    assert "<p>v1" in market(admin, "inspect", pending, ops=True, file=0, reviewToken=checked["reviewToken"])["text"]
    ticket = market(admin, "inspect", pending, ops=True, preview=True, reviewToken=checked["reviewToken"])
    assert b.get(ticket["src"], headers=FRAME).status_code == 403
    frame = admin.get(ticket["src"], headers=FRAME)
    assert frame.is_success and "window.galpi" not in frame.text
    market(a, "block", edition, ops=True, reason="실패", status=403)
    market(admin, "block", edition, ops=True, reason=" ", status=400)
    blocked = market(admin, "block", edition, ops=True, reason="확인 중")
    assert admin.get(ticket["src"], headers=FRAME).status_code == 403
    market(admin, "unblock", edition, ops=True, reason="옛 화면", status=409)
    market(admin, "inspect", next(t for t in blocked["items"] if t["id"] == source), ops=True, status=403)
    market(admin, "approve", next(t for t in blocked["items"] if t["id"] == source), ops=True, status=409)
    reset = market(admin, "unblock", blocked["editions"][0], reason="재검토 완료", ops=True)
    assert admin.get(ticket["src"], headers=FRAME).status_code == 403
    market(admin, "approve", next(t for t in reset["items"] if t["id"] == source), ops=True, reviewToken=checked["reviewToken"], status=409)
    market(admin, "approve", next(t for t in reset["items"] if t["id"] == source), ops=True, reason="공개 가능")
    assert find(b, source)["version"] == "1"
    assert "확인 중" not in str(market(b))
    events = market(admin, ops=True)["history"]
    assert [r["reason"] for r in events if r["reason"]] == ["공개 가능", "재검토 완료", "확인 중"]
    market(a, "stop", find(a, source))
    history = market(admin, ops=True)["history"]
    assert "비공개 후속판" not in str(history)
    assert history[0]["version"] == "1" and history[0]["name"] == pending["name"]


def test_approval_policies_apply_only_to_their_selected_scope(four):
    owner, member, outside, admin = four
    market(admin, "approval", ops=True, approval=True)
    config = market(admin, "approval", ops=True, scope="org", approval=False)
    assert not config["approval"] and config["approvalAll"]
    source = act(owner, "save", **SKILL).json()["key"]
    publish(owner, find(owner, source), scope="org", approval=False)
    assert find(member, source) and not find(outside, source)
    publish(owner, find(owner, source), scope="all", approval=False, status=409)
    publish(owner, find(owner, source), scope="all", approval=True)
    assert not find(outside, source)
    pending = find(admin, source, ops=True)
    assert pending["status"] == "pending"
    config = market(admin, "approval", ops=True, scope="all", approval=False)
    assert not config["approval"] and not config["approvalAll"] and not find(outside, source)
    market(admin, "approve", pending, ops=True)
    assert find(outside, source)["published"]


def test_static_registration_warns_without_echoing_contacts_or_credentials(four):
    author, *_ = four
    app = b'<p>010-0000-9999</p><script>const apiKey="synthetic-value"</script>'
    response = app_upload(author, "preview", body=app).json()
    messages = str(response["issues"])
    assert "인증정보" in messages and "연락처" in messages
    assert "synthetic-value" not in messages and "010-0000-9999" not in messages
