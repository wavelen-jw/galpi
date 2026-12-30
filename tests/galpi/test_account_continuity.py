"""Signed-in account continuity. Synthetic users and provider recorders only."""
import json
import pytest
from tests.core.test_app import send
from tests.galpi.test_website import site, _thread, LUNA, SOLAR, login as legacy_login
from tests.galpi.test_accounts import assert_not_stored, browsers, register, login, SIDEBAR, SECOND
from tests.galpi.test_application import action, result
from galpi import web_access, shared


def upload(c, home, body, name='all.txt'):
    reply = c.post(home+'/files', headers={'x-filename': name}, content=body.encode())
    assert reply.is_success
    return reply.json()['id']


def say(c, path, model, text, **kw):
    return send(c,path,text,model=model,auto_tools=True,use_attached=True,**kw)


@pytest.mark.parametrize('a,b,first,second',[(LUNA,SOLAR,'luna','solar'),(SOLAR,LUNA,'solar','luna')])
def test_member_continuity(browsers,site,a,b,first,second):
    pc,phone=browsers(),browsers()
    login(phone,register(pc))
    one,two=site.models if first=='luna' else reversed(site.models)
    doc=upload(pc,a,'districts orchard 32')
    assert pc.put(a+'/memories/new',json=dict(body='prefer paired tables',scope='global',confirmed=True)).is_success
    path=_thread(pc,a)
    one.replies=['orchard baseline visible']
    prior=say(pc,path,first,'orchard census',files=[doc])
    with pc.web.db() as db:
        pc.web.work.state.store.add_items(db,prior,"output",[{"type":"reasoning","encrypted_content":"MUST_NOT_TRAVEL"}])
    # No requests on model selection, no file copy on another device.
    assert phone.get(b+'/files').json()[0]['id']==doc
    assert phone.get(b+'/chats').json()[0]['id']==path.split('/')[-1]
    assert not two.inputs
    two.replies=[action('read','doc',source=doc,start=1,count=1),'other model [S1]']
    say(phone,path,second,'same branch',target=prior)
    assert 'orchard baseline visible' in str(two.inputs[0]) and 'prefer paired tables' in str(two.inputs[0])
    assert 'districts orchard 32' in str(result(two,'doc'))
    assert 'MUST_NOT_TRAVEL' not in str(two.inputs)
    other=_thread(phone,b)
    two.replies=[action('search_in','past',collection='conversations',source=None,query='orchard'),
                 action('read','original',source=doc,start=1,count=1),'done']
    t=say(phone,other,second,'다른 대화에 있는 orchard 자료')
    assert prior in str(result(two,'past')) and 'orchard baseline visible' in str(result(two,'past'))
    assert 'districts orchard 32' in str(result(two,'original'))
    refs=phone.get(other).json()['turns'][-1]['refs']
    assert {doc,prior} <= {r['source'] for r in refs}
    for i,r in enumerate(refs,1):
        if r['source'] in (doc, prior):
            assert pc.get(a+f'/turns/{t}/references/{i}').is_success
    assert 'MUST_NOT_TRAVEL' not in str(two.inputs)
    say(pc,path,first,'back')
    assert 'other model' in str(one.inputs[-1])
    assert pc.put(a+'/files/'+doc+'/permission',json=dict(enabled=False)).is_success
    assert not phone.get(b+'/files').json()[0]['approved']
    two.replies=[action('read','revoked',source=doc,start=1,count=1),'done']
    say(phone,_thread(phone,b),second,'inspect orchard')
    assert 'error' in result(two,'revoked')
    assert 'districts orchard 32' not in str(two.inputs[-1])


def test_account_files_are_available_without_attachment_and_preserve_blocks(browsers,site,monkeypatch):
    pc,other=browsers(),browsers()
    register(pc)
    register(other,SECOND)
    store=pc.web.work.state.store
    index=store.history_index
    queued=[]
    original=index.submit_file
    def submit(owner,source):
        queued.append(source)
        original(owner,source)
    monkeypatch.setattr(index,"submit_file",submit)
    fresh=upload(pc,SOLAR,"orchard automatic file","searchable.txt")
    old=upload(pc,LUNA,"orchard existing file","previous.txt")
    blocked=upload(pc,SOLAR,"orchard blocked file","blocked.txt")
    assert fresh in queued and old in queued
    assert all(row['approved']==1 and not row.get('pending') for row in pc.get(LUNA+'/files').json())
    assert all(not model.inputs for model in site.models)
    assert pc.put(SOLAR+'/files/'+blocked+'/permission',json={'enabled':False}).is_success
    # Recreate a pre-upgrade unclassified upload and load the account migration.
    with pc.web.db() as db:
        db.execute("UPDATE sources SET approved=NULL WHERE id=?",(old,))
    from galpi.accounts import Accounts
    Accounts(pc.web.db,pc.web.archive,pc.web.models)
    rows={r['id']:r for r in pc.get(LUNA+'/files').json()}
    assert rows[old]['approved']==1 and rows[fresh]['approved']==1
    assert rows[blocked]['approved']==0 and not rows[blocked].get('pending')
    for home,model_name,provider in ((LUNA,'luna',site.models[0]),(SOLAR,'solar',site.models[1])):
        provider.replies=[action('search','f',query='orchard'),action('read','old',source=old,start=1,count=1),
                          action('read','blocked',source=blocked,start=1,count=1),'done']
        say(pc,_thread(pc,home),model_name,'orchard 자료를 찾아 줘')
        assert 'orchard automatic file' in str(result(provider,'f'))
        assert 'orchard existing file' in str(result(provider,'old'))
        assert 'error' in result(provider,'blocked')
        assert 'orchard blocked file' not in str(provider.inputs)
    assert other.get(LUNA+'/files').json()==[]
    assert other.get(LUNA+'/files/'+fresh+'/download').status_code==404


def test_named_workspaces_create_rename_scoped_upload_move_and_delete(browsers,site):
    pc,other=browsers(),browsers()
    register(pc)
    register(other,SECOND)
    base=LUNA+'/workspaces'
    created=pc.post(base,json={'title':'자료 검토'}).json()
    key=created['name']
    assert created=={'name':key,'title':'자료 검토','discoverable':False}
    assert created in pc.get(base).json() and other.get(base).json()==[]
    assert pc.post(base,json={'title':'자료 검토'}).status_code==409
    headers={'x-filename':'공통.txt','X-Reuse-Identical':'1'}
    # HTTP header filenames follow the browser's URL-encoded contract.
    from urllib.parse import quote
    headers['x-filename']=quote(headers['x-filename'])
    def put_file(client,scope,text=b'workspace orchard'):
        return client.post(LUNA+'/files',params={'workspace':scope},headers=headers,content=text)
    default=put_file(pc,'').json()['id']
    assigned=put_file(pc,key).json()['id']
    assert assigned!=default and put_file(pc,key).json()['id']==assigned
    assert put_file(other,key).status_code==404
    rows={r['id']:r for r in pc.get(LUNA+'/files').json()}
    assert rows[default]['workspace']=='' and rows[assigned]['workspace']==key
    assert rows[assigned]['approved']==1
    index={r['id']:r for r in pc.post(LUNA+'/account/library',json={'query':''}).json()}
    assert index[default]['newest']==default and index[assigned]['newest']==assigned
    renamed=pc.put(base,json={'workspace':key,'title':'사업 검토'}).json()
    assert renamed['name']==key and renamed['title']=='사업 검토'
    assert pc.get(LUNA+'/files').json()[0]['workspace']==key
    assert pc.request('DELETE',base,json={'workspace':key}).status_code==409
    assert pc.put(LUNA+'/files/'+default+'/workspace',json={'workspace':key,'previous':''}).is_success
    assert pc.put(LUNA+'/files/'+default+'/workspace',json={'workspace':'','previous':''}).status_code==409
    provider=site.models[0]
    provider.replies=[action('read','scoped',source=assigned,start=1,count=1),'done']
    say(pc,_thread(pc,LUNA),'luna','자료 확인',workspace=key)
    assert 'workspace orchard' in str(result(provider,'scoped'))
    provider.replies=[action('read','default',source=assigned,start=1,count=1),'done']
    say(pc,_thread(pc,LUNA),'luna','기본 대화에서 확인')
    assert 'error' in result(provider,'default')
    empty=pc.post(base,json={'title':'빈 업무공간'}).json()['name']
    assert pc.request('DELETE',base,json={'workspace':empty}).is_success
    assert all(s['name']!=empty for s in pc.get(base).json())
    # A renamed workspace keeps its existing key even when the old title is reused.
    replacement=pc.post(base,json={'title':'자료 검토'}).json()
    assert replacement['name']!=key
    assert pc.get(LUNA+'/files/'+assigned+'/download').content==b'workspace orchard'


