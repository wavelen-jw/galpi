"""Context is supplementary and subordinate to source and range grants."""
import json
import pytest
from tests.core.test_context import store, read
from galpi.backend.runtime import limits
from galpi.backend.store import dump
from tests.galpi.test_library import view, file, search, narrower
from tests.galpi.test_projection import hits

def test_same_edition_section_and_exact_read(store):
    a = file(store, 'budget.md', '# Sep\nOpen\nuniqueclue\nTotal 12\n# Oct\nforeign section')
    file(store, 'budget.md', 'second release\nreplacement')
    file(store, 'other.md', 'uniqueclue\nDENIED', False)
    file(store, 'elsewhere.md', 'uniqueclue\nOTHER', True, 'other')
    ev = view(store)
    hits_seen = search(ev, 'uniqueclue')['results']['documents']['hits']
    hit, = hits_seen
    assert hit['ref']=='S1' and hit['n']==3
    assert [p['n'] for p in hit['same_section']]==[1,2,4]
    for part in hit['same_section']:
        assert part['edition']==1 and part['source']==a
        assert read(ev,part['ref'])[0]==part
    assert not any(x in dump(hit) for x in ('replacement','DENIED','OTHER','foreign section'))
    assert 'same_section' not in read(ev,hit['ref'])[0]
    section = narrower(view(store),'documents','uniqueclue',a+'@1')
    assert 'same_section' not in dump(section)
    with store.db() as db:db.execute("update sources set approved=0 where id=?",(a,))
    with pytest.raises(PermissionError):read(ev,part['ref'])
    assert a not in dump(search(ev,'uniqueclue'))

def test_same_cell_on_same_table_only(store):
    s = file(store,'grid.txt','wrong column\nfoundhere\nright footnote\ndifferent table')
    with store.db() as db:
        for n,table,col in [(1,1,0),(2,1,1),(3,1,1),(4,2,1)]:
            meta=dict(cell=dict(row='2',col=str(col),rowSpan='1',colSpan='2',table=table))
            db.execute('update blocks set structure=? where source=? and n=?',(dump(meta),s,n))
    ev=view(store)
    h,=hits(ev,s,'foundhere')
    r,=h['same_section']
    assert r['n']==3 and r['body']=='right footnote' and r['cell']==h['cell']
    assert 'wrong column' not in dump(h) and 'different table' not in dump(h)
    assert read(ev,r['ref'])[0]==r

def test_no_truncation_no_duplicate_addresses(store):
    sid=file(store,'list.txt','sharedname\n'+'가'*2300+'\nsharedname\nfootnote\nsharedname')
    ev=view(store)
    result=search(ev,'sharedname')
    assert limits(result)<=78000
    rows=result['results']['documents']['hits']
    ext=[p for r in rows for p in r.get('same_section',[])]
    assert [b['n']for b in ext]==[4]
    assert len(ev.refs)==4 and all(x['source']==sid for x in ev.refs)
    assert 'same_section' not in dump(search(ev,'sharedname'))
    assert all('preview'not in b for b in ext)

def test_revocation_and_cancellation_do_not_publish_new_references(store):
    file(store,'archive.txt','onlyclue\nfollowing line')
    ev=view(store)
    with store.db() as db:db.execute("update users set epoch=2 where id='self'")
    with pytest.raises(PermissionError): search(ev,'onlyclue')
    assert not ev.refs
    ev=view(store, epoch=2)
    def cancel():raise TimeoutError
    with pytest.raises(TimeoutError):ev.tool("search",{'query':'onlyclue'},dense=False,check=cancel)
    assert not ev.refs
