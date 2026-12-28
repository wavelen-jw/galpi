"""End-to-end checks through real account routes and disposable PostgreSQL."""
import httpx
import psycopg
import pytest

from tests.galpi.test_account_continuity import say
from tests.galpi.test_accounts import browsers, register, EMAIL, SECOND, SESSION
from tests.galpi.test_connector_admin import operator, post
from tests.galpi.test_connector_config import ENTRY, remote, restart, settings
from tests.galpi.test_connector_use import setup, user
from tests.galpi.test_personal_skills import act, pin, upload
from tests.galpi.test_plugin_bridge import command
from tests.galpi.test_plugin_saved_work import save, verify
from tests.galpi.test_plugin_versions import publish as release
from tests.galpi.test_plugins import upload as app_upload, URL
from tests.galpi.test_tool_market import account, four, market, publish, find, ORG, OTHER, SKILL, ADMIN, _install
from tests.galpi.test_website import LUNA, _thread, site
from tests.galpi.test_pg_backup import restored_store


def delegate(root, member, duty="reviewer", **kw):
    return market(root, "delegate", ops=True, account=account(member), org=ORG, duty=duty, reason="검수 배정", **kw)


def transfer(admin, target, key, **kw):
    row = find(admin, key, ops=True)
    return market(admin, "transfer", row, ops=True, account=account(target), previous=row.get("custodian"),
                  reason="인사 이동", confirm=True, **kw)


def test_roles_follow_current_org_and_deny_self_approval(four):
    a, b, c, root = four
    market(root, "approval", ops=True, approval=True)
    delegate(root, b)
    assert b.get(ADMIN).is_success
    for action in ("list","web.list","discover","market.approval","market.delegate","market.resolve"):
        assert b.post(ADMIN,json=dict(action=action)).status_code == 403
    keys = []
    for member in (a,b,c):
        key = act(member,"save",**SKILL).json()["key"]
        publish(member,find(member,key))
        keys.append(key)
    row = find(b,keys[0],ops=True)
    assert row and not find(b,keys[2],ops=True)
    market(b,"approve",find(b,keys[1],ops=True),ops=True,status=403)
    market(b,"inspect",find(root,keys[2],ops=True),ops=True,status=403)
    market(b,"approve",row,ops=True)
    publish(a,find(a,keys[0]),scope="all")
    assert not find(b,keys[0],ops=True)
    b.web.connectors.organizations[account(b)] = OTHER
    market(b,ops=True,status=403)
    delegate(root, b, "", previous=dict(org=ORG,duty="reviewer"))
    b.web.connectors.organizations[account(b)] = ORG
    assert b.get(ADMIN).status_code == 403


def test_revocation_applies_to_both_ends_and_open_frames(four):
    a, b, c, root = four
    app = app_upload(a, "create").json()
    assert command(a,app,"share",users=[],orgs=[ORG,OTHER]).is_success
    run = _install(c,app)["run"]
    record = save(c,run)
    skill = act(a,"save",**SKILL,audience="people",emails=[SECOND,"other@example.org"]).json()
    delegate(root,b,"manager")
    market(b,"policy",ops=True,org=OTHER,skill="org",plugin="market",reason="검수",policyRevision=0,status=403)
    market(b,"policy",ops=True,org=ORG,skill="org",plugin="market",reason="검수",policyRevision=0)
    assert not find(c,skill["key"]) and find(b,skill["key"])["direct"]
    assert act(a,"get",key=skill["key"]).json()["sharingPaused"]
    assert not find(c,app["id"]) and not find(b,app["id"])
    assert command(c,app,"check",run=run).json() is False
    verify(c,record)
    assert not act(c,"save",**SKILL,audience="people",emails=[SECOND]).is_success
    assert command(a,app,"share",users=[],orgs=[ORG]).status_code==403
    assert command(a,app,"share",users=[],orgs=[]).is_success
    publish(a,find(a,app["id"]))
    assert find(root,app["id"],ops=True)["status"]=="pending"
    market(b,"approve",find(b,app["id"],ops=True),ops=True)
    assert find(b,app["id"])["published"]
    assert command(c,app,"run").status_code==403


def test_transfer_exact_public_skill_keeps_author_work_private(four):
    a, b, c, root = four
    files = [upload(a,n+".txt",n+" 원문") for n in ("public","private")]
    skill = act(a,"save",**SKILL,attachments=[dict(source=f,role="knowledge",share=False) for f in files]).json()
    key = skill["key"]
    publish(a,find(a,key),assets=[skill["attachments"][0]["id"]])
    assert act(a,"save",**pin(skill),title="미제출",prompt="개인 지침").is_success
    transfer(root,c,key,status=403)
    with a.web.db() as db:
        db.execute("INSERT INTO settings VALUES(?,?)",("work.suspended."+account(a),"1"))
    transfer(root,b,key)
    item = act(b,"get",key=key).json()
    assert item["owned"] and item["prompt"] == SKILL["prompt"] and not item["automatic"]
    assert "private" not in str(item["attachments"]) and "public.txt" in str(item["attachments"])
    assert files[0] not in str(item)
    assert find(root,key)["materials"] and "미제출" not in str(market(root,ops=True))
    with a.web.db() as db:
        db.execute("DELETE FROM settings WHERE name=?",("work.suspended."+account(a),))
    assert any(x["title"]=="미제출" and x["owned"] for x in act(a,"list").json()["items"])
    assert act(a,"save",**pin(skill),**SKILL).status_code == 403
    assert act(b,"save",**pin(skill),**SKILL).is_success


