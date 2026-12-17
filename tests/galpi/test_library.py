"""No sockets. Each fixture uses a private temporary store."""
from dataclasses import replace
import json

import pytest
from tests.core.test_context import DEST, POLICY, prior, read, store
from galpi.backend.materials import ingest
from galpi.backend.store import dump

from galpi import Record, invalidate
from galpi.records import WorkspaceRecords
from galpi.runtime import menu
from galpi.skills import registered
from galpi.sources import Library


def view(st, *skills, history=False, personal=True, head=None, epoch=1):
    ev = Library(st, "self", epoch, history, personal, DEST, head, "project", skills=registered(skills))
    ev.policy_id = f"{int(history)}/web=0"
    return ev


def linked(ev, source):
    return ev.tool("related", {"source": source}, dense=False)


def search(ev, text="가람도시"):
    return ev.tool("search", {"query": text}, dense=False)


def narrower(ev, col, q, source=None):
    return ev.tool("search_in", {"collection": col, "query": q, "source": source}, dense=False)


def file(st, name, text, allowed=True, owner="self"):
    key = ingest(st, owner, name, text.encode())
    if allowed:
        with st.db() as db:
            db.execute("update sources set approved=1 where id=?", (key,))
    return key


def memo(st, body, key="M1", source="T1", scope="project", state=(1,1)):
    with st.db() as db:
        db.execute("insert into memories values(?,?,?,?,?,?,?,?,?)",
                   (key, "self", body, scope, source, *state, 1234, "experience"))


def record(key, text, **overrides):
    return replace(Record(key, "self", "project", "가람도시 행사", "r2", text, 41414), **overrides)


def journal(name="events"):
    return WorkspaceRecords(
        name=name, description="Event register", owner="self", workspace="project",
        destination=DEST, records=[record("s1", "동관 안내"), record("s2", "최종 서관")],
        links={"s1": ["s2"]})


def test_discover_and_reopen_exact_authorities(store):
    old = file(store, "edition.md", "가람도시 행사. 초안 30명.")
    cur = file(store, "edition.md", "가람도시 행사. 변경 23명.")
    one = prior(store, "T1", question="가람도시 23명으로 정정함", answer="가람도시 50명으로 할까요?",
                attachments=dump([old]))
    two = prior(store, "T2", one, question="가람도시 서쪽으로 이동", attachments=dump([cur]))
    memo(store, "가람도시 간식 지원만 합니다.")
    ev = view(store, journal(), head=two)
    ev.current_files=(cur,)
    initial = ev.cite(cur, "file", "edition.md")
    result = search(ev)
    groups = result["results"]
    assert set(groups) == {"documents", "conversations", "memory", "events"}
    assert result["unavailable"] == []
    hits = [v for d in groups.values() for v in d["hits"]]
    assert groups["memory"]["hits"][0]["user_confirmed"] is True
    assert groups["memory"]["hits"][0]["scope"] == "project"
    docs = {h["source"]:h for h in groups["documents"]["hits"]}
    assert docs[old]["edition"] == 1 and docs[cur]["edition"] == 2
    assert docs[cur]["attached_now"] and not docs[old]["attached_now"]
    proposal = next(v for v in hits if v.get("role")=="assistant")
    assert proposal["on_current_branch"] and proposal["paired_question"]["role"]=="user"
    assert read(ev,proposal["paired_question"]["ref"])["body"]=="가람도시 23명으로 정정함"
    for hit in hits:
        ref = hit["ref"]
        item = read(ev, ref)
        if isinstance(item,list):
            item = item[0]
        assert item["ref"]==ref
        assert item["body"]==(hit.get("body") or hit["excerpt"])
    assert ev.refs[0]["source"]==cur and initial=="S1"
    assert [x["source"] for x in narrower(ev,"documents","가람도시",initial)["passages"]]==[cur]
    assert narrower(ev,"events","서관")[0]["body"]=="최종 서관"
    assert linked(ev,old)["links"][0]["source"]==cur
    assert any(c["source"]==one and c["relation"]=="attached_in" for c in linked(ev,old)["links"])
    assert linked(ev,"M1")["links"][0]["user"]["text"]=="가람도시 23명으로 정정함"
    assert {x["relation"] for x in linked(ev,one)["links"]}=={"reply","attachment","confirmed_from"}
    assert {x["relation"] for x in linked(ev,two)["links"]}=={"parent","attachment"}
    assert linked(ev,groups["events"]["hits"][0]["ref"])["links"][0]["body"]=="최종 서관"
    with pytest.raises(ValueError):
        linked(ev, docs[cur]["ref"])
    with pytest.raises(PermissionError):
        narrower(ev,"documents","가람도시",docs[old]["ref"])


def test_history_is_opt_in_and_same_visible_branch_only(store):
    parent = prior(store, "T1", question="가람도시 첫 계획", answer="최초 시안")
    head = prior(store, "T2", parent, question="가람도시 계획 수정", answer="수정 시안")
    sibling = prior(store, "T3", parent, question="가람도시 다른 분기", answer="완전히 다른 안")
    earlier = prior(store, "T4", question="가람도시 이전 대화", answer="독립 초안",
                    provider=POLICY.replace("history=0","history=1"))
    off = view(store,head=head)
    assert [h["source"] for h in linked(off,parent)["links"]]==[head]
    for key in (sibling,earlier):
        with pytest.raises(PermissionError):
            linked(off,key)
    on = view(store,history=True,head=head)
    hits = search(on)["results"]["conversations"]["hits"]
    assert {r["source"] for r in hits if not r["on_current_branch"]}=={sibling,earlier}
    assert "완전히 다른 안" not in dump(linked(on,parent))
    assert linked(on,earlier)["anchor"]["assistant"]["text"]=="독립 초안"
    assert "assistant" not in linked(on,sibling)["anchor"]
    assert not search(view(store))["results"]


