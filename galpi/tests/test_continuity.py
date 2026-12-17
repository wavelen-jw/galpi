"""Reference numbers belong to the old answer. A reply edge is not automatic acceptance."""
import pytest

from astra_agent.tests.test_context import POLICY, prior, read, store
from chatnext.store import dump
from galpi.tests.test_library import view, file, search, narrower, linked, memo

POL = POLICY.replace("history=0", "history=1")


def past(st, key="T1", **kw):
    return prior(st, key, **(dict(provider=POL) | kw))


def editions(st):
    a = file(st, "plans.txt", "old index\noriginal source")
    b = file(st, "plans.txt", "new index\nrevised source")
    refs = view(st)
    refs.tool("read", dict(source=a, start=2, count=1), dense=False)
    past(st, question="usermark [S1]", answer="draftmark [S1]", refs=dump(refs.refs))
    ev = view(st, history=True)
    assert read(ev, b)[0]["ref"] == "S1"
    return a,b,ev


def test_cited_version_is_local_to_the_visible_prior_answer(store):
    a,b,ev = editions(store)
    answer = read(ev,"T1")
    target = dict(old_number=1, source=a, edition=1, start=2)
    raw = answer["previous_citations"]
    assert raw == dict(local_to="T1", read_for_current_ref=[target], unmapped=0)
    assert "original source" not in dump(answer)
    assert read(ev, "S1")[0]["source"] == b
    assert all(r['source']!=a for r in ev.refs)
    assert read(ev,"T1@answer")["previous_citations"] == raw
    assert read(ev,answer["answer_ref"])["previous_citations"] == raw
    assert read(ev,answer["ref"])["previous_citations"] == raw
    result = search(ev,"draftmark")["results"]["conversations"]["hits"]
    row = next(h for h in result if h["role"]=="assistant")
    assert row["previous_citations"] == raw
    assert read(ev,row["range_source"])["previous_citations"] == raw
    assert read(ev,row["ref"])["previous_citations"] == raw
    assert linked(ev,"T1")["anchor"]["assistant"]["previous_citations"] == raw
    assert not any(r["source"]==a for r in ev.refs)
    hit,=ev.tool("read", dict(source=target["source"],start=target["start"],count=1),dense=False)
    assert hit["body"]=="original source" and hit["ref"]!="S1" and hit["edition"]==1


def test_no_cross_side_or_excerpt_expansion(store):
    a,_,ev=editions(store)
    full=read(ev,"T1")
    for key in ("T1@answer:0-9", "T1@question", full["question_ref"]):
        one=read(ev,key)
        assert a not in dump(one) and "previous_citations" not in one
    hit=next(h for h in narrower(ev,"conversations","usermark") if h["role"]=="user")
    assert "previous_citations" not in hit


@pytest.mark.parametrize("which", ("closed","foreign","mismatch","duplicate","invalid","malformed","group","missing"))
def test_never_recover_by_title_or_other_visible_edition(store,which):
    a,b,ev=editions(store)
    with store.db() as db:
        if which=="closed":
            db.execute("update sources set approved=0 where id=?",(a,))
        if which=="foreign":
            db.execute("update sources set owner='other' where id=?",(a,))
        if which=="mismatch":
            db.execute("update sources set name='changed.txt' where id=?",(a,))
        if which=="duplicate":
            db.execute("update blocks set loc='line 2' where source=?",(a,))
        if which in ("invalid","malformed"):
            db.execute("update turns set refs=? where id='T1'", ('[{}]' if which=='invalid' else 'not json',))
        if which=="group":
            db.execute("update turns set answer='draftmark [S1, S2]' where id='T1'")
        if which=="missing":
            db.execute("delete from sources where id=?",(a,))
    for data in (read(ev,"T1"),linked(ev,"T1"),narrower(ev,"conversations","draftmark")):
        assert a not in dump(data) and b not in dump(data)
    assert read(ev,"S1")[0]["source"]==b