def test_transfer_plugin_keeps_installed_work_and_fences_unpublished_versions(four):
    a,b,c,root = four
    app = app_upload(a,"create").json()
    key = app["id"]
    publish(a,find(a,key),scope="all")
    run = _install(c,app)["run"]
    work = save(c,run)
    assert release(a,app,name="PRIVATE-2",confirm="true").is_success
    transfer(root,b,key)
    assert not find(a,key)["owned"] and find(b,key)["owned"]
    assert "PRIVATE-2" not in b.post(URL,json=dict(action="list")).text
    assert command(b,dict(app,version=2),"preview-release").status_code==403
    assert command(c,app,"check",run=run).json() is True
    verify(c,work)
    _install(b,app)
    assert release(b,app,name="다음 판본",confirm="true").json()["version"]==3
    assert "PRIVATE-2" not in b.post(URL,json=dict(action="list")).text
    assert "handover" in market(root,ops=True)["history"][0]


def test_personal_connectors_do_not_fall_back_or_reuse_old_results(operator,browsers,site):
    a,b=operator,browsers()
    register(b,SECOND)
    item,calls=setup(a,personal=True)
    for client in (a,b):
        user(client,"search",item,query="문서",status=403)
    assert not calls
    user(b,"credential",item,secret="user-test-b")
    token=user(b,"search",item,query="문서")["records"][0]["token"]
    assert calls[-1].headers["authorization"]=="Bearer user-test-b"
    assert user(b,"list",tokens=[token])["valid"]==[token]
    user(a,"search",item,query="문서",status=403)
    site.models[0].replies = ["원문 대조 [S1]"]
    turn = say(b, _thread(b), "luna", "자료를 설명해 줘", connector=token)
    assert "user-test-b" not in str(site.models[0].inputs)
    citation = LUNA+"/turns/"+turn+"/references/1"
    assert b.get(citation).json()["excerpt"] == "preview-only"
    user(b,"disconnect",item)
    user(b,"credential",item,secret="user-test-new")
    assert not b.get(citation).is_success
    assert not user(b,"list",tokens=[token])["valid"]
    user(b,"read",item,token=token,status=409)
    post(a,"revokeLogins",item)
    user(b,"search",item,query="문서",status=403)
    user(b,"credential",item,secret="expired")
    with b.web.db() as db:
        db.execute("UPDATE galpi_connector_logins SET expires=0")
    user(b,"search",item,query="문서",status=403)
    user(b,"credential",item,secret="invalid-test")
    b.web.connectors.transport=lambda url:httpx.MockTransport(lambda req:httpx.Response(401))
    user(b,"search",item,query="문서",status=401)
    assert not user(b,"list")["items"][0]["credentialExpires"]
    assert not post(a,"list")["items"][0]["error"]


def test_restore_holds_access_preserves_work_blocks_and_roles(four, tmp_path, monkeypatch):
    a,b,c,root=four
    app=app_upload(a,"create").json()
    publish(a,find(a,app["id"]))
    work=save(b,_install(b,app)["run"])
    delegate(root,b)
    market(root,"block",market(root,ops=True)["editions"][0],ops=True,reason="점검")
    with restored_store(a.web.work.state.store.root,tmp_path,monkeypatch) as store, store.db() as db:
        assert db.execute("SELECT 1 FROM settings WHERE name='market.recovery' AND value='1'").fetchone()
        assert db.execute("SELECT revision FROM galpi_plugin_work").fetchone()[0]==work["revision"]
        assert db.execute("SELECT active FROM galpi_market_blocks").fetchone()[0]
        assert db.execute("SELECT duty FROM galpi_market_delegates").fetchone()[0]=="reviewer"
        assert not db.execute("SELECT 1 FROM settings WHERE name LIKE 'work.account-session.%'").fetchone()


def test_retiring_owner_must_resolve_pending_review_before_handover(four):
    maker, successor, _, root = four
    first = act(maker, "save", **SKILL).json()
    key = first["key"]
    publish(maker, find(maker, key))
    market(root, "approval", approval=True, ops=True)
    act(maker, "save", **pin(first), **dict(SKILL, prompt="미승인 지침")).raise_for_status()
    publish(maker, find(maker, key))
    waiting = find(root, key, ops=True)
    preview = market(root, "inspect", waiting, ops=True)
    with pytest.raises(psycopg.errors.ForeignKeyViolation, match="market_handover_or_stop_required"):
        with maker.web.db() as db:
            db.execute("DELETE FROM galpi_accounts WHERE workspace=?", (account(maker),))
    transfer(root, successor, key, status=409)
    transfer(root, successor, key, replaceReview=first["sha256"])
    market(root, "approve", waiting, ops=True, reviewToken=preview["reviewToken"], status=409)
    assert act(successor, "get", key=key).json()["prompt"] == SKILL["prompt"]
    assert "미승인 지침" not in str(market(root, ops=True))


