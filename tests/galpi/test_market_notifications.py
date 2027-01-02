"""Lifecycle notices never transfer private reasons or grant access."""
from pathlib import Path

from tests.galpi.test_accounts import browsers
from tests.galpi.test_personal_skills import act, pin
from tests.galpi.test_plugin_bridge import command
from tests.galpi.test_plugin_emergency import edition
from tests.galpi.test_plugin_versions import publish as release
from tests.galpi.test_plugins import upload
from tests.galpi.test_tool_market import SKILL, OTHER, find, four, market, publish
from tests.galpi.test_website import site


def test_creator_feedback_stays_private_and_marks_are_bound_to_the_viewer(four):
    a, b, other, admin = four
    market(admin, "approval", approval=True, ops=True)
    skill = act(a, "save", **SKILL).json()
    key = skill["key"]
    publish(a, find(a,key))
    target = find(admin,key,ops=True)
    market(admin,"reject",target,ops=True,reason="관리자 원문",feedback="  ",status=400)
    market(admin,"reject",target,ops=True,feedback="X"*501,status=400)
    assert find(admin,key,ops=True)["status"] == "pending"
    feedback = "수치를 지침에서 제외하세요."
    market(admin,"reject",target,ops=True,reason="관리자 원문",feedback=feedback)
    me = market(a)
    assert me["unread"] == 1 and "관리자 원문" not in str(me)
    assert market(a, inboxOnly=True) == {"notifications": me["notifications"], "unread": 1}
    notice, = me["notifications"]
    assert notice["message"] == find(a,key)["feedback"] == feedback
    assert notice["version"] == skill["sha256"] and not notice["read"]
    assert market(admin,ops=True)["history"][0]["feedback"] == feedback
    market(b,"read",notification=notice["id"],status=404)
    assert market(a)["unread"] == 1
    market(a,"read",notification=notice["id"])
    assert market(a)["notifications"][0]["read"]
    publish(a,find(a,key))
    assert not find(a,key)["feedback"]
    market(admin,"approve",find(admin,key,ops=True),ops=True,feedback="확인 완료",reason="내부 검수")
    assert market(a)["unread"] == 1 and "내부 검수" not in str(market(a))
    assert market(a,"read")["unread"] == 0
    assert market(a)["unread"] == 0
    for c in b, other:
        inbox = market(c)
        assert not inbox["notifications"] and feedback not in str(inbox) and "확인 완료" not in str(inbox)
    assert act(b,"add",**pin(skill),added=True).is_success
    changed = act(a,"save",**pin(skill),**{**SKILL,"title":"새로운 지침"}).json()
    publish(a,find(a,key))
    assert not market(b)["notifications"]
    market(admin,"approve",find(admin,key,ops=True),ops=True)
    updated, = market(b)["notifications"]
    assert updated["action"] == "업데이트" and updated["version"] == changed["sha256"]
    market(b,"read",notification=updated["id"])
    assert market(b)["unread"] == 0
    assert act(b,"add",**pin(changed),added=True).is_success
    assert not market(b)["notifications"]
    market(admin,"stop",find(admin,key,ops=True),ops=True,reason="관리자 메모")
    assert market(a)["notifications"][0]["action"] == "게시 중지"
    assert "관리자 메모" not in str(market(a))


def test_version_offers_and_holds_bound_to_current_authorization(four):
    a, b, direct, admin = four
    v1 = upload(a,"create").json()
    key = v1["id"]
    publish(a,find(a,key))
    assert command(a,v1,"share",users=[],orgs=[OTHER]).is_success
    for c in b,direct:
        assert command(c,v1,"add",permissions=[]).is_success
    market(admin,"approval",ops=True,approval=True)
    v2 = release(a,v1,confirm="true").json()
    publish(a,find(a,key))
    assert not market(b)["notifications"]
    assert command(b,v2,"compatibility").status_code == 403
    offer, = market(direct)["notifications"]
    assert offer["version"] == "2" and offer["action"] == "업데이트"
    market(direct,"read",notification=offer["id"])
    assert market(direct)["unread"] == 0
    market(admin,"approve",find(admin,key,ops=True),ops=True)
    assert market(b)["unread"] == 1 and market(direct)["unread"] == 0
    market(admin,"block",edition(admin,v1),ops=True,reason="숨긴 사유")
    for c in b,direct:
        inbox = market(c)
        assert "숨긴 사유" not in str(inbox)
        assert any(x["action"] == "긴급 차단" for x in inbox["notifications"])
        assert command(c,v1,"compatibility").status_code == 403
    market(admin,"unblock",edition(admin,v1),ops=True,reason="종결")
    assert market(b)["notifications"][0]["action"] == "차단 해제"
    assert command(a,v2,"share",users=[],orgs=[]).is_success
    assert not market(direct)["notifications"] and command(direct,v2,"compatibility").status_code == 403


def test_static_scope_and_advisories_do_not_create_grants_or_launch_counts(four):
    a, b, *_ = four
    body = (Path(__file__).resolve().parents[2]/"docs/examples/budget.html").read_bytes()
    assert upload(a,"preview",body=body).json()["restoreScope"] == "results"
    assert upload(a,"preview").json()["restoreScope"] == "inputs"
    app = upload(a,"create",body=body+b'<script src="https://example.invalid/script.js"></script>').json()
    assert command(b,app,"compatibility").status_code == 403
    publish(a,find(a,app["id"]))
    info = command(b,app,"compatibility").json()
    assert info["restoreScope"] == "results" and "external" in str(info["issues"])
    assert "example.invalid" not in str(info) and "run" not in info
    assert not find(b,app["id"])["installed"] and not find(a,app["id"])["uses"]