@pytest.mark.parametrize("change", [
    {"workspace":"somewhere"}, {"owner":"other"}, {"provider":"foreign/org/key/history=1/web=0"},
    {"status":"failed"}, {"status":"running"}, {"status":"cancelled"}, {"status":"incomplete"},
    {"withhold":True},
])
def test_forbidden_turn_never_surfaces(store, change):
    parent = prior(store, "T1",question="가람도시 과제")
    opts=dict(change)
    withheld=opts.pop("withhold",False)
    hidden = prior(store, "T2", parent,question="가람도시 hidden",answer="가람도시 hidden",**opts)
    if withheld:
        with store.db() as db:
            db.execute("insert into withheld values('self',?)",(hidden,))
    ev=view(store,history=True,head=parent)
    assert "hidden" not in dump(search(ev))
    assert not linked(ev,parent)["links"]
    for action in (linked,read):
        with pytest.raises(PermissionError):
            action(ev,hidden)


def test_data_access_boundaries_and_withdrawal(store):
    secret = "가람도시 PRIVATE"
    file(store,"closed.txt",secret,False)
    foreign=file(store,"closed.txt",secret,True,"other")
    memo(store,secret,"M1",scope="second")
    memo(store,secret,"M2",state=(0,1))
    memo(store,secret,"M3",state=(1,0))
    memo(store,"가람도시 보이는 기록","M4",scope="global")
    ev=view(store,personal=False)
    assert not search(ev)["results"]
    for sid in (foreign,"M1","M2","M3","M4"):
        for action in (linked,read):
            with pytest.raises(PermissionError):
                action(ev,sid)
    ev=view(store,journal())
    rendered = search(ev)
    assert secret not in dump(rendered) and "보이는 기록" in dump(rendered)
    target=rendered["results"]["events"]["hits"][0]["ref"]
    invalidate(store,"self")
    for action in (linked,read):
        with pytest.raises(PermissionError):action(ev,target)
    with pytest.raises(PermissionError):search(ev)


@pytest.mark.parametrize("name",["Bad-name","events.3","x"*33,"documents","memory","outline","all","web"])
def test_plugin_names(name):
    with pytest.raises(ValueError):registered([journal(name)])


def test_skill_switching_and_visibility(store):
    first=journal()
    with pytest.raises(ValueError):registered([first,first])
    with pytest.raises(ValueError):registered([object()])
    ev=view(store,first,journal("calendar"))
    with store.db() as db:
        catalog=ev.collections(db)
    assert set(catalog)=={"events","calendar"}
    contract=menu(False,False,catalog)
    assert {t["name"] for t in contract}=={"search","search_in","read","related"}
    assert contract[0]["parameters"]["required"]==["query"]
    assert "events" not in dump(menu(True,True,catalog))
    hit=search(ev)["results"]["events"]["hits"][0]
    for variant in ({"owner":"other"},{"destination":"remote"},{"workspace":"different"}):
        assert not first.enabled(replace(ev.scope,**variant))
        assert first.read(replace(ev.scope,**variant),"s1") is None
    assert "events" not in search(view(store))["results"]
    with pytest.raises(PermissionError):read(view(store),hit["source"])
    with pytest.raises(PermissionError):read(ev,hit["source"][:-1])
    with pytest.raises(ValueError):narrower(ev,"events","가람도시","not_null")


def test_preview_exact_read_and_limited_references(store):
    msg = "나"*1300
    first=journal()
    first.search=lambda s,q:["s1","s1","blank","bad"]+[str(i) for i in range(15)]
    first.read=lambda s,k: (None if k=="blank" else record(k,msg,owner="other" if k=="bad" else "self"))
    ev=view(store,first)
    result=search(ev)
    assert result["more_in"]==["events"]
    results=result["results"]["events"]["hits"]
    assert len(results)==len(ev.refs)==6
    assert results[0]["preview"] and "body" not in results[0]
    assert read(ev,results[0]["ref"])["body"]==msg
    assert all(".bad." not in hit["source"] for hit in results)
    first.read=lambda s,k:record(k,"수정")
    with pytest.raises(PermissionError):read(ev,results[0]["source"])


def test_failing_reader_does_not_drop_valid_sources(store):
    file(store,"closed.txt","가람도시 학생 지원")
    first=journal()
    def unavailable(*_):
        raise OSError("internal-connector-diagnostic")
    first.search=unavailable
    result=search(view(store,first))
    assert result["unavailable"]==["events"] and "학생 지원" in dump(result)
    assert "diagnostic" not in dump(result)
    first.enabled=unavailable
    assert not search(view(store,first))["unavailable"]
    assert "events" not in dump(search(view(store,first)))


@pytest.mark.parametrize("key",[" ", "S150", "null", "T1@question:0-99999", "S0", "@", None])
def test_no_scope_broadening(store,key):
    prior(store,"T1",question="비공개")
    ev=view(store,history=True)
    with pytest.raises((ValueError,PermissionError)):read(ev,key)
    with pytest.raises((ValueError,PermissionError)):linked(ev,key)
    with pytest.raises((ValueError,PermissionError)):ev.tool("search",{"query":"x","source":key})