def test_account_suspension_clears_delegation_and_invalidates_personal_login(browsers, monkeypatch, settings, remote):
    from tests.galpi.test_email_login import BASE, enable, verify as confirm_email

    root, member = browsers(), browsers()
    mailer = enable(root)
    for client, email in ((root, EMAIL), (member, SECOND)):
        args = confirm_email(client, email, mailer)
        client.post(BASE+"complete", json=dict(args, name="담당자", code=client.invite)).raise_for_status()
        client.headers["X-Galpi-Workspace"] = client.get(SESSION).json()["workspace"]
    monkeypatch.setenv("GALPI_OPS_ADMINS", account(root))
    settings(dict(ENTRY, personal=True, auto_enable=True, test_query="시험"))
    restart(root)
    root.web.connectors.organizations.update({account(root): ORG, account(member): ORG})
    delegate(root, member, "manager")
    item, = user(member, "list")["items"]
    user(member, "credential", item, secret="member-test")
    uid = account(member)
    for enabled in (True, False):
        response = root.post(BASE+"manage", json=dict(action="suspend", id=uid, enabled=enabled))
        assert response.status_code == 200
    with root.web.db() as db:
        assert not db.execute("SELECT 1 FROM galpi_market_delegates WHERE account=?", (uid,)).fetchone()
        assert db.execute("SELECT expires FROM galpi_connector_logins WHERE account=?", (uid,)).fetchone()[0] == 0
    assert member.get(ADMIN).status_code == 403


def test_operations_and_history_pages_belong_to_root_only(four):
    from galpi.tool_market_store import log_event
    a,b,c,root=four
    delegate(root,b)
    with root.web.db() as db:
        for i in range(202):
            log_event(db,account(root),"점검","policy","site",i,"정책")
    page=market(root,ops=True)
    assert len(page["history"])==200 and "storageStats" in page
    query=dict(offset=200,until=page["historyUntil"])
    with root.web.db() as db:
        log_event(db,account(root),"추가","policy","site",203,"정책")
    earlier=market(root,"history",ops=True,**query)["history"]
    assert len(earlier)>=2
    assert not {r["id"] for r in page["history"]}&{r["id"] for r in earlier}
    assert "storageStats" not in market(b,ops=True)
    market(b,"history",ops=True,status=403,**query)


def test_sensitive_moderation_notes_are_rejected_before_recording(four):
    a,b,c,root=four
    for field in ["synthetic@example.invalid","계좌번호 1234-5678-90"]:
        result=root.post(ADMIN,json=dict(action="market.approval",approval=True,reason=field))
        assert result.status_code==400 and field not in result.text
        assert field not in str(market(root,ops=True)["history"])


def test_sheet_policy_uses_stricter_current_scope(four):
    a,b,c,root=four
    app=app_upload(a,"create",permissions=["sheet.read"]).json()
    run=command(a,app,"run").json()["run"]
    def mode():
        return command(a,app,"authorize",run=run,method="sheet.read",policy=True).json()["sheet"]
    assert mode()=="basic"
    market(root,"policy",ops=True,org="",skill="open",plugin="open",sheet="warn",reason="공통",policyRevision=0)
    assert mode()=="warn"
    market(root,"policy",ops=True,org=ORG,skill="open",plugin="open",sheet="block",reason="기관",policyRevision=1)
    assert mode()=="block"
    market(root,"policy",ops=True,org=ORG,skill="open",plugin="open",reason="유지",policyRevision=2)
    assert mode()=="block"


def test_large_market_account_isolated_paging_and_history(four):
    from time import monotonic
    from galpi.tool_market_store import log_event
    a,b,c,root=four
    with root.web.db() as db:
        db.executemany("""INSERT INTO galpi_writing_skills
            (id,owner,title,description,prompt,audience,team,pin,cost,updated)
            VALUES(?,?,?,'월간','검수 전 원문','private','','test',1,1)""",
            [(f"personal-scale-{i}","@account-"+account(a),f"대장 점검 {i:04}") for i in range(1000)])
        for i in range(1000):
            log_event(db,account(root),"검증","policy","site",i,"정책")
    start=monotonic()
    view=dict(term="대장 점검",type="skill",owned=True,field="기타")
    page=market(a,view=view)
    assert page["total"]==1000 and len(page["items"])==36 and "검수 전 원문" not in str(page)
    assert not market(c,view=view)["items"]
    dashboard=market(root,ops=True)
    assert len(dashboard["history"])==200 and "검수 전 원문" not in str(dashboard)
    print("1,000개 도구와 이력에서 본인, 타기관 및 관리자 조회",round(monotonic()-start,3))
