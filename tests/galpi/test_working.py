"""A proposal is valid only for a fresh native pin and a visible original."""
import json
import pytest

from tests.core.test_app import send
from galpi.backend.store import digest, dump
from galpi.onedit.policy import ms
from tests.galpi.test_onedit import api, isolated, create, post

NOTE = ('참가 대상과 준비물은 현장에 비치된 안내에서 확인할 수 있고 참여한 모든 분께는 각자 선택한 활동에 따라 한 개의 체험 도구와 안내문을 함께 드릴 예정입니다. '
        '참여 신청은 온라인 또는 방문으로 접수하며, 문자 발송은 목요일 열한 시에 마칩니다.')
FIX = dict(ref='F1', replacement=NOTE.replace('목요일','금요일'))
ASK = '현재 문서에서 문자 발송일만 금요일로 바꿔줘.'


def linked(c):
    sid,gate,b=create(c)
    req=dict(sessionId=sid,binding=b)
    query=dict(kind='body',start=7,count=8)
    post(c,'targets',**req,method='listTargets',query=query).raise_for_status()
    assert gate('listTargets',binding=b,targetRequest=query)
    body=dict(start=7,more=False,entries=[dict(page=1,cell=None,text=NOTE,bold=False)])
    cell=dict(start=1,more=False,entries=[dict(page=1,text='마을',bold=True,
              cell=dict(row=1,column=2,rowSpan=2,columnSpan=1))])
    return req,gate,dict(req,transfer=True,mode='working',body=body,cell=cell)


def read(start=1, count=1, **kw):
    return dict(type='function_call',call_id='read_copy',name='read',
                arguments=dump(dict(source='working',start=start,count=count,**kw)))


def request(c,ctx,replies):
    c.model.replies=replies
    data=dict(parent=c.get(c.chat).json()['head'],text=ASK,approve=True,onedit=ctx)
    res=c.post(c.chat+'/send',json=data)
    res.raise_for_status()
    events=[json.loads(l[6:]) for l in res.text.splitlines() if l.startswith('data: ')]
    return next(e['value'] for e in events if e['type']=='done')


def pin(c,req,gate,done):
    b=req['binding']
    for k,q in [('listTargets',dict(kind='body',start=7,count=1)),('pinTarget',dict(id='chosen'))]:
        post(c,'targets',**req,method=k,query=q).raise_for_status()
        assert gate(k,binding=b,targetRequest=q)
    assert gate('readSelection',binding=b)
    snap=dict(snapshotId="s1",targetId="t1",binding=b,selectionRevision=2,start=0,end=len(NOTE),
              expiresAt=ms()+60000,sourceSha256=digest(NOTE.encode()),formatDigest=digest(b"format"))
    return dict(req,turn=done['turn'],target=done['documentProposal'],snapshot=snap)


def test_linked_exact_read_then_pin_once(api):
    c=api
    req,gate,ctx=linked(c)
    done=request(c,ctx,[read(),dump(FIX)])
    assert done['status']=='completed' and done['documentProposal']==dict(ref='F1',kind='body',ordinal=7)
    first=dump(c.model.inputs[-2][-1])
    assert '목요일' not in first and 'working_copy' in first and 'created_from_turn' in first
    assert first.index('working_copy') < first.index(ASK)
    assert 'rowSpan' in first and 'columnSpan' in first
    assert not any(k in first for k in ('sessionId','mutationRevision','hostVersion','snapshot','formatDigest'))
    out=next(i for i in c.model.inputs[-1] if i.get('type')=='function_call_output')
    data=json.loads(out['output'])
    assert data['entries'][0]['text']==NOTE and data['next_read']['start']==2
    assert c.get(c.chat).json()['turns'][-1]['answer']==FIX['replacement']
    assert not gate('previewEdits',binding=req['binding'])
    p=pin(c,req,gate,done)
    for bad in (dict(turn='other'),dict(target=dict(p['target'],ordinal=8)),
                dict(snapshot=dict(p['snapshot'],sourceSha256=digest(b'other'))),
                dict(snapshot=dict(p['snapshot'],expiresAt=ms()-1))):
        assert not post(c,'working-pin',**(p|bad)).is_success
    assert c.post('/api/onedit/working-pin',headers={'Authorization':c.other},json=p).status_code==403
    post(c,'working-pin',**p).raise_for_status()
    assert not post(c,'working-pin',**p).is_success
    assert gate('previewEdits',binding=req['binding'])
    assert gate('getState',binding=dict(req['binding'],mutationRevision=2))
    assert not gate('previewEdits',binding=req['binding'])