@pytest.mark.parametrize("which", ("off","different-scope","other-provider","withheld","deleted","epoch","policy"))
def test_redacted_answer_never_recovers_old_pointers(store,which):
    a,b,ev=editions(store)
    with store.db() as db:
        if which=="off":
            ev=view(store,history=False)
        if which=="different-scope":
            db.execute("update turns set workspace='other'")
        if which=="other-provider":
            db.execute("update turns set provider='foreign/model/history=1/web=0'")
        if which=="withheld":
            db.execute("insert into withheld values('self','T1')")
        if which=="deleted":
            db.execute("delete from turns")
        if which=="epoch":
            db.execute("update turns set epoch=0")
        if which=="policy":
            db.execute("update turns set provider=?",(POLICY,))
    if which in ("epoch","policy"):
        assert a not in dump(read(ev,"T1"))
        assert a not in dump(linked(ev,"T1"))
    else:
        with pytest.raises(PermissionError):
            read(ev,"T1")
    with pytest.raises(PermissionError):
        read(ev,"T1@answer")


def line(st):
    for i in range(1,8):
        past(st,"T"+str(i),parent=None if i==1 else "T"+str(i-1),created=500-i,
             question="startphrase" if i==1 else "change"+str(i), answer="suggestion"+str(i))
    memo(st,"startphrase")
    with st.db() as db:
        db.execute("insert into items values('T3',1,'correction','{}')")


def test_only_approved_visible_origin_and_ordered_edges(store):
    line(store)
    ev=view(store,history=True)
    first=read(ev,"T1")
    path=first["later_turns"]
    assert [i['source']for i in path]==['T2','T3','T4','T5']
    assert [i['source']for i in path if i.get("user_marked_correction")]==['T3']
    assert [i['source']for i in read(ev,"T5")["later_turns"]]==['T6','T7']
    assert "change2" not in dump(first) and "suggestion2" not in dump(first)
    assert "later_turns" not in read(ev,"T1@question")
    hit=narrower(ev,"conversations","startphrase","T1")[0]
    assert "later_turns" not in hit
    assert read(ev,"T3@question")["body"]=="change3"
    for item in (read(ev,"M1"),linked(ev,"M1")["anchor"],narrower(ev,"memory","startphrase")[0]):
        assert item["origin_turn"]=="T1" and item["user_confirmed"] and item["later_turns"]==path
    assert read(ev,read(ev,"M1")["ref"])["later_turns"]==path
    assert not any(r["source"]in("T2","T4","T7")for r in ev.refs)
    assert "later_turns" not in read(ev,"T7")
    assert linked(ev,"T3")["anchor"]["user_marked_correction"] is True


def test_forks_stop_without_a_selected_path(store):
    line(store)
    past(store,"Tother",parent="T2",question="duplicate")
    off=view(store,history=True)
    assert [r["source"]for r in read(off,"T1")["later_turns"]]==["T2"]
    assert "later_turns" not in read(off,"T2")
    on=view(store,history=True,head="T4")
    assert [r["source"]for r in read(on,"T1")["later_turns"]]==["T2","T3","T4"]
    assert "later_turns" not in read(on,"T4")
    assert "Tother" not in dump(read(on,"M1"))


@pytest.mark.parametrize("change",("withdrawn","workspace","owner","provider","status"))
def test_stop_at_inaccessible_intermediate_turn(store,change):
    line(store)
    ev=view(store,history=True)
    with store.db() as db:
        if change=="withdrawn":
            db.execute("insert into withheld values('self','T3')")
        else:
            db.execute(f"update turns set {change}='other' where id='T3'")
    assert [a['source']for a in read(ev,"T1")["later_turns"]]==["T2"]
    assert "T3" not in dump(read(ev,"M1"))


def test_memory_is_not_permission_to_follow_history(store):
    line(store)
    hidden=view(store,history=False)
    for x in (read(hidden,"M1"),narrower(hidden,"memory","startphrase")[0],linked(hidden,"M1")):
        assert "T1" not in dump(x) and "later_turns" not in x
    ev=view(store,history=True)
    with store.db() as db:
        db.execute("insert into withheld values('self','T1')")
    assert read(ev,"M1")["source"] is None
    assert "origin_turn" not in read(ev,"M1")
    ref=read(ev,"M1")["ref"]
    with store.db() as db:db.execute("update memories set active=0")
    for key in ("M1",ref):
        with pytest.raises(PermissionError):
            read(ev,key)


def test_ordinary_question_and_no_history_do_not_gain_any_records(store):
    line(store)
    e=view(store,history=False,personal=False)
    assert search(e,"startphrase")["results"]=={} and not e.refs
