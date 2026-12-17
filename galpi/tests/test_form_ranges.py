"""Authenticated transport checks. No template fixture, editor write, model API or application-specific rule."""
from copy import deepcopy
import pytest
from galpi.tests.test_forms import (isolated, api, active, value, grant, Config, dump,
                                    send, post, hash_json, ms)
TABLE='b'*64
RANGE=dict(kind='form',scope=dict(sections=[dict(section=1,firstBlock=2,lastBlock=2)],
                                  cellRanges=[dict(first=1,last=128)]),count=8)

def table_window(b,idx,scan,total=130,cursor=None,exp=None):
    cells=[dict(row=i,column=1,rowSpan=1,columnSpan=1,paragraphCount=1,
                cellId=hash_json([TABLE,i-1]),cellIndex=i,**value('',scan+str(i))) for i in idx]
    fragment=('whole' if idx[0]==1 else 'last') if idx[-1]==total else ('first' if idx[0]==1 else 'middle')
    table=dict(kind='table',section=1,block=2,tableId=TABLE,rows=total,columns=1,page=1,
               cellCount=total,fragment=fragment,cells=cells)
    return dict(binding=b,scanId=scan,expiresAt=exp or ms()+150000,blockCounts=[dict(section=1,count=2)],
                sectionCount=1,blocks=[table],nextCursor=cursor)

def session(c,monkeypatch):
    monkeypatch.setattr(Config,'supports_cell_ranges',lambda *args:True)
    return active(c,monkeypatch)

def test_range_requires_schema_and_not_arbitrary_scope(api,monkeypatch):
    req,gate=active(api,monkeypatch)
    assert post(api,'targets',**req,grant=True,query=RANGE,method='listTargets').status_code!=200
    req,gate=session(api,monkeypatch)
    for ranges in ([],[dict(first=2,last=129)],[dict(first=True,last=128)],[dict(first=1,last=129)]):
        q=deepcopy(RANGE);q['scope']['cellRanges']=ranges
        assert post(api,'targets',**req,grant=True,query=q,method='listTargets').status_code!=200

def scan_all(c,monkeypatch):
    req,gate=session(c,monkeypatch)
    b=req['binding']
    exp=ms()+150000
    grant(c,req,gate,RANGE)
    for start in range(1,129,8):
        if start>1:
            grant(c,req,gate,dict(kind='form',scanId='aa',cursor='p'+str(start),count=8))
        window=table_window(b,list(range(start,start+8)),'aa',cursor='p'+str(start+8) if start<121 else None,exp=exp)
        r=post(c,'form-window',**req,window=window)
        r.raise_for_status()
        if start<121:assert r.json()=={'complete':False}
    q=r.json()['nextQuery']
    assert q['scope']['cellRanges']==[dict(first=129,last=130)]
    assert not gate('listTargets',binding=b,targetRequest=RANGE)
    assert gate('listTargets',binding=b,targetRequest=q)
    tail=table_window(b,[129,130],'bb')
    return req,gate,tail

@pytest.mark.parametrize('bad',['omit','id','overwrite','foreign','binding','grid','scan','stale','count'])
def test_no_partial_or_alias(api,monkeypatch,bad):
    req,gate,tail=scan_all(api,monkeypatch)
    b=tail['blocks'][0];v=b['cells'][-1]
    if bad=='omit':b['cells'].pop()
    if bad=='id':v['cellId']='c'*64
    if bad=='overwrite':v['cellIndex']=129
    if bad=='foreign':b['tableId']='c'*64
    if bad=='binding':tail['binding']=dict(req['binding'],workingCopyId='other')
    if bad=='grid':v['row']=1
    if bad=='scan':tail['scanId']='aa'
    if bad=='stale':tail['expiresAt']=ms()-2
    if bad=='count':b['cellCount']=129
    assert post(api,'form-window',**req,window=tail).status_code!=200
    assert post(api,'form-window',**req,window=tail).status_code==409

@pytest.mark.parametrize('mutation',['none','text','format','position','id','order','missing','duplicate','owner','revision'])
def test_only_current_cell_handles(api,monkeypatch,mutation):
    c=api
    req,gate,tail=scan_all(c,monkeypatch)
    assert post(c,'form-window',**req,window=tail).json()=={'complete':True}
    c.model.replies=[dump(dict(items=[dict(ref='F130',value='을',evidence=['Q']),
                                     dict(ref='F2',value='갑',evidence=['Q'])],checks=[]))]
    turn=send(c,c.chat,'갑과 을을 적어줘',onedit=dict(req,scanId='bb',transfer=True,mode='form'))
    assert all(k not in dump(c.model.inputs[-1][-1]) for k in ('cellId','cellIndex','tableId','targetId','formatDigest','scanId'))
    started=post(c,'form-plan',**req,turn=turn,values=None)
    started.raise_for_status()
    q=started.json()['nextQuery']
    assert q['scope']['cellRanges']==[dict(first=2,last=2),dict(first=130,last=130)]
    assert not gate('previewFormEdits',binding=req['binding'],targetRequest=dict(scanId='bb',editsDigest='1'*64))
    assert gate('listTargets',binding=req['binding'],targetRequest=q)
    fresh=table_window(req['binding'],[2,130],'zz')
    vs=fresh['blocks'][0]['cells']
    if mutation=='text':
        vs[0].update(value('사용자 정정','zz2'))
    if mutation=='format':vs[0]['format']['formatDigest']='a'*64
    if mutation=='position':vs[0]['row']=44
    if mutation=='order':vs.reverse()
    if mutation=='id':vs[0]['cellId']='a'*64
    if mutation=='missing':vs.pop(0)
    if mutation=='duplicate':vs[0]['targetId']=vs[1]['targetId']
    if mutation=='revision':fresh['binding']=dict(req['binding'],mutationRevision=98)
    if mutation=='owner':
        r=c.post('/api/onedit/form-window',headers={'Authorization':c.other},json=dict(req,window=fresh))
        assert r.status_code==403
        return
    r=post(c,'form-window',**req,window=fresh)
    if mutation!='none':
        assert 400<=r.status_code<500
        return
    r.raise_for_status()
    plan=r.json()['plan']
    assert plan['request']['scanId']=='zz'
    assert [e['targetId']for e in plan['request']['edits']]==['zz2','zz130']  # draft is in document order
    assert post(c,'form-window',**req,window=fresh).status_code!=200
