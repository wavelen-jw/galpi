"""Retrying a rejected copy never authorizes a write. Use the existing isolated chat fixture."""
import json
from copy import deepcopy
from hashlib import sha256

import pytest

from astra_agent.tests.test_app import send
from chatnext.store import dump
from galpi.onedit.assets import Config
from galpi.onedit.form_skill import read_plan
from galpi.onedit.forms import Scan
from galpi.tests.test_forms import SCOPE, REQUEST, active, pages, prepared, propose, scan
from galpi.tests.test_onedit import api, isolated, post


def review(c, req, p):
    return post(c, 'review', **req, kind='form', preview=p)


def test_after_failure_reject_old_proof_keep_other_rows(api, monkeypatch):
    c = api
    req, gate, turn, draft = prepared(c, monkeypatch)
    old = propose(req, gate, draft)
    decline = dict(req, turn=turn, scanId=old['scanId'], keepDraft=True)
    for mismatch in (dict(turn='other'), dict(scanId='other'), dict(keepDraft=1)):
        assert not post(c,'form-cancel',**(decline | mismatch)).is_success
    assert c.post('/api/onedit/form-cancel',headers={'Authorization':c.other},json=decline).status_code==403
    post(c,'form-cancel',**decline).raise_for_status()
    assert not review(c,req,old).is_success
    assert not post(c,'form-cancel',**decline).is_success
    vals = [dict(ref='F3',value='세종시')]
    fresh = post(c,'form-plan',**req,turn=turn,values=vals).json()
    assert fresh['items']==draft['items'] and len(fresh['request']['edits'])==1
    latest = propose(req,gate,fresh)
    first = review(c,req,latest).json()
    assert not post(c,'form-cancel',**decline).is_success
    # Changing the destination invalidates the grant even before the next copy succeeds.
    vals[0]['to']='F1'
    moved = post(c,'form-plan',**req,turn=turn,values=vals).json()
    assert moved['request']['edits'][0]['targetId']=='area_x'
    assert not post(c,'approve',**req,**first,confirmed=True).is_success
    assert not review(c,req,latest).is_success
    p = propose(req,gate,moved)
    grant = review(c,req,p).json()
    assert not post(c,'approve',**req,**grant,confirmed=False).is_success
    assert post(c,'approve',**req,**grant,confirmed=True).json()['digest']==p['previewDigest']
    assert not post(c,'approve',**req,**grant,confirmed=True).is_success


def test_empty_proposal_has_no_grant(api, monkeypatch):
    req, gate = active(api,monkeypatch)
    ctx = scan(api,req,gate)
    api.model.replies = [dump(dict(items=[], checks=[dict(ref='F3',reason='일정 미확인')]))]
    turn = send(api,api.chat,REQUEST,onedit=ctx)
    draft = post(api,'form-plan',**req,turn=turn,values=None).json()
    assert draft['request'] is None and not draft['items'] and not draft['choices']
    assert draft['holds'][0]['category']=='check'
    assert not post(api,'form-plan',**req,turn=turn,values=[dict(ref='F3',value='임의 기입')]).is_success
    assert not gate('previewFormEdits',binding=req['binding'])
    post(api,'form-cancel',**req,scanId=draft['scanId']).raise_for_status()
    assert not post(api,'form-plan',**req,turn=turn,values=None).is_success


def test_mixed_holds_are_not_edits():
    a,b=pages({})
    table=a['blocks'][1]
    valid=b['blocks'][0]['cells'][0]
    blocked=dict(table['cells'][0],editable=False,reason='MULTI_PARAGRAPH',targetId=None)
    x=Scan({},SCOPE)
    x.targets={'F1':(table,valid),'F2':(table,blocked),'F3':(table,dict(valid,text='종전')),
               'F4':(table,valid),'F5':(table,valid)}
    items=[dict(ref='F1',value='세종',evidence=['Q']),dict(ref='F2',value='쓰지 않음',evidence=['Q']),
           dict(ref='F3',value='종전',evidence=['Q']),dict(ref='F4',value='보류',evidence=['S10']),
           dict(ref='F5',value='2',evidence=['Q'],calculation='1+3')]
    d=read_plan(x,dump(dict(items=items,checks=[])),[])
    assert [i['ref'] for i in d['items']]==['F1']
    assert [i['category'] for i in d['holds']]==['unsupported','unchanged','evidence','calculation']
    assert '서식 작성안 1건 · 확인 필요 3건 · 변경 없음 1건' in d['summary']
    assert d['summary'].count('- 확인 필요 · ')==3
    assert '쓰지 않음' not in dump(d)


def layout_preview(c, req, gate, turn):
    r=post(c,'form-plan',**req,layoutReview=True,turn=turn,values=None).json()
    assert r['request']['layoutReview'] is True and not r['request'].get('showPreview')
    p=propose(req,gate,r)
    a=dict(page=1,lastPage=1,x=-3,y=20,width=700,height=210)
    b=dict(a,height=480)
    p['layout'].update(tables=[dict(targetId='area_y',before=a,after=b,cell=dict(before=a,after=b))])
    return p


def signed(p, req):
    binding=req['binding']
    layout=p['layout']
    v=['form-fill-v1',req['sessionId'],p['proposalId'],p['scanId'],
       [binding[k] for k in ('documentId','documentInstanceId','workingCopyId','mutationRevision','hostVersion')],
       [[x[k] for k in ('targetId','op','sourceSha256','formatDigest','before','after')] for x in p['changes']],
       [layout[k] for k in ('beforePages','afterPages','status','warnings','tables')],p['expiresAt']]
    p['previewDigest']=sha256(json.dumps(v,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
    return p


def test_optional_layout_contract(api, monkeypatch):
    req,gate,turn,_=prepared(api,monkeypatch)
    assert not post(api,'form-plan',**req,layoutReview=True,turn=turn,values=None).is_success
    monkeypatch.setattr(Config,'supports_layout_review',lambda *_:True)
    req,gate,turn,_=prepared(api,monkeypatch)
    assert not post(api,'form-plan',**req,layoutReview='yes',turn=turn,values=None).is_success
    for name in ('digest','order','duplicate','missing','unknown','other','paragraph','bad_box','page','extra','valid'):
        p=deepcopy(layout_preview(api, req, gate, turn))
        tables=p['layout']['tables']
        box=deepcopy(tables[0]['cell']['before'])
        tables[0]['cell']['before']=box
        if name=='duplicate':tables.append(tables[0])
        if name=='missing':tables.clear()
        if name=='unknown':tables[0]['targetId']='not-here'
        if name=='paragraph':tables[0]['targetId']='area_x'
        if name=='other':tables[0]['targetId']='label'
        if name=='bad_box':box['x']=True
        if name=='page':box['lastPage']=3
        if name=='extra':box['extra']=1
        signed(p,req)
        if name=='digest':box['width']+=1
        if name=='order':p['layout']['warnings'].append('TABLE_REFLOW')
        result=review(api,req,p)
        assert result.is_success==(name=='valid'), (name,result.status_code)
    assert post(api,'approve',**req,**result.json(),confirmed=True).json()['digest']==p['previewDigest']