def test_recent_pages_trash_restore_and_expiration_preserve_shared_branches(browsers,site):
    from galpi.backend.store import uid, now, dump
    pc,other=browsers(),browsers()
    register(pc);register(other,SECOND)
    cid=pc.post(LUNA+'/chats').json()['id']
    sibling=pc.post(LUNA+'/chats').json()['id']
    owner='@account-'+pc.headers['X-Galpi-Workspace']
    turns=[uid('T') for _ in range(29)]
    mid=uid('M')
    store=pc.web.work.state.store
    with store.db() as db:
        epoch=db.execute('SELECT epoch FROM users WHERE id=?',(owner,)).fetchone()[0]
        for i,tid in enumerate(turns):
            db.execute('''INSERT INTO turns(id,owner,parent,question,answer,status,attachments,epoch,provider,created)
                VALUES(?,?,?,?,?,'completed',?,?,?,?)''',(tid,owner,turns[i-1] if i else None,
                f'page marker {i}',f'answer {i}',dump([]),epoch,site.models[0].key+'/history=1/web=0',now()+i))
        db.execute('UPDATE chats SET head=?,title=? WHERE id=?',(turns[-1],'긴 대화',cid))
        db.execute('UPDATE chats SET head=?,title=? WHERE id=?',(turns[9],'공유 앞부분',sibling))
        db.execute('INSERT INTO memories(id,owner,body,scope,source,confirmed,active,updated) VALUES(?,?,?,?,?,1,1,?)',
                   (mid,owner,'exclusive memory','global',turns[-1],now()))
    path=LUNA+'/chats/'+cid
    page=pc.get(path,params={'limit':12}).json()
    assert page['has_older'] and [t['id'] for t in page['turns']]==turns[-12:]
    next_page=pc.get(path,params={'limit':12,'before':turns[-12],'snapshot':turns[-1]}).json()
    assert next_page['has_older'] and [t['id'] for t in next_page['turns']]==turns[5:17]
    oldest=pc.get(path,params={'limit':12,'before':turns[5],'snapshot':turns[-1]}).json()
    assert not oldest['has_older'] and [t['id'] for t in oldest['turns']]==turns[:5]
    assert pc.get(path,params={'limit':12,'before':turns[5],'snapshot':'wrong'}).status_code==409
    assert other.get(path,params={'limit':12}).status_code==404
    assert pc.delete(path).is_success
    assert pc.get(path).status_code==404 and pc.get(LUNA+'/turns/'+turns[-1]).status_code==404
    assert pc.get(LUNA+'/turns/'+turns[9]).is_success
    assert pc.get(LUNA+'/turns/'+turns[-1]+'/origin').status_code==404
    assert not pc.get(LUNA+'/chats',params={'q':'marker 28'}).json()
    assert all(m['id']!=mid for m in pc.get(LUNA+'/memories').json())
    provider=site.models[0]
    provider.replies=[action('search_in','deleted-history',collection='conversations',source=None,query='marker 28'),'done']
    say(pc,_thread(pc,LUNA),'luna','이전 대화 확인')
    assert 'page marker 28' not in str(result(provider,'deleted-history'))
    assert 'exclusive memory' not in str(provider.inputs)
    trash=pc.get(SOLAR+'/chats/trash').json()
    assert [r['id'] for r in trash]==[cid] and not other.get(LUNA+'/chats/trash').json()
    assert other.post(path+'/restore').status_code==404
    assert pc.post(path+'/restore').is_success
    assert [t['id'] for t in pc.get(path).json()['turns']]==turns
    assert any(m['id']==mid for m in pc.get(LUNA+'/memories').json())
    assert pc.delete(path).is_success
    deleted=pc.get(LUNA+'/chats/trash').json()[0]['deleted']
    store.purge_trash(deleted+604800-1)
    with store.db() as db:
        assert db.execute('SELECT 1 FROM chats WHERE id=?',(cid,)).fetchone()
    store.purge_trash(deleted+604800)
    with store.db() as db:
        assert not db.execute('SELECT 1 FROM chats WHERE id=?',(cid,)).fetchone()
        assert not db.execute('SELECT 1 FROM turns WHERE id=?',(turns[-1],)).fetchone()
        assert not db.execute('SELECT 1 FROM memories WHERE id=?',(mid,)).fetchone()
    assert pc.post(path+'/restore').status_code==404
    assert [t['id'] for t in pc.get(LUNA+'/chats/'+sibling).json()['turns']]==turns[:10]


def test_originals_preserved_and_transfer_opt_in(browsers,site):
    uid=legacy_login(site)
    paths,docs={},{}
    for name,home in [('solar',SOLAR),('luna',LUNA)]:
        paths[name]=_thread(site,home)
        docs[name]=upload(site,home,name+' private marker','same.txt')
        send(site,paths[name],name+' old method',files=[docs[name]],use_attached=True)
        assert site.put(home+'/memories/new',json=dict(body=name+' LANGUAGE',scope='global',confirmed=True)).is_success
    blocked=upload(site,SOLAR,'explicit block marker','blocked.txt')
    assert site.put(SOLAR+'/files/'+blocked+'/permission',json={'enabled':False}).is_success
    c=browsers()
    c.cookies.set(web_access.COOKIE,site.cookies.get(web_access.COOKIE),domain='galpi.test')
    register(c,link=True)
    assert len(c.get(SIDEBAR).json()['chats'])==2
    assert c.get(LUNA+'/me').json()['previousPrivate']
    def limits():
        rows=c.post(LUNA+"/account/library/lookup",json={"ids":list(docs.values())}).json()
        return {d["id"]:d.get("onlyModel") for d in rows}
    assert limits()=={sid:model for model,sid in docs.items()}
    owner=shared.principal(uid,'luna',c.web.models.allowed)
    with c.web.db() as db:
        for name,d in docs.items():
            assert shared.latest(db,owner,'same.txt',d)==d
            assert db.execute("SELECT version FROM sources WHERE id=?", (d,)).fetchone()[0]==1
            assert c.get(LUNA+'/files/'+d+'/download').content==(name+' private marker').encode()
    luna=site.models[0]
    luna.replies=[action('read','private',source=docs['solar'],start=1,count=1),
                  action('search_in','old',collection='conversations',source=None,query='method'),'done']
    say(c,_thread(c,LUNA),'luna','query method')
    assert 'error' in result(luna,'private')
    assert 'solar old method' not in str(luna.inputs) and 'solar LANGUAGE' not in str(luna.inputs)
    assert 'luna old method' in str(result(luna,'old')) and 'luna LANGUAGE' in str(luna.inputs)
    assert c.post(LUNA+'/account/share-previous').is_success
    assert limits()=={sid:None for sid in docs.values()}
    assert not c.get(SOLAR+'/me').json()['previousPrivate']
    luna.replies=[action('read','open',source=docs['solar'],start=1,count=1),
                  action('read','blocked',source=blocked,start=1,count=1),'done']
    say(c,_thread(c,LUNA),'luna','query materials')
    assert 'solar private marker' in str(result(luna,'open')) and 'solar LANGUAGE' in str(luna.inputs[-1])
    assert 'error' in result(luna,'blocked')
    assert 'explicit block marker' not in str(luna.inputs)