@pytest.mark.parametrize("kind", ["body", "cell"])
def test_exact_phrase_authorization_is_opaque_and_bound_to_one_window(api, kind):
    sid, gate, b = create(api)
    req = dict(sessionId=sid, binding=b, method="listTargets")
    page = dict(kind=kind, start=9, count=8)
    if kind == "cell":
        page["includeCellInfo"] = True
    query = dict(page, exactTextOnly=True)
    for change in (dict(exactText="원문"), dict(exactTextOnly=1), dict(exactTextOnly=False),
                   dict(count=9), dict(start=0)):
        assert not post(api, "targets", **req, query=query | change).is_success
    post(api, "targets", **req, query=query).raise_for_status()
    for wrong in (page, dict(query, start=1), dict(query, count=7), dict(query, exactText="원문"),
                  dict(query, exactTextOnly=1)):
        assert not gate("listTargets", binding=b, targetRequest=wrong)
    assert gate("listTargets", binding=b, targetRequest=query)
    assert not gate("listTargets", binding=b, targetRequest=query)
    assert not gate("previewEdits", binding=b)


@pytest.mark.parametrize('calls',[[],[read(2)],[read(True)],[read(count=31)],[read(changed=True)]])
def test_preview_excerpt_or_another_target_is_not_a_read(api,calls):
    req,gate,ctx=linked(api)
    done=request(api,ctx,calls+[dump(FIX)])
    assert done['status']=='incomplete' and not done.get('documentProposal')
    assert not gate('previewEdits',binding=req['binding'])


@pytest.mark.parametrize('reply',['목요일입니다.',dump({'date':'목요일'})])
def test_working_question_is_not_an_edit_or_persistent_context(api,reply):
    req,gate,ctx=linked(api)
    data=dict(text=ASK,approve=True,parent=api.get(api.chat).json()['head'])
    for change in [{'transfer':False},{'body':dict(ctx['body'],start=True)},{'origin':'other'}]:
        assert not api.post(api.chat+'/send',json=dict(data,onedit=ctx|change)).is_success
    done=request(api,ctx,[read(),reply])
    assert done['status']=='completed' and not done['documentProposal']
    assert not gate('previewEdits',binding=req['binding'])
    send(api,api.chat,'일반 질문')
    assert 'working_copy' not in dump(api.model.inputs[-1]) and NOTE not in dump(api.model.inputs[-1])


def test_head_change_invalidates_unconfirmed_target(api):
    req,gate,ctx=linked(api)
    done=request(api,ctx,[read(),dump(FIX)])
    p=pin(api,req,gate,done)
    send(api,api.chat,'이제 다른 내용을 쓰려고 해.')
    assert not post(api,'working-pin',**p).is_success
    assert not gate('previewEdits',binding=req['binding'])


def approved_edit(api):
    req, gate, ctx = linked(api)
    done = request(api, ctx, [read(), dump(FIX)])
    details = pin(api, req, gate, done)
    post(api, "working-pin", **details).raise_for_status()
    assert gate("previewEdits", binding=req["binding"])
    snap = details["snapshot"]
    preview = dict(proposalId="test", previewDigest="b"*64, expiresAt=ms()+50000,
                   before=NOTE, after=FIX["replacement"],
                   **{k: snap[k] for k in ("targetId", "sourceSha256", "formatDigest")})
    for change in (dict(targetId="different"), dict(before="old"), dict(after="other")):
        assert not post(api, "review", **req, kind="edit", preview={**preview, **change}).is_success
    review = post(api, "review", **req, kind="edit", preview=preview).json()
    op = dict(id=review["operationId"], kind="applyProposal", phase="authorize-write")
    assert not gate("applyProposal", binding=req["binding"], operation=op)
    assert not post(api, "approve", **req, **review, confirmed=False).is_success
    proof = post(api, "approve", **req, **review, confirmed=True).json()
    assert not post(api, "approve", **req, **review, confirmed=True).is_success
    auth = dict(binding=req["binding"], operation=op, approval=proof)
    return gate, auth, dict(**req, reviewId=review["reviewId"], operationId=review["operationId"])


@pytest.mark.parametrize("advance", [False, True])
def test_approval_matches_the_preview_and_still_requires_the_same_head(api, advance):
    gate, auth, discard = approved_edit(api)
    if advance:
        send(api, api.chat, "먼저 새로운 대화를 이어 가자.")
    assert gate("applyProposal", **auth) is (not advance)
    post(api, "discard", **discard).raise_for_status()
    assert not gate("applyProposal", **auth)
    if not advance:
        # An applied operation must finish resyncing before a new memo is allowed.
        assert not gate("editMemo", binding=auth["binding"])


def test_resync_after_approval_releases_only_this_unused_write(api):
    gate, auth, discard = approved_edit(api)
    current = auth["binding"]
    for wrong in [dict(operationId="another"), dict(reviewId="other"),
                  dict(binding=dict(current, mutationRevision=current["mutationRevision"] + 1))]:
        post(api, "discard", **(discard | wrong))
        assert not gate("editMemo", binding=current)
    post(api, "discard", **discard).raise_for_status()
    assert gate("editMemo", binding=current)
    assert not gate("applyProposal", **auth)


@pytest.mark.parametrize("change", [
    dict(ref="F10"), dict(replacement=NOTE), dict(replacement="첫 줄\n두 번째 줄"),
    dict(replacement=""), dict(replacement="x"*4001), dict(targetId="other"),
    dict(approval=True), dict(binding={"version": 1}),
])
def test_invalid_or_overreaching_proposals_have_no_permission(api, change):
    req, gate, ctx = linked(api)
    done = request(api, ctx, [read(), dump({**FIX, **change})])
    assert done["status"] == "incomplete" and done["error"] == "editor_unknown_target"
    assert not gate("previewEdits", binding=req["binding"])
    assert not gate("applyProposal", binding=req["binding"])


