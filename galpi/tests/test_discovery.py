"""Navigation is separate from citation evidence and never relaxes a selected source."""
import pytest
from astra_agent.tests.test_context import store,read
from chatnext.store import dump
from galpi.tests.test_library import view, file, search, narrower, linked
from galpi.tests.test_projection import hits


def test_other_files_are_addresses_not_published_evidence(store):
    a=file(store,'guide.txt','\n'.join('Sable palette open '+str(i) for i in range(20)))
    b=file(store,'Sable errata.txt','The correct date is pending.')
    blocked=file(store,'Sable-closed.txt','FORBIDDEN',False)
    private=file(store,'Sable-owned.txt','FOREIGN',True,'other')
    ev=view(store)
    docs=search(ev,'Sable palette')['results']['documents']
    assert docs['other_sources']==[dict(title='Sable errata.txt',edition=1,source=b,match='filename')]
    assert [x['source']for x in docs['hits']]==[a]*6
    assert [h['n'] for h in docs['hits']]==[h['n']for h in hits(view(store),a,'Sable palette')][:6]
    assert len(ev.refs)==6 and all(r['source']==a for r in ev.refs)
    assert all(v not in dump(docs) for v in (private,blocked,'FORBIDDEN','FOREIGN','The correct date is pending.'))
    assert 'pending' in read(ev,b)[0]['body']
    assert b not in dump(narrower(ev,'documents','Sable',a))
    with store.db() as db:
        db.execute('update sources set approved=0 where id=?',(b,))
    assert b not in dump(search(ev,'Sable'))
    with pytest.raises(PermissionError):
        read(ev,b)


def test_filename_only_versions_not_conflated_or_selected(store):
    a=file(store,'Pine-초록안내.md','전시 철수는 일요일')
    b=file(store,'Pine-초록안내.md','월요일로 정정')
    e=view(store)
    d=search(e,'pine')['results']['documents']
    assert not d['hits'] and not e.refs
    assert {(r['source'],r['edition'])for r in d['other_sources']}=={(a,1),(b,2)}
    assert '일요일' in read(e,a)[0]['body'] and '월요일' in read(e,b)[0]['body']
    assert 'other_sources' not in search(e,'md')['results']['documents']
    assert 'other_sources' not in search(e,'a')['results']['documents']


@pytest.mark.parametrize('bad',['null','@4','S80',' ',None])
def test_empty_documents_scope_never_broadens(store,bad):
    sid=file(store,'scope.md','# 사과\n장소 안내')
    ev=view(store)
    handle=ev.cite(sid,'file','scope.md')
    assert narrower(ev,'documents','',handle)==narrower(ev,'outline','',sid)
    assert narrower(ev,'documents','',sid)['sections'][0]['source'].startswith(sid+'@')
    with pytest.raises((ValueError,PermissionError)):
        narrower(ev,'documents','',bad)
    ref=read(ev,sid)[0]['ref']
    with pytest.raises(PermissionError):
        narrower(ev,'documents','',ref)


def test_other_passage_points_to_first_exact_hidden_hit(store):
    first=file(store,'one.txt','\n'.join('third rock' for i in range(8)))
    second=file(store,'two.txt','third rock plus the long missing note on a separate sheet')
    e=view(store)
    many=search(e,'third rock')['results']['documents']
    row,=many['other_sources']
    assert row['match']=='passage' and row['block']==1 and row['source']==second
    assert all(a['source']==first for a in many['hits'])


def test_bounded_navigation_has_more_signal_and_no_extra_reader(store):
    for i in range(12):
        file(store,'초대장'+str(i)+'.txt','본문')
    data=search(view(store),'초대장')
    assert len(data['results']['documents']['other_sources'])==6 and data['more_in']==['documents']


def test_ignore_a_weaker_title_but_keep_other_versions_and_independent_clues(store):
    a=file(store,'River ferry.txt','River ferry route')
    b=file(store,'River ferry.txt','older data')
    c=file(store,'Inland ferry.txt','wrong service')
    d=file(store,'route index.txt','right service')
    ev=view(store)
    shown=[dict(title='River ferry.txt',source=a)]
    more,_=ev._other_documents('River ferry route',shown,shown,None)
    assert {r['source'] for r in more} == {b,d}
    more,_=ev._other_documents('River ferry route',shown+[dict(source=c,n=3,body='River ferry route')],shown,None)
    assert {r['source'] for r in more} == {b,c,d}