def references(recorder):
    from galpi.core.context import BOUNDARY
    parts=recorder.inputs[-1][-1]["content"]
    return [r for p in parts[:-1] if p.get('text','').startswith(BOUNDARY)
            for r in json.loads(p['text'][len(BOUNDARY):])]


def test_inferred_prior_work_adoption_followup_and_reopen(browsers,site):
    pc,phone=browsers(),browsers()
    login(phone,register(pc))
    path=_thread(pc,SOLAR)
    luna,solar=site.models
    doc=upload(pc,SOLAR,'orchard D-71 original programme')
    solar.replies=['미확정 초안: 1차 시범 운영','확인했습니다.']
    a=say(pc,path,'solar','장터 정비 방안을 작성해 줘.',files=[doc])
    choice={'chat':path.split('/')[-1],'turn':a,'side':'answer','quote':'1차 시범 운영',
            'action':'adopt','confirmed':True,'reason':'안전 점검 우선','reusable':True}
    assert pc.post(SOLAR+'/decisions',json=choice).is_success
    b=say(pc,path,'solar','착수일은 8월 19일로 정정하고 검사부서가 검토해.')
    ask="지난번 방안을 최근 상황에 맞게 다시 써 줘"
    current=_thread(phone,LUNA)
    c=say(phone,current,'luna',ask)
    v=next(r for r in references(luna) if "related_work" in r)
    payload=str(v)
    assert '8월 19일' in payload and '검사부서' in payload and '1차 시범 운영' in payload
    assert '안전 점검 우선' in payload and 'D-71' in payload
    assert 'assistant_draft' in payload and "adopt" in payload
    assert luna.inputs[-1][-1]['content'][-1]['text']==ask
    turn=phone.get(current).json()['turns'][-1]
    numbers=turn["receipts"][-1]["contextReferences"]
    assert len(numbers)>=4
    for i in numbers:
        r=pc.get(SOLAR+f'/turns/{c}/references/{i}')
        assert r.is_success and r.json()['source']==turn['refs'][i-1]['source']
    assert phone.get(LUNA+'/turns/'+b+'/origin').json()['id']==path.split('/')[-1]
    outsider=browsers()
    register(outsider,SECOND)
    assert outsider.get(LUNA+'/turns/'+b+'/origin').status_code==404
    say(phone,_thread(phone,LUNA),'luna','도형의 둘레는 어떻게 구하지?')
    assert all("related_work" not in r for r in references(luna))
    assert pc.put(SOLAR+'/personalize',json=dict(enabled=False)).is_success
    say(phone,_thread(phone,LUNA),'luna',ask)
    assert '8월 19일' not in str(luna.inputs[-1]) and 'D-71' not in str(luna.inputs[-1])


def test_repeating_questions_appends_to_same_chat_and_blocks_implicit_branches(browsers,site):
    c=browsers()
    register(c)
    p=_thread(c,SOLAR)
    first=say(c,p,'solar','원래 질문')
    second=say(c,p,'solar','다음 질문',target=first)
    before=c.get(SIDEBAR).json()['chats']
    # Older browser bundles cannot create a branch while retrying or editing.
    response=c.post(p+'/branch',json={'before':second})
    assert response.status_code==409 and response.json()['detail']=='explicit_branch_required'
    assert c.get(SIDEBAR).json()['chats']==before
    root=site.models[0]
    root.replies=['같은 대화에서 다시 답변']
    third=say(c,p,'luna','다음 질문',retry_of=second)
    record=c.get(p).json()
    assert [t['id'] for t in record['turns']]==[first,second,third]
    assert record['head']==third and record['turns'][-1]['parent']==second
    assert record["turns"][-1]["receipts"][0]["retryOf"]==second
    assert all("retryOf" not in r for t in record["turns"][:-1] for r in t["receipts"])
    assert record['turns'][-1]['question']==record['turns'][1]['question']
    assert len(c.get(SIDEBAR).json()['chats'])==len(before)
    assert c.get(SIDEBAR).json()['chats'][0]['title']==before[0]['title']
    assert any(r['source']==first for r in record['turns'][-1]['refs'])
    # A retry cannot refer to a question in another chat or silently change the request.
    other=_thread(c,LUNA)
    foreign=say(c,other,'luna','다른 대화 질문')
    for payload in ({'retry_of':foreign,'text':'다른 대화 질문'},
                    {'retry_of':second,'text':'변경된 질문'}):
        response=c.post(p+'/send',json=dict(parent=third,approve=True,model='luna',auto_tools=True)|payload)
        assert response.status_code==409 and response.json()['detail']=='retry_unavailable'
    assert c.get(p).json()['head']==third
    say(c,p,"solar","다음 질문")
    assert all("retryOf" not in r for r in c.get(p).json()["turns"][-1]["receipts"])


def test_sibling_changes_not_grafted_onto_original(browsers,site):
    c=browsers()
    register(c)
    path=_thread(c,SOLAR)
    say(c,path,'solar','오리온 항만 확장 방안 수립')
    t=say(c,path,'solar','북항 일정 수정')
    fork=c.post(path+'/branch',json=dict(before=t,explicit=True)).json()['id']
    say(c,SOLAR+'/chats/'+fork,'solar','남항 착수일은 22일')
    say(c,_thread(c,LUNA),'luna','지난번 오리온 방안을 설명해')
    payload=str(references(site.models[0]))
    assert "오리온 항만" in payload and "북항 일정" not in payload and "남항 착수" not in payload