def test_small_working_directory_preserves_complete_short_paragraph(api):
    _,_,ctx=linked(api)
    note='참여 신청은 온라인 또는 방문으로 접수하며, 문자 발송은 목요일 열한 시에 마칩니다.'
    ctx['body']['entries'][0]['text']=note
    done=request(api,ctx,[dump(dict(FIX,replacement=note.replace('목요일','금요일')))])
    assert done['documentProposal']==dict(ref='F1',kind='body',ordinal=7)
    assert note in dump(api.model.inputs[-1][-1])


def test_single_fenced_value_is_not_prose_and_no_double_proposals(api):
    req,gate,ctx=linked(api)
    block='\x60\x60\x60json\n'+dump(FIX)+'\n\x60\x60\x60'
    done=request(api,ctx,[read(),'확인했습니다.\n\n'+block+'\n\n승인이 필요합니다.'])
    p=pin(api,req,gate,done)
    assert post(api,'working-pin',**p).json()=={'replacement':FIX['replacement']}
    assert api.get(api.chat).json()['turns'][-1]['answer']=='확인했습니다.\n\n'+FIX['replacement']+'\n\n승인이 필요합니다.'
    from galpi.onedit.working import finish
    text=block+'\n\n'+block
    assert finish({},text)==text


def test_working_empty_and_unknown_are_distinct(api):
    _, _, ctx = linked(api)
    entry = ctx["cell"]["entries"][0]
    entry.update(text="", bold=False)
    ctx["cell"]["entries"].append(dict(entry, text=None, cell=dict(entry["cell"], column=3)))
    done = request(api, ctx, [read(2, 2), "확인 완료"])
    assert done["status"] == "completed"
    out = next(i for i in api.model.inputs[-1] if i.get("type") == "function_call_output")
    blank, unknown = json.loads(out["output"])["entries"]
    assert blank["empty"] and not blank["editable"] and blank["text"] == ""
    assert unknown["unavailable"] and "empty" not in unknown and unknown["text"] is None
    receipt = api.get(api.chat).json()["turns"][-1]["receipts"][-1]
    assert receipt["documentStart"] == {"body": 7, "cell": 1}


def test_previous_scope_is_only_metadata_of_immediate_same_working_copy(api):
    _, _, ctx = linked(api)
    assert request(api, ctx, ["앞 조회 완료"])["status"] == "completed"
    ctx["body"].update(start=1, entries=[dict(page=1, cell=None, text="새 위치", bold=False)])
    assert request(api, ctx, ["조회 완료"])["status"] == "completed"
    from galpi.core.context import BOUNDARY
    current = next(record["current_document"]
                   for item in api.model.inputs[-1][-1]["content"] if item["text"].startswith(BOUNDARY)
                   for record in json.loads(item["text"][len(BOUNDARY):]) if "current_document" in record)
    assert current["previous_scope"]["body"] == dict(start=7, count=1, more=False)
    assert current["scope"]["body"]["start"] == 1
    assert "목요일" not in dump(current)


def test_inherited_memory_reference_does_not_cancel_working_copy(api):
    from tests.galpi.test_personal_continuity import save
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    import asyncio

    mid = save(api, "보라별 행사 질문은 표로 정리")
    _, _, ctx = linked(api)
    assert any(r["source"] == mid for r in api.get(api.chat).json()["turns"][-1]["refs"])
    stream = api.model.stream
    started, deleted = Event(), Event()

    async def pause(*args):
        assert "보라별" not in dump(args[0])
        started.set()
        while not deleted.is_set():
            await asyncio.sleep(.01)
        async for item in stream(*args):
            yield item

    api.model.stream = pause
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(request, api, ctx, ["완료"])
        try:
            assert started.wait(8)
            api.delete("/api/memories/"+mid).raise_for_status()
        finally:
            deleted.set()
        assert pending.result(timeout=8)["status"] == "completed"


def test_literal_edit_only_when_entire_paragraph_matches():
    from galpi.onedit.working import finish
    q = "문서에서 5월 16일을 5월 19일로 바꿔 줘. 날짜만 수정해."
    before = "5월 16일 교육 3회"
    after = "5월 19일 교육 3회"
    scope = {"body":dict(start=1,more=False)}
    ticket = {}
    context = dict(data=dict(scope=scope,entries=[dict(ref="F1",kind="body",ordinal=1)]),
                   _original={"F1":before},_known={"F1"},_ticket=ticket)
    assert finish(context, "예시 "+after,q) == "예시 "+after and not ticket
    assert finish(context, dump(dict(ref="F1",replacement="5월 19일 교육 4회")),q) is None
    assert not ticket
    scope["body"]["more"] = True
    assert finish(context,after,q)==after and not ticket
    scope["body"]["more"] = False
    assert finish(context,after,q)==after and ticket["replacement"]==after
