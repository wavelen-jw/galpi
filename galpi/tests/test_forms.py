"""Synthetic wire tests for the chat host. The real editor runs separately in Chrome."""
from copy import deepcopy
import hashlib
import json

import pytest
from fastapi import HTTPException

from astra_agent.tests.test_app import send
from chatnext.store import digest, dump
from galpi.onedit.assets import Config
from galpi.onedit.forms import Scan, validate_grid, valid_text
from galpi.onedit.form_skill import checked_number, read_plan
from galpi.onedit.policy import FORM_SCOPE, SCOPES, ms
from galpi.tests.test_onedit import api, isolated, create, session, post, HOST

SCOPE=[dict(section=1,firstBlock=1,lastBlock=2)]
QUERY=dict(kind='form',scope=dict(sections=SCOPE),count=2)
REQUEST='확정된 장소와 도시를 적어 줘. “별관” ☕, 세종으로 결정했어.'
RESULT=dict(items=[dict(ref='F3',value='세종',evidence=['Q']),
                   dict(ref='F1',value='“별관” ☕',evidence=['Q'])],checks=[])
def hash_json(items):
    return hashlib.sha256(json.dumps(items,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()

def value(text,id):
    return dict(text=text,empty=text=='',sourceSha256=digest(text.encode()),
                format=dict(fontFamily='고딕',sizePt=10,bold=False,align='left',styleName=None,formatDigest='b'*64),
                editable=True,reason=None,targetId=id,page=1)

def pages(b):
    first=dict(kind='paragraph',section=1,block=1,**value('종전 "본관"','area_x'))
    table=dict(kind='table',section=1,block=2,tableId='table-x',rows=2,columns=2,page=1)
    meta=dict(binding=b,scanId='unique-scan',expiresAt=ms()+170000,sectionCount=1,
              blockCounts=[dict(section=1,count=2)])
    c1=dict(row=1,column=1,rowSpan=2,columnSpan=1,paragraphCount=1,**value('도시','label'))
    c2=dict(row=1,column=2,rowSpan=2,columnSpan=1,paragraphCount=1,**value('','area_y'))
    return (dict(meta,blocks=[first,dict(table,fragment='first',cells=[c1])],nextCursor='cursor-y'),
            dict(meta,blocks=[dict(table,fragment='last',cells=[c2])],nextCursor=None))

def active(c,monkeypatch):
    monkeypatch.setattr(Config,'supports_forms',lambda self,release:True)
    sid,gate,b=create(c,forms=True)
    return dict(binding=b,sessionId=sid),gate

def grant(c,req,gate,q):
    data=dict(req,method='listTargets',query=q)
    if 'scope' in q:
        assert post(c,'targets',**data).status_code!=200
        data['grant']=True
    post(c,'targets',**data).raise_for_status()
    assert not gate('listTargets',binding=req['binding'],targetRequest=dict(q,count=1))
    assert gate('listTargets',binding=req['binding'],targetRequest=q)
    assert not gate('listTargets',binding=req['binding'],targetRequest=q)

def scan(c,req,gate):
    a,b=pages(req['binding'])
    grant(c,req,gate,QUERY)
    assert not post(c,'form-window',**req,window=a).json()['complete']
    args=dict(kind='form',scanId=a['scanId'],cursor=a['nextCursor'],count=2)
    assert post(c,'targets',**req,method='listTargets',query=dict(args,cursor='wrong')).status_code==409
    grant(c,req,gate,args)
    assert post(c,'form-window',**req,window=b).json()['complete']
    return dict(req,scanId=a['scanId'],transfer=True,mode='form')

def prepared(c,monkeypatch):
    req,gate=active(c,monkeypatch)
    c.model.replies=[dump(RESULT)]
    ctx=scan(c,req,gate)
    turn=send(c,c.chat,REQUEST,onedit=ctx)
    r=post(c,'form-plan',**req,turn=turn,values=None)
    r.raise_for_status()
    return req,gate,turn,r.json()

def propose(req,gate,r):
    b=req['binding']
    query=r['request']
    edits=query['edits']
    auth=dict(scanId=query['scanId'],editsDigest=hash_json([
        [e['targetId'],e['op'],e['sourceSha256'],e['formatDigest'],e['replacement']] for e in edits]))
    assert not gate('previewFormEdits',binding=b,targetRequest=dict(auth,editsDigest='c'*64))
    assert gate('previewFormEdits',binding=b,targetRequest=auth)
    assert not gate('previewFormEdits',binding=b,targetRequest=auth)
    edits=sorted(edits,key=lambda e:e['targetId'])
    changes=[dict(targetId=e['targetId'],op=e['op'],sourceSha256=e['sourceSha256'],
                  formatDigest=e['formatDigest'],after=e['replacement'],
                  before='종전 "본관"' if e['targetId']=='area_x' else '') for e in edits]
    expiry=ms()+125000
    warnings=['줄 바꿈 "주의" 📄']
    vector=[FORM_SCOPE,req['sessionId'],'proposal',query['scanId'],
            [b['documentId'],b['documentInstanceId'],b['workingCopyId'],b['mutationRevision'],b['hostVersion']],
            [[c[k] for k in ['targetId','op','sourceSha256','formatDigest','before','after']] for c in changes],
            [2,3,'warning',warnings],expiry]
    return dict(proposalId='proposal',previewDigest=hash_json(vector),binding=b,
                scanId=query['scanId'],expiresAt=expiry,changes=changes,
                layout=dict(beforePages=2,afterPages=3,status='warning',warnings=warnings))

def test_legacy_and_opt_in(api,monkeypatch):
    monkeypatch.setattr(Config,'supports_forms',lambda self,release:False)
    g,_,gate=session(api,forms=True)
    assert g['permissions']==list(SCOPES)
    assert not gate('connect',permissions=list(SCOPES)+[FORM_SCOPE])
    sid,gate,b=create(api)
    r=post(api,'targets',sessionId=sid,binding=b,method='listTargets',query=QUERY,grant=True)
    assert r.status_code==403
    assert not gate('previewFormEdits',binding=b)
    monkeypatch.setattr(Config,'supports_forms',lambda self,release:True)
    assert session(api)[0]['permissions']==list(SCOPES)

def test_scan_is_not_a_single_target_window(api,monkeypatch):
    c=api
    req,gate=active(c,monkeypatch)
    scan(c,req,gate)
    # Single-selection grants must come from their own body/cell page.
    assert post(c,'targets',**req,method='pinTarget',query=dict(id='area_y')).status_code==403
    assert not gate('pinTarget',binding=req['binding'],targetRequest=dict(id='area_y'))
    query=dict(kind='body',start=1,count=1)
    post(c,'targets',**req,method='listTargets',query=query).raise_for_status()
    assert gate('listTargets',binding=req['binding'],targetRequest=query)
    assert post(c,'targets',**req,method='pinTarget',query=dict(id='ordinary')).is_success

def test_redaction_scope_and_malformed_metadata(api,monkeypatch):
    c=api
    req,gate=active(c,monkeypatch)
    for bad in ('protected_text','protected_hash','alias','paragraph_count','scope','none'):
        a,b=pages(req['binding'])
        cell=a['blocks'][1]['cells'][0]
        cell.update(reason='PROTECTED',text=None,editable=False,targetId=None,empty=None,format=None,sourceSha256=None)
        if bad=='protected_text':
            cell.update(text='비공개',empty=False,sourceSha256=digest('비공개'.encode()))
        elif bad=='protected_hash':cell['sourceSha256']='0'*64
        elif bad=='alias':b['blocks'][0]['cells'][0]['targetId']='area_x'
        elif bad=='paragraph_count':cell['paragraphCount']=False
        elif bad=='scope':a['blocks'][0]['section']=2
        grant(c,req,gate,QUERY)
        r=post(c,'form-window',**req,window=a)
        if r.is_success:
            grant(c,req,gate,dict(kind='form',scanId=a['scanId'],cursor='cursor-y',count=2))
            r=post(c,'form-window',**req,window=b)
        if bad!='none':
            assert not r.is_success
            continue
        assert r.json()==dict(complete=True)
        ctx=dict(req,scanId=a['scanId'],mode='form',transfer=True)
        c.model.replies=[dump(RESULT)]
        turn=send(c,c.chat,REQUEST,onedit=ctx)
        assert '비공개' not in dump(c.model.inputs[-1])
        draft=post(c,'form-plan',**req,turn=turn,values=None).json()
        assert [x['ref'] for x in draft['choices']]==['F1','F3']
        assert draft['unsupported'][0]['reason']=='PROTECTED'
        assert post(c,'form-plan',**req,turn=turn,values=[dict(ref='F1',to='F2',value='잘못된 대상')]).status_code==422

def test_ordered_digests_turn_isolation_and_single_use(api,monkeypatch):
    c=api
    req,gate,turn,r=prepared(c,monkeypatch)
    assert len(c.model.inputs)==2  # original document, then a single form turn
    visible=c.model.inputs[-1][-1]
    assert visible['role']=='user' and visible['content'][-1]['text']==REQUEST
    raw=dump(visible)
    assert 'rowSpan' in raw and 'current_document' in raw and 'F3' in raw
    assert not any(k in raw for k in ['unique-scan','table-x','area_y','formatDigest','sourceSha256','hostVersion','sessionId'])
    assert [i['ref'] for i in r['items']]==['F1','F3']
    assert 'evidence' not in c.get(c.chat).json()['turns'][-1]['answer']
    assert c.post('/api/onedit/form-plan',headers={'Authorization':c.other},json=dict(req,turn=turn,values=None)).status_code==403
    for bad in [[{'ref':'F4','value':'추가'}],[{'ref':'F2','value':'라벨 변경'}],
                [{'ref':'F1','value':'종전 "본관"'}],[{'ref':'F1','value':'a'}]*2]:
        assert post(c,'form-plan',**req,turn=turn,values=bad).status_code!=200
    selections=[dict(ref='F3',value='세종시'),dict(ref='F1',value='별관')]
    plan=post(c,'form-plan',**req,turn=turn,values=selections).json()
    assert [e['op'] for e in plan['request']['edits']]==['fillEmptyCell','replaceText']
    preview=propose(req,gate,plan)
    receipt=post(c,'review',**req,kind='form',preview=preview).json()
    assert post(c,'approve',**req,**receipt,confirmed=False).status_code==403
    resp=post(c,'approve',**req,**receipt,confirmed=True)
    assert resp.json()['kind']=='edit' and resp.json()['digest']==preview['previewDigest']
    op=dict(id=receipt['operationId'],kind='applyProposal',phase='authorize-write')
    assert not gate('applyProposal',binding=req['binding'],operation=op,approval=dict(resp.json(),proof='x'))
    assert gate('applyProposal',binding=req['binding'],operation=op,approval=resp.json())
    assert not gate('applyProposal',binding=req['binding'],operation=op,approval=resp.json())
    assert post(c,'approve',**req,**receipt,confirmed=True).status_code!=200
    assert gate('getOperation',binding=req['binding'],operation=dict(op,phase='read-receipt'))
    assert gate('getState',binding=dict(req['binding'],mutationRevision=2))
    assert post(c,'form-plan',**req,turn=turn,values=None).status_code==409

def test_tamper_cancel_revise_and_later_turn(api,monkeypatch):
    c=api
    req,gate,turn,r=prepared(c,monkeypatch)
    for mode in ['value','layout','digest','partial','order','scan','before','format']:
        plan=post(c,'form-plan',**req,turn=turn,values=None).json()
        p=propose(req,gate,plan)
        if mode=='value':p['changes'][0]['after']='대체'
        elif mode=='layout':p['layout']['warnings']=[]
        elif mode=='digest':p['previewDigest']='a'*64
        elif mode=='partial':p['changes'].pop()
        elif mode=='order':p['changes'].reverse()
        elif mode=='scan':p['scanId']='wrong'
        elif mode=='before':p['changes'][1]['before']=' '
        else:p['changes'][0]['formatDigest']='f'*64
        assert post(c,'review',**req,kind='form',preview=p).status_code!=200
    for stage in ['discard','reprepare','new_turn']:
        plan=post(c,'form-plan',**req,turn=turn,values=None).json()
        p=propose(req,gate,plan)
        saved=post(c,'review',**req,kind='form',preview=p).json()
        if stage=='discard':
            post(c,'discard',**req,reviewId=saved['reviewId']).raise_for_status()
        elif stage=='reprepare':
            post(c,'form-plan',**req,turn=turn,values=[dict(ref='F1',value='변경')]).raise_for_status()
        else:
            send(c,c.chat,'오늘은 수정을 그만할게')
            assert 'current_document' not in dump(c.model.inputs[-1][-1])
        assert post(c,'approve',**req,**saved,confirmed=True).status_code!=200

def test_stale_scan_revoke_and_malformed_window(api,monkeypatch):
    c=api
    req,gate=active(c,monkeypatch)
    for error in ['wrong_binding','after_expiry','hash','text','more','ungranted']:
        a,b=pages(req['binding'])
        if error!='ungranted':grant(c,req,gate,QUERY)
        if error=='wrong_binding':a['binding']=dict(a['binding'],workingCopyId='fake')
        elif error=='after_expiry':a['expiresAt']=ms()-1
        elif error=='hash':a['blocks'][0]['sourceSha256']='e'*64
        elif error=='text':a['blocks'][0]['empty']=True
        elif error=='more':a['nextCursor']=None
        r=post(c,'form-window',**req,window=a)
        if error in ('hash','text'):
            assert r.status_code==200
            grant(c,req,gate,dict(kind='form',scanId=a['scanId'],cursor='cursor-y',count=2))
            r=post(c,'form-window',**req,window=b)
        assert r.status_code!=200
    ctx=scan(c,req,gate)
    p=dict(parent=c.get(c.chat).json()['head'],text='계속',approve=True)
    for mod in [{'transfer':False},{'scanId':'another'},{'targetId':'fake'}]:
        assert c.post(c.chat+'/send',json=dict(p,onedit=ctx|mod)).status_code!=200
    sid=c.post('/api/files',headers={'x-filename':'doc.txt'},content=b'abc').json()['id']
    assert c.put('/api/files/'+sid+'/permission',json={'enabled':False}).is_success
    assert not gate('getState',binding=req['binding'])
    assert c.post(c.chat+'/send',json=dict(p,onedit=ctx)).status_code==403

def test_only_evidence_backed_suggestions():
    a,b=pages({})
    first=a['blocks'][0]
    scan=Scan({},SCOPE)
    scan.targets={'F1':(first,first),'F3':(first,first)}
    src=[dict(title='file',location='line 1')]
    def parsed(items,checks=[]):
        return read_plan(scan,dump(dict(items=items,checks=checks)),src)
    normal=dict(ref='F1',value='122',evidence=['S1'])
    assert parsed([normal])['items'][0]['value']=='122'
    for bad in [dict(evidence=[]),dict(evidence=['S2']),dict(value='122 [S1]'),dict(calculation='120+3')]:
        plan=parsed([normal|bad])
        assert plan['holds'] and not plan['items']
    for bad in [dict(ref='F4'),dict(proof='x'),dict(value='\n')]:
        with pytest.raises(HTTPException):parsed([normal|bad])
    with pytest.raises(HTTPException):parsed([normal,normal])
    with pytest.raises(HTTPException):parsed([normal],[dict(ref='F1',reason='확인')])
    with pytest.raises(ValueError):read_plan(scan,'{"items":[],"items":[],"checks":[]}',src)

def test_grid_overlap_aliases_and_unicode():
    a,b=pages({})
    table=a['blocks'][1]
    table['cells']+=b['blocks'][0]['cells']
    validate_grid(table)
    for change in [dict(rowSpan=1),dict(column=1),dict(columnSpan=2),dict(column=0),dict(row=False)]:
        x=deepcopy(table)
        x['cells'][1].update(change)
        with pytest.raises(HTTPException):validate_grid(x)
    assert valid_text('🍊'*4000)
    for text in ('🍊'*4001, ' ', '', '\t', '줄\n바꿈','\ufffc','\u2028','\u200b',' \ufeff'):
        assert not valid_text(text)
    assert checked_number('1,000 × 3','3000')
    assert checked_number('350-360','-10')
    assert checked_number('8÷4','2')
    assert not any(checked_number(x,'1') for x in ['1÷0','2+3','0**0','__import__("os")'])


def test_explicit_arithmetic_preserves_units_and_sign():
    assert checked_number('(350,000 - 360000)/1000','-10')
    assert checked_number('3.2 × (1.25+0.25) ÷ 2','2.4')
    assert checked_number('0.1 + 0.2','0.30')
    assert checked_number('12 - 2*3 - 1','5')
    for expression in ('1/0','2%(1)','((((1)))','1/1,0','1+','1.','1 0','0x1',
                       '1+2**3','1\n','1+'*90+'1','(350000-360000)/1000'):
        assert not checked_number(expression,'1')


def test_user_moves_one_row_within_scan_requires_another_review(api,monkeypatch):
    c=api
    req,gate,turn,r=prepared(c,monkeypatch)
    original=propose(req,gate,r)
    old=post(c,'review',**req,kind='form',preview=original).json()
    def prepare(*values):
        return post(c,'form-plan',**req,turn=turn,values=list(values))
    moved=dict(ref='F1',to='F3',value='별관')
    for args in [[moved,dict(ref='F3',value='중복')],[moved,dict(moved,to='F2')],
                 [dict(moved,to='F999')],[dict(moved,ref='F2')],[dict(moved,proof='x')]]:
        assert prepare(*args).status_code==422
    p=prepare(moved).json()
    assert post(c,'approve',**req,**old,confirmed=True).status_code!=200
    assert [e['targetId'] for e in p['request']['edits']]==['area_y']
    pv=propose(req,gate,p)
    assert pv['changes'][0]['op']=='fillEmptyCell'
    receipt=post(c,'review',**req,kind='form',preview=pv).json()
    assert receipt['operationId']!=old['operationId']
    assert post(c,'approve',**req,**receipt,confirmed=True).json()['digest']==pv['previewDigest']


def test_hold_stays_outside_choices_and_approval(api,monkeypatch):
    c=api
    req,gate=active(c,monkeypatch)
    ctx=scan(c,req,gate)
    c.model.replies=[dump(dict(items=[RESULT['items'][1]],checks=[dict(ref='F3',reason='확인 필요')]))]
    turn=send(c,c.chat,REQUEST,onedit=ctx)
    p=post(c,'form-plan',**req,turn=turn,values=None).json()
    assert [v['ref'] for v in p['choices']]==['F1','F2']
    assert len(p['request']['edits'])==1
    assert post(c,'form-plan',**req,turn=turn,
                values=[dict(ref='F1',to='F3',value='별관')]).status_code==422


def test_form_permission_requires_both_fingerprints(tmp_path,monkeypatch):
    monkeypatch.chdir(tmp_path)
    cfg=Config(HOST,"https://editor.chat.test",tmp_path/"kit")
    d=tmp_path/"dist"
    d.mkdir()
    s=cfg.kit/"releases"/"1.5.901"/"sdk"
    (s/"schema").mkdir(parents=True)
    surface=s/"schema"/"surface.json"
    surface.write_text(dump(dict(methods=dict(previewFormEdits=dict(scope=FORM_SCOPE),
                                              listTargets=dict(scope='targets-v1')))))
    manifest=s/"MANIFEST.json"
    manifest.write_text(dump({"schema/surface.json":digest(surface.read_bytes())}))
    stamp=d/"onedit.json"
    stamp.write_text(dump(dict(version="1.5.901",sdkManifest=digest(manifest.read_bytes()))))
    release=digest(stamp.read_bytes())
    assert cfg.supports_forms(release)
    assert not cfg.supports_forms('f'*64)
    surface.write_bytes(surface.read_bytes()+b' ')
    assert not cfg.supports_forms(release)
    surface.unlink()
    assert not cfg.supports_forms(release)