def test_common_memory_lifecycle_across_devices(browsers,site):
    from tests.galpi.test_personal import change
    pc,phone=browsers(),browsers()
    login(phone,register(pc))
    luna,solar=site.models
    original="금액은 만 원 단위로 적어 줘"
    def recall(c=pc):
        return c.get(LUNA+'/memories').json()
    first=say(pc,_thread(pc,SOLAR),'solar',original)
    solar.replies=[change(original,"repeat",kind="preference_all_work"),"알겠습니다"]
    second=say(pc,_thread(pc,SOLAR),'solar',original)
    row,=recall(phone)
    assert row['body']==original and row['scope']=='global' and row['basis']==[first] and row['source']==second
    next_='앞으로 금액은 원 단위로 적어 줘'
    luna.replies=[change(next_,"update",row['id'],"preference_all_work"),"반영했습니다"]
    say(phone,_thread(phone,LUNA),'luna',next_)
    edited,=recall()
    assert edited['body']==next_ and edited['id']!=row['id']
    assert pc.get(SOLAR+'/turns/'+first+'/origin').status_code==404
    assert pc.put(SOLAR+'/account/auto-memory',json=dict(enabled=False)).is_success
    assert not phone.get(LUNA+'/me').json()['autoMemory']
    menus=[]
    raw=solar.stream
    async def observe(inputs,tools,final,cap):
        menus.append([t.get('name') for t in tools])
        async for e in raw(inputs,tools,final,cap):
            yield e
    solar.stream=observe
    say(pc,_thread(pc,SOLAR),'solar','다음 표를 작성해 줘')
    assert 'personal_memory' not in menus[0]
    assert next_ in str(solar.inputs[-1]) and original not in str(solar.inputs[-1])
    assert phone.delete(LUNA+'/memories/'+edited['id']).is_success
    assert recall()==[]
    say(pc,_thread(pc,SOLAR),'solar','지난번 금액 기준을 알려 줘')
    assert original not in str(solar.inputs[-1]) and next_ not in str(solar.inputs[-1])


def test_unconfirmed_and_temporary_never_staged(browsers,site):
    from tests.galpi.test_personal import change
    c=browsers()
    register(c)
    model=site.models[0]
    for q,quote,action_ in [('이번에만 표로 작성해 줘','표로 작성해 줘','save'),
                            ('새로운 장소 추천해 줘','공원으로 확정','save'),
                            ('지명을 가나다순으로 정리해','지명을 가나다순으로 정리해','repeat')]:
        model.replies=[change(quote,action_,kind="preference_all_work"),'끝']
        say(c,_thread(c,LUNA),'luna',q)
        assert 'error' in result(model,'m')
    assert c.get(SOLAR+'/memories').json()==[]


def test_choice_correction_withdraw_and_followup(browsers,site):
    from tests.galpi.test_personal import change
    pc=browsers()
    register(pc)
    luna,solar=site.models
    base=_thread(pc,SOLAR)
    q='늘봄 사업 착수는 6월로 확정. 통학 안전을 위해 야간 운영은 제외'
    solar.replies=[change(q,'save',kind='adopt'),'기록']
    say(pc,base,'solar',q)
    m,=pc.get(LUNA+'/memories').json()
    assert m['action']=='adopt' and m['reusable'] and m['quote']==q
    new='늘봄 사업 착수는 7월로 정정. 야간 운영 제외는 유지'
    luna.replies=[change(new,'update',m['id'],'adopt'),'정정']
    say(pc,_thread(pc,LUNA),'luna',new)
    assert q in str(luna.inputs[-1])
    current,prior=pc.get(SOLAR+'/memories').json()
    assert current['quote']==new and current['action']=='correct'
    assert not prior['active'] and current['previous']==prior['id']
    say(pc,_thread(pc,SOLAR),'solar','지난번 늘봄 사업의 일정을 정리해 줘')
    assert new in str(solar.inputs[-1])
    assert pc.post(LUNA+'/decisions/'+current['id']+'/withdraw').is_success
    say(pc,_thread(pc,SOLAR),'solar','지난번 늘봄 사업의 일정을 정리해 줘')
    assert new not in str(solar.inputs[-1]) and q not in str(solar.inputs[-1])


def test_workspace_navigation_preserves_history_and_survives_login(browsers,site):
    pc,phone=browsers(),browsers()
    login(phone,register(pc))
    path=_thread(pc,SOLAR)
    cid=path.split('/')[-1]
    doc=upload(pc,SOLAR,'Kite remains visible')
    say(pc,path,'solar','kite logistics',files=[doc])
    def snapshot():
        return [pc.get(LUNA+addr).json() for addr in ('/files','/memories','/chats/'+cid,'/workspaces')]
    saved=snapshot()
    def update(action,**args):
        body=dict(version=pc.get(SIDEBAR).json()['version'],action=action,**args)
        r=pc.post(SIDEBAR,json=body)
        assert r.is_success
        assert phone.get(SIDEBAR).json()==r.json()
        return r.json()
    p=update('addProject',id=cid,title='기존')['projects'][0]['id']
    q=update('addProject',title='두 번째')['projects'][1]['id']
    update('renameProject',id=p,title='이름 변경')
    update('collapseProject',id=p,collapsed=True)
    folder=phone.get(SIDEBAR).json()['projects'][0]
    assert folder==dict(id=p,title='이름 변경',collapsed=True,space='기존')
    assert phone.get(LUNA+'/workspaces').json()[0]['title']=='이름 변경'
    assert pc.get(LUNA+'/workspace-hub',params=dict(workspace=folder['space'])).json()['chats'][0]['id']==cid
    update('moveProject',id=q,anchor=p,after=False)
    assert phone.get(SIDEBAR).json()['projects'][0]['id']==q
    update('move',id=cid,to=q)
    update('move',id=cid,to='pinned')
    row=update('deleteProject',id=q)['chats'][0]
    assert row['id']==cid and row['project'] is None and row['pinned']
    update('unpin',id=cid)
    assert saved[:-1]==snapshot()[:-1]
    assert [w['title'] for w in snapshot()[-1]]==['이름 변경']


def test_file_index_query_versions_and_owners(browsers):
    pc, phone, other=browsers(),browsers(),browsers()
    password=register(pc)
    login(phone,password)
    register(other,SECOND)
    former=upload(pc,SOLAR,'공동체 공모 목록', 'draft.txt')
    latest=upload(phone,LUNA,'공동체 지원 규칙', 'draft.txt')
    foreign=upload(other,LUNA,'공동체 공모 외부', 'draft.txt')
    def catalog(c,q):
        response=c.post(LUNA+'/account/library',json={'query':q})
        assert response.status_code==200
        assert foreign not in response.text
        return response.json()
    by_body=catalog(phone,'공모')
    assert [d['id'] for d in by_body]==[former]
    assert by_body[0]['newest']==latest and by_body[0]['editions']==2 and by_body[0]['total']==1
    assert len(catalog(pc,'공동체'))==2
    assert [d['id'] for d in catalog(pc,'DRAFT 지원')]==[latest]
    assert catalog(pc,'"" OR "*"')==[]


def test_recover_only_by_trusted_session_or_single_use_code(browsers):
    from tests.galpi.test_accounts import LOGIN, EMAIL, SESSION
    device, phone, fresh=browsers(),browsers(),browsers()
    password=register(device)
    workspace=login(phone,password)
    source=upload(device,LUNA,"survives account recovery")
    who=dict(email=EMAIL, workspace=workspace)
    endpoint='/work/account/recovery-code'
    recover='/work/account/recover'
    assert fresh.post(endpoint,json=who).status_code==403
    assert phone.post(endpoint,json=who).status_code==403
    assert device.post(endpoint,json={**who,'email':SECOND}).status_code==403
    a=device.post(endpoint,json=who).json()['recovery']
    b=device.post(endpoint,json=who).json()['recovery']
    assert a!=b
    assert fresh.post(recover,json=dict(email=EMAIL,recovery=a)).status_code==401
    assert fresh.post(recover,json=dict(email=SECOND,recovery=b)).status_code==401
    reset=fresh.post(recover,json=dict(email=EMAIL,recovery=b))
    assert reset.status_code==200 and 'no-store' in reset.headers['cache-control']
    new=reset.json()['password']
    assert len(new)==23 and password!=new
    assert fresh.get(SESSION).json()['workspace']==workspace
    assert fresh.get(SESSION).json()['signupDevice']
    fresh.headers['X-Galpi-Workspace']=workspace
    assert fresh.get(SOLAR+'/files/'+source+'/download').content==b"survives account recovery"
    assert not phone.get(SESSION).json()['workspace']
    assert not device.get(SESSION).json()['workspace']
    assert phone.post(recover,json=dict(email=EMAIL,recovery=b)).status_code==401
    assert phone.post(LOGIN,json=dict(email=EMAIL,password=password)).status_code==401
    assert login(phone,new)==workspace
    assert fresh.post(endpoint,json=who).status_code==200
    with fresh.web.db() as db:
        assert_not_stored(db, a, b, password, new)


@pytest.mark.parametrize("mcp",[False,True])
def test_remote_scoped_connection_load_and_reopen(browsers,site,monkeypatch,tmp_path,mcp):
    import httpx
    from galpi import website
    from galpi.connector_network import NetworkPolicy
    from tests.galpi.test_accounts import SESSION
    pc=browsers()
    password=register(pc)
    uid=pc.get(SESSION).json()["workspace"]
    target=dict(account=uid,name="desk",description="지역도서관 운영계획",models=["solar"],
                endpoint="https://service.invalid/read")
    if mcp:
        target.update(mcp_tools={"search":"find", "read":"open"})
    conf=tmp_path/"connections.json"
    conf.write_text(json.dumps([target]))
    monkeypatch.setenv("GALPI_LIVE_SOURCES_FILE",str(conf))
    monkeypatch.delenv("CHATNEXT_PREVIEW_EXAMPLES", raising=False)
    entry=dict(key='Item9',title="로비",version="v3",updated=123,body="현장 운영 장소는 1층 소회의실")
    called=[]
    def transport(request):
        if request.method=="DELETE":
            return httpx.Response(204)
        obj=json.loads(request.content)
        payload={"records":[entry]}
        if not mcp:
            called.append(obj["operation"])
            return httpx.Response(200,json=payload)
        if obj["method"]=="initialize":
            return httpx.Response(200,headers={"Mcp-Session-Id":"session"},
                   json=dict(jsonrpc="2.0",id=obj["id"],result=dict(protocolVersion="2025-03-26")))
        if obj["method"]=="notifications/initialized":
            return httpx.Response(202)
        called.append(dict(find="search",open="read")[obj["params"]["name"]])
        return httpx.Response(200,json=dict(jsonrpc="2.0",id=obj["id"],result=dict(structuredContent=payload)))
    policy=tmp_path/"public-connectors.json"
    policy.write_text('{"allow_public":true}')
    policy.chmod(0o600)
    monkeypatch.setenv("GALPI_CONNECTORS_FILE",str(policy))
    monkeypatch.setattr(NetworkPolicy,"transport",lambda self,address:httpx.MockTransport(transport))
    app=website.private(tmp_path/"work",*site.models)
    host=website.Site.members(site.web.legacy,app,site.web.archive)
    phone=browsers(host)
    login(phone,password)
    assert not called
    m=site.models[1]
    path=_thread(phone,LUNA)
    m.replies=[action("search_in","remote",query="운영",collection="desk",source=None),
               action("read","exact",source="S1",start=1,count=1),"1층에서 운영합니다. [S1]"]
    tid=say(phone,path,"solar","도서관 운영 장소를 알려줘")
    assert called==["search","read"] and entry["body"] in str(result(m,"exact"))
    for route in [LUNA,SOLAR]:
        ref=route+"/turns/"+tid+"/references/1"
        assert phone.get(ref).json()["excerpt"]==entry["body"]
    entry["version"]="v4"
    assert phone.get(ref).status_code==404
    assert called==["search","read","read","read","read"]
    before=len(called)
    # The text of an answer derived from a source enabled only on Solar
    # must not become input for Luna, even after legacy sharing is enabled.
    assert phone.post(SOLAR+'/account/share-previous').is_success
    cross=site.models[0]
    cross.replies=[action("read","outside_read",source=tid,start=1,count=1),"done"]
    say(phone,path,'luna','계속해 줘')
    assert 'error' in result(cross,"outside_read")
    assert "1층에서 운영합니다" not in str(cross.inputs)
    assert len(called)==before
    other=browsers(host)
    register(other,SECOND)
    for user,provider in ((phone,"luna"), (other,"solar")):
        current=site.models[provider=="solar"]
        current.replies=[action("search_in","outside",query="운영",collection="desk",source=None),"done"]
        say(user,_thread(user,LUNA),provider,"운영 장소는?")
        assert len(called)==before
        assert entry["body"] not in str(current.inputs[-1])
    with host.db() as db:
        assert not db.execute("SELECT 1 FROM blocks WHERE strpos(body,?) > 0",(entry["body"],)).fetchone()


def test_private_inputs_retain_consent_on_reply_and_edit(browsers,site):
    uid=legacy_login(site)
    sid=upload(site,SOLAR,'legacy source confidential','old1.txt')
    send(site,_thread(site,SOLAR),'old question',files=[sid],use_attached=True)
    mid=site.put(SOLAR+'/memories/new',json=dict(body='write regular prose',scope='global',confirmed=True)).json()['id']
    c=browsers()
    c.cookies.set(web_access.COOKIE,site.cookies.get(web_access.COOKIE),domain='galpi.test')
    register(c,link=True)
    new=c.put(SOLAR+'/memories/'+mid,json=dict(body='use numbered lists',scope='global',confirmed=True)).json()['id']
    luna,solar=site.models
    path=_thread(c,SOLAR)
    solar.replies=['legacy derived data']
    t=say(c,path,'solar','summary',files=[sid])
    assert 'legacy source confidential' in str(solar.inputs[-1])
    o=shared.principal(uid,'luna',c.web.models.allowed)
    with c.web.db() as db:
        assert {new,t,sid} <= shared.blocked(db,o,'luna')
    luna.replies=[action('read','prior',source=t,start=1,count=1),'done']
    say(c,path,'luna','이어서')
    assert 'error' in result(luna,'prior')
    assert 'legacy derived data' not in str(luna.inputs) and 'use numbered lists' not in str(luna.inputs)
    assert c.post(LUNA+'/account/share-previous').is_success
    say(c,path,'luna','계속해')
    assert 'legacy derived data' in str(luna.inputs[-1]) and 'use numbered lists' in str(luna.inputs[-1])


def test_member_omits_retired_preference_but_keeps_work_cross_device(browsers,site):
    from tests.galpi.test_personal import change
    pc,phone=browsers(),browsers()
    login(phone,register(pc))
    luna,solar=site.models
    path=_thread(pc,SOLAR)
    preference='앞으로 초록색 표지를 사용해'
    solar.replies=[change(preference,'save',kind='preference_all_work'),'표지 색을 기억했습니다.']
    t=say(pc,path,'solar',preference+'\n하반기 사업비는 782만 원')
    m,=phone.get(LUNA+'/memories').json()
    assert phone.delete(LUNA+'/memories/'+m['id']).is_success
    luna.replies=[action('read','retired',source=t,start=1,count=1),'done']
    say(phone,path,'luna','사업비를 알려 줘')
    assert '782만 원' in str(luna.inputs[0])
    assert '초록색' not in str(luna.inputs)
    assert 'error' in result(luna,'retired')


def test_anchor_in_draft_budget_and_latest_version(browsers,site):
    c=browsers()
    register(c)
    luna,solar=site.models
    path=_thread(c,SOLAR)
    d1=upload(c,SOLAR,'Before D-62 original edition','initiative.txt')
    solar.replies=['초록별센터 운영 계획\n'+'참고문장 '*700]
    say(c,path,'solar','첨부에 있는 방안을 구체화해 줘',files=[d1])
    say(c,path,'solar','개소일을 8월 1일로 정정해 줘')
    for line in ['예산 범위는 유지해','둘째 문단을 축약해 줘','셋째 항목은 삭제','기간은 한 달 연장해']:
        solar.replies=['기존원고 '*600]
        say(c,path,'solar',line)
    d2=upload(c,SOLAR,'Latest D-77 new edition','initiative.txt')
    assert c.put(SOLAR+'/files/'+d2+'/permission',json={'enabled':True}).is_success
    say(c,_thread(c,LUNA),'luna','축구 규칙을 알려 줘')
    ask='지난번 초록별센터 방안을 수정해 줘'
    target=_thread(c,LUNA)
    tid=say(c,target,'luna',ask)
    v=next(r for r in references(luna) if "related_work" in r)
    assert '8월 1일' in str(v) and '기간은 한 달' in str(v) and '축구' not in str(v)
    latest,prior=[x for x in v['related_work'] if x.get('passages')]
    assert latest['source']==d2 and latest['latest_available'] and not latest['confirmed_applied']
    assert prior['source']==d1 and not prior['latest_available'] and prior['linked']
    assert 'D-77' in str(v) and '_address' not in str(v)
    rec=c.get(target).json()['turns'][-1]
    assert rec['id']==tid
    assert sorted(rec['receipts'][-1]['contextReferences'])==list(range(1,len(rec['refs'])+1))
    assert c.put(LUNA+'/files/'+d2+'/permission',json={'enabled':False}).is_success
    say(c,_thread(c,LUNA),'luna',ask)
    assert 'D-77' not in str(luna.inputs[-1])


@pytest.mark.parametrize("proof", ["S1","S2"])
def test_repeated_preference_can_reference_prior_wording_not_draft(browsers,site,proof):
    from tests.galpi.test_personal import change
    c=browsers()
    register(c)
    luna,solar=site.models
    original="금액 단위는 만원으로 맞춰 줘"
    latest="다른 업무에서도 금액 단위를 만원으로 통일해 줘"
    solar.replies=['만원을 사용하겠습니다.']
    first=say(c,_thread(c,SOLAR),'solar',original)
    luna.replies=[change(latest,"repeat",proof,"preference_all_work"),"반영"]
    t=say(c,_thread(c,LUNA),'luna','지난번처럼 '+latest)
    entries=c.get(SOLAR+'/memories').json()
    if proof=='S1':
        m,=entries
        assert m['body']==latest and m['basis']==[first] and m['source']==t
        assert c.delete(SOLAR+'/memories/'+m['id']).is_success
        say(c,_thread(c,SOLAR),'solar','지난번 금액의 단위를 알려줘')
        assert original not in str(solar.inputs[-1]) and latest not in str(solar.inputs[-1])
    else:
        assert entries==[] and 'error' in result(luna,'m')


def test_explicit_correction_in_other_chat_without_project_name(browsers,site):
    from tests.galpi.test_personal import change
    c=browsers()
    register(c)
    luna,solar=site.models
    original="솔바람도서관 개관식 날짜는 9월 1일로 정해졌어"
    solar.replies=[change(original,kind="adopt"),"기록"]
    say(c,_thread(c,SOLAR),'solar',original)
    m,=c.get(LUNA+'/memories').json()
    latest="안전 점검 때문에 9월 15일로 늦춰 확정했어"
    luna.replies=[change(latest,"update",m["id"],"adopt"),"기록"]
    say(c,_thread(c,LUNA),'luna','지난번 개관식 날짜를 정정해. '+latest)
    say(c,_thread(c,SOLAR),'solar','솔바람도서관 일정을 정리해 줘')
    context=next(x['related_work'] for x in references(solar) if 'related_work' in x)
    active=[x for x in context if x.get('confirmed_action')]
    assert len(active)==1 and latest in active[0]['text'] and active[0]['confirmed_action']['action']=='correct'
    assert active[0]['confirmed_action']['supersedes']==m['id']


def test_deleted_memory_is_not_recalled_through_earlier_answer_echo(browsers,site):
    c=browsers()
    register(c)
    luna,solar=site.models
    value="예산 단위는 십만 원으로 고정"
    mid=c.put(SOLAR+'/memories/new',json=dict(body=value,scope='global',confirmed=True)).json()['id']
    path=_thread(c,LUNA)
    luna.replies=[value+' [S1]']
    t=say(c,path,'luna','주민 축제 예산 표기 방식 알려줘')
    assert c.delete(SOLAR+'/memories/'+mid).is_success
    say(c,path,'solar','기획회의는 언제 열까')
    assert '주민 축제' in str(solar.inputs[-1])
    assert value not in str(solar.inputs[-1])
    solar.replies=[action('read','repeat',source=t,start=1,count=1),'끝']
    say(c,_thread(c,SOLAR),'solar','지난번 주민 축제 예산 표기 방식은?')
    assert value not in str(solar.inputs[-1])
    assert 'error' in result(solar,'repeat')
    assert value in str(c.get(path).json())  # originals still visible locally


def test_optional_fact_does_not_wait_on_cold_encoder_but_still_falls_back(browsers,site,monkeypatch):
    from galpi.core.indexing import HistoryIndex
    from galpi import personal
    from tests.galpi.test_personal import change
    pc, phone = browsers(), browsers()
    login(phone, register(pc))
    luna, solar = site.models
    fact = '독서실은 목요일 오전 9시에 운영을 시작해'
    luna.replies = [change(fact, kind="fact"), "알겠습니다."]
    say(pc, _thread(pc,LUNA), "luna", fact+" 기억해 줘.")
    calls = []
    rank = personal.record_order
    def observe(*args, **kwargs):
        calls.append(kwargs.get("dense", True))
        return rank(*args, **kwargs)
    monkeypatch.setattr(HistoryIndex, 'cold_encoder', property(lambda self: True))
    monkeypatch.setattr(personal, 'record_order', observe)
    say(phone, _thread(phone,SOLAR), "solar", "독서실 언제 열지?")
    assert calls == [False] and fact in str(solar.inputs[-1])
    calls.clear()
    say(phone, _thread(phone,SOLAR), "solar", "공부방 개관 시각은?")
    assert calls == [False, True]
    calls.clear()
    monkeypatch.setattr(HistoryIndex, 'cold_encoder', property(lambda self: False))
    say(phone, _thread(phone,SOLAR), "solar", "독서실 일정")
    assert calls == [True] and fact in str(solar.inputs[-1])


def test_unread_work_across_devices_and_models(browsers, site):
    pc, phone, other = browsers(), browsers(), browsers()
    login(phone, register(pc))
    register(other, SECOND)
    path = _thread(pc, LUNA)
    site.models[0].replies = ["원문 답변", "최신 답변"]

    def activity(c):
        return c.get(SIDEBAR, headers={"X-Sidebar-Pages": "1"}).json()["activity"]

    def seen(c, tid):
        return c.post(SOLAR + "/runs/" + tid + "/seen")

    first = say(pc, path, "luna", "계획 검토")
    entry, = activity(phone)
    assert entry["head"] == first and entry["head_status"] == "completed"
    assert entry["kind"] == "answer" and "원문 답변" not in str(entry)
    assert activity(other) == [] and not seen(other, first).is_success
    second = say(pc, path, "luna", "후속 작업", target=first)
    assert seen(phone, first).is_success
    assert [row["head"] for row in activity(pc)] == [second]
    assert seen(phone, second).is_success and seen(pc, second).is_success
    assert activity(pc) == []

    site.models[1].replies = ["정리한 결과"]
    report = _thread(phone, SOLAR)
    third = say(phone, report, "solar", "자료 정리")
    assert activity(pc)[0]["head"] == third
    assert phone.delete(report).is_success
    assert activity(pc) == []
    assert phone.post(report + "/restore").is_success
    assert activity(pc) == []


def test_auto_report_does_not_publish_text_in_notifications(browsers, site):
    pc, phone = browsers(), browsers()
    login(phone, register(pc))
    model = site.models[0]
    from tests.galpi.test_tool_market import publications
    model.replies = [
        action("writing_method", "method1", method=publications(pc)["보고서"]["id"]),
        "가상 초안", "## 이용 계획\n\n□ **실행**\n\n○ 대안 시행",
    ]
    path = _thread(pc, LUNA)
    tid = say(pc, path, "luna", "기획보고서를 작성해 줘", writing_mode="auto")
    activity = phone.get(SIDEBAR, headers={"X-Sidebar-Pages":"1"}).json()["activity"]
    assert len(activity) == 1 and activity[0]["head"] == tid
    assert activity[0]["kind"] == "policy_format"
    assert "대안 시행" not in str(activity) and "가상 초안" not in str(activity)
    assert len(model.inputs) == 3


@pytest.mark.parametrize("renamed", [False, True])
def test_interrupted_opening_title_and_recall(browsers, site, renamed):
    pc = browsers()
    register(pc)
    path = _thread(pc)
    luna, solar = site.models
    luna.replies = ["draft"]
    stopped = say(pc, path, "luna", "야외 음악회 준비 60명")
    with pc.web.db() as db:
        db.execute("update turns set status='cancelled',answer='' where id=?", (stopped,))
        if renamed:
            db.execute("update chats set title=? where head=?", ("문화 행사", stopped))
    solar.replies = ["80명 기준 계획안"]
    current = say(pc, path, "solar", "야외 음악회 준비 80명")
    chat = pc.get(path).json()
    assert chat["title"] == ("문화 행사" if renamed else "야외 음악회 준비 80명")
    assert [t["status"] for t in chat["turns"]] == ["cancelled", "completed"]
    luna.replies = ["draft"]
    say(pc, _thread(pc), "luna", "지난번 야외 음악회 준비 인원은?")
    supplied = str(luna.inputs[-1])
    assert current in supplied and "80명" in supplied and "60명" not in supplied
    assert "1번째 문답" not in supplied


def test_named_file_can_outrank_earlier_unanswered_question(browsers,site):
    c=browsers()
    register(c)
    source=upload(c,LUNA,"survey note 8572","orchard_census.txt")
    prompt="orchard census planning process lead department reference number"
    model=site.models[0]
    endpoint=SOLAR+"/files/"+source
    for enabled in (False,True):
        assert c.put(endpoint+"/permission",json={"enabled":enabled}).is_success
        model.replies=["survey note 8572" if enabled else "unknown"]
        say(c,_thread(c,LUNA),"luna",prompt)
        assert ("survey note 8572" in str(model.inputs[-1])) == enabled
    assert c.delete(endpoint).is_success
    say(c,_thread(c,LUNA),"luna",prompt)
    assert "survey note 8572" not in str(model.inputs[-1])


def test_weak_substring_overlap_does_not_link_an_unrelated_file(browsers,site):
    c=browsers()
    register(c)
    wrong=upload(c,LUNA,"회의실 담당 부서는 총무과입니다. 좌석번호 732")
    right=upload(c,LUNA,"회의 담당 부서는 시설과입니다. 안건번호 815")
    path=_thread(c,LUNA)
    tid=say(c,path,"luna","협의 회의 담당자와 부서 두 항목만 표로 정리해 줘")
    packet=str(site.models[0].inputs[-1])
    assert "안건번호 815" in packet and "좌석번호 732" not in packet
    assert c.put(SOLAR+"/files/"+wrong+"/permission",json={"enabled":False}).is_success
    assert right in {ref["source"] for ref in c.get(path).json()["turns"][-1]["refs"]}
    with c.web.db() as db:
        assert db.execute("SELECT epoch FROM turns WHERE id=?",(tid,)).fetchone()[0]>=0


def test_uncited_search_and_descendant_retired_without_revoking_unrelated(browsers,site):
    from galpi.file_access import editor_allowed
    c=browsers()
    register(c)
    doc=upload(c,LUNA,"orchard approved 413")
    path=_thread(c,LUNA)
    independent=say(c,path,"luna","Hello")
    provider=site.models[0]
    provider.replies=[action("read","read-material",source=doc,start=1,count=1),"orchard confidential"]
    origin=say(c,path,"luna","read orchard")
    assert "orchard approved" in str(result(provider,"read-material"))
    child=say(c,path,"luna","shorten")
    assert c.put(SOLAR+"/files/"+doc+"/permission",json={"enabled":False}).is_success
    with c.web.db() as db:
        owner=db.execute("SELECT owner FROM turns WHERE id=?",(origin,)).fetchone()[0]
        assert editor_allowed(db,owner,independent)
        for tid in (origin,child):
            assert not editor_allowed(db,owner,tid)
            assert db.execute("SELECT 1 FROM items WHERE turn=?",(tid,)).fetchone() is None
    assert c.put(SOLAR+"/files/"+doc+"/permission",json={"enabled":True}).is_success
    with c.web.db() as db:
        assert editor_allowed(db,owner,child)
        assert db.execute("SELECT epoch FROM turns WHERE id=?",(child,)).fetchone()[0]<0


def test_workspace_sort_across_devices_and_models(browsers, site):
    pc, phone, other = browsers(), browsers(), browsers()
    login(phone, register(pc))
    register(other, SECOND)
    base = LUNA + "/workspaces"
    a, b, c = [pc.post(base, json={"title": title}).json()["name"] for title in ("A", "B", "C")]
    move = {"workspace": a, "anchor": c, "after": True}
    assert other.put(base + "/order", json=move).status_code == 404
    assert pc.put(base + "/order", json=move).is_success
    assert pc.put(base, json={"workspace": b, "title": "Z"}).is_success
    assert [s["name"] for s in phone.get(SOLAR + "/workspaces").json()] == [b, c, a]
    assert pc.put(base + "/order", json=dict(move, anchor=b, after=False)).is_success
    assert pc.request("DELETE", base, json={"workspace": b}).is_success
    assert pc.put(base + "/order", json=dict(move, anchor=b)).status_code == 404
    assert [s["name"] for s in phone.get(SOLAR + "/workspaces").json()] == [a, c]


def test_legacy_section_and_same_title_workspace_stay_separate(browsers,site):
    pc=browsers()
    register(pc)
    path=_thread(pc,SOLAR)
    cid=path.split('/')[-1]
    say(pc,path,'solar','private planning')
    old=pc.post(LUNA+'/workspaces',json={'title':'기획'}).json()['name']
    key=web_access.key("sidebar",pc.headers["X-Galpi-Workspace"])
    with site.web.db() as db:
        db.execute("INSERT INTO settings VALUES (?,?) ON CONFLICT(name) DO UPDATE SET value=excluded.value",(key,json.dumps(dict(
            version=3,projects=[dict(id='Pold',title='기획',collapsed=True)],manual=['Pold']))))
        db.execute("UPDATE chat_nav SET section='Pold' WHERE chat=?",(cid,))
    result=pc.get(SIDEBAR).json()
    assert result==pc.get(SIDEBAR).json()
    new,existing=result["projects"]
    assert existing["space"]==old and new["space"]!=old
    assert new["title"]=="기획 (2)" and new["collapsed"]
    assert result["chats"][0]['project']==new["id"]==result["manual"][0]
    assert not pc.get(LUNA+'/workspace-hub',params={'workspace':old}).json()['chats']
    child=pc.post(LUNA+'/workspaces',json={'title':'하위','parent':old}).json()['name']
    assert next(p for p in pc.get(SIDEBAR).json()['projects'] if p['space']==child)['parent']==existing['id']
    assert pc.put(LUNA+'/workspaces',json={'workspace':old,'title':'새 이름'}).is_success
    assert next(p for p in pc.get(SIDEBAR).json()['projects'] if p['id']==existing['id'])['title']=='새 이름'


def test_interrupted_answer_resumes_once_with_explicit_approval(browsers, site, monkeypatch):
    from galpi.backend import runs
    import asyncio
    import threading

    pc, phone = browsers(), browsers()
    login(phone, register(pc))
    path = _thread(pc)
    model = site.models[0]
    reached, release = threading.Event(), threading.Event()

    async def stall(*args):
        yield "delta", "저장된 앞부분"
        reached.set()
        await asyncio.to_thread(release.wait, 10)
        yield "delta", "뒤늦은 결과"

    from concurrent.futures import ThreadPoolExecutor
    with monkeypatch.context() as patch, ThreadPoolExecutor(1) as pool:
        patch.setattr(model, "stream", stall)
        job = pool.submit(pc.post, path + "/send", json=dict(text="준비 절차", approve=True, model="luna"))
        try:
            assert reached.wait(5)
            turn = phone.get(path).json()["turns"][-1]
            assert turn["answer"] == "저장된 앞부분"
            tid = turn["id"]
            data = dict(text="나머지만 이어서 작성", approve=True, parent=tid, resume_of=tid, model="luna")
            assert phone.post(path+"/send", json=data).status_code == 409
            with phone.web.db() as db:
                db.execute("UPDATE run_leases SET expires=0 WHERE turn=?", (tid,))
            runs.heartbeat(phone.web.work.state.store, "survivor")
        finally:
            release.set()
        job.result().raise_for_status()
    recovered = phone.get(path).json()["turns"][-1]
    assert recovered["answer"] == "저장된 앞부분" and recovered["status"] == "interrupted"
    assert phone.post(path+"/send", json=dict(data,approve=False)).status_code == 403
    assert phone.post(path+"/send", json=dict(data,model="solar")).status_code == 409
    with phone.web.db() as db:
        db.execute("INSERT INTO withheld(owner,turn) SELECT owner,id FROM turns WHERE id=?", (tid,))
    assert phone.post(path+"/send", json=data).status_code == 409
    with phone.web.db() as db:
        db.execute("DELETE FROM withheld WHERE turn=?", (tid,))
    assert not model.inputs
    model.replies = ["나머지 결과"]
    phone.post(path+"/send", json=data).raise_for_status()
    assert len(model.inputs) == 1
    assert "저장된 앞부분" in str(model.inputs) and "준비 절차" in str(model.inputs)
    assert phone.post(path+"/send", json=data).status_code == 409
    assert len(model.inputs) == 1


def test_missing_attachment_recovers_without_reupload(browsers, site):
    pc = browsers()
    register(pc)
    sid = upload(pc, LUNA, "synthetic")
    url = LUNA + "/files/" + sid + "/download"
    folder = site.web.work.state.store.file_dir
    offline = folder.with_name("offline")
    folder.rename(offline)
    try:
        for headers in ({}, {"Range": "bytes=0-2"}):
            assert pc.get(url, headers=headers).status_code == 503
    finally:
        offline.rename(folder)
    assert pc.get(url).content == b"synthetic"


@pytest.mark.parametrize("marked",[True,False])
def test_stopped_visible_fragment_on_model_switch(browsers,site,marked):
    c=browsers()
    register(c)
    first,second=site.models
    path=_thread(c,LUNA)
    first.replies=["PUBLIC_FRAGMENT_372"]
    prior=say(c,path,"luna","합성 질문")
    with c.web.db() as db:
        db.execute("UPDATE turns SET status='cancelled',receipts=? WHERE id=?",
                   ('[{"operation":"visible_fragment"}]' if marked else '[]',prior))
        c.web.work.state.store.add_items(db,prior,"output",[{"type":"reasoning","encrypted_content":"PRIVATE_348"}])
    second.replies=["검증"]
    say(c,path,"solar","앞의 내용은?")
    assert ("PUBLIC_FRAGMENT_372" in str(second.inputs)) == marked
    assert "PRIVATE_348" not in str(second.inputs)


def test_terminal_event_does_not_wait_for_transport_trailer():
    import asyncio
    from galpi.core.engine import Run
    async def run():
        async def events():
            yield "response", {"status":"completed"}
            await asyncio.sleep(30)
        result,_,_=await asyncio.wait_for(Run.consume_stream(object.__new__(Run),events(),False),1)
        assert result["status"]=="completed"
    asyncio.run(run())


def test_stop_press_release_then_summarize(browsers, site, monkeypatch, capsys):
    import asyncio
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from tests.galpi.test_policy_stages import selected

    c=browsers()
    register(c)
    path=_thread(c,LUNA)
    first,second=site.models
    entered=Event()

    async def stall(*args, **kwargs):
        yield "delta","가상청사 냉방 중단 9시부터 12시까지"
        entered.set()
        await asyncio.sleep(15)
        yield "delta","LATE_TEXT"

    monkeypatch.setattr(first,"stream",stall)
    with ThreadPoolExecutor(1) as pool:
        job=pool.submit(c.post,path+'/send',json=dict(text="가상청사 보도자료",model="luna",
            approve=True,auto_tools=True,onedit=selected("press-release")))
        assert entered.wait(6), job.result().text[:200]
        tid=c.get(path).json()["head"]
        c.post(LUNA+'/runs/'+tid+'/stop').raise_for_status()
        assert '"cancelled"' in job.result(timeout=4).text
    from tests.galpi.test_chat_latency import samples
    row, = samples(capsys)
    assert row["termination"]=="client_stop" and row["missingUsage"]==1
    saved=c.get(path).json()["turns"][-1]
    assert saved["answer"]=="가상청사 냉방 중단 9시부터 12시까지"
    second.replies=["요약"]
    say(c,path,"solar","한 줄로 요약해 줘")
    assert saved["answer"] in str(second.inputs)
    assert "LATE_TEXT" not in str(second.inputs)
