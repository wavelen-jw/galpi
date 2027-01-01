"""Request-scoped attachment selection, including attempted tool follow-ups."""
import pytest
from tests.galpi.test_accounts import browsers, register  # noqa: F401
from tests.galpi.test_website import site, _thread, LUNA  # noqa: F401
from tests.galpi.test_account_continuity import say, upload

import galpi
from galpi.backend.store import dump
from tests.core.test_app import Recorder, send
from tests.galpi.test_application import action, opened, result


@pytest.mark.parametrize("selected", [False, True])
def test_only_current_attachments(tmp_path, monkeypatch, selected):
    monkeypatch.setenv("CHATNEXT_EMBEDDING", "lexical")
    model = Recorder()
    with opened(galpi.create_app(tmp_path/"app", model)) as (c, _, _, chat):
        def upload(name, body):
            return c.post("/api/files", content=body.encode(), headers={
                "X-Filename": name+".txt", "X-Reuse-Identical":"1"}).json()["id"]

        old = upload("prior91", "접수번호 000831\n기한 2027년 1월 31일")
        c.put(f"/api/files/{old}/permission", json={"enabled":True}).raise_for_status()
        send(c, chat, "earlier813", files=[old], use_attached=True)
        chosen = upload("new92", "접수번호 009999")
        model.replies = [action("read","other",source=old,start=1,count=2),
                         action("search","all",query="접수번호"), "응답"]
        q = "이번 메시지에 첨부한 파일만 사용해 접수번호와 기한을 써 줘. 첨부가 없으면 첨부 없음만 답해."
        send(c, chat, q, files=[chosen] if selected else [], use_attached=True)
        for packet in model.inputs[1:]:
            wire = dump(packet)
            assert not any(v in wire for v in ("prior91", "000831", "2027년", "earlier813"))
            assert ("009999" in wire) == selected
        for key in ("other","all"):
            assert result(model,key)["error"] == "current_attachments_only"
        turn = c.get(chat).json()["turns"][-1]
        assert all(r["source"]==chosen for r in turn["refs"])
        assert bool(turn["refs"]) == selected
        send(c, chat, "앞서 첨부한 문서도 다시 확인해 줘.")
        assert "000831" in dump(model.inputs[-1])


@pytest.mark.parametrize("text,match", [
    ("이번 첨부파일만 사용해 줘.", True),
    ("첨부한 자료만으로 작성해.", True),
    ("첨부한 예산서만 읽고 표로 옮겨 줘.", True),
    ("첨부한 예산서만 읽지 말고 이전 자료도 참고해.", False),
    ("업무공간 자료는 사용하지 마.", True),
    ("첨부 문서만 참고하지 말고 다른 자료도 확인해.", False),
    ("첨부 파일만이 아니라 지난 보고서도 읽어 줘.", False),
    ("첨부자료와 과거 대화를 함께 비교해.", False),
    ("Use only the attached files.", True),
])
def test_source_limit_phrasing(text, match):
    from galpi.backend.request_models import _ATTACHMENTS_ONLY
    assert bool(_ATTACHMENTS_ONLY.search(text)) == match


@pytest.mark.parametrize("q,manual,auto", [
    ("이번 메시지에 적은 사실만 사용해. 이전 대화, 저장한 기억, 업무공간 파일은 검색하거나 참고하지 마.", False, False),
    ("가상 자료만으로 간부 보고서를 작성해.", False, True),
    ("보고서를 작성해.", True, True),
])
def test_current_turn_in_signed_in_chat(browsers, site, q, manual, auto):
    pc = browsers()
    register(pc)
    luna = site.models[0]
    path = _thread(pc, LUNA)
    doc = upload(pc, LUNA, 'orchard district 3819')
    pc.put(LUNA+'/memories/new',json=dict(body='prefer paired tables',scope='global',confirmed=True)).raise_for_status()
    luna.replies = ['old12345']
    say(pc, path, 'luna', 'orchard baseline', files=[doc])
    selection = []
    if auto:
        catalog = pc.post(LUNA+"/onedit/personal-list", json={}).json()["items"]
        report = next(item["key"] for item in catalog if item["title"] == "보고서")
        selection = [action("writing_method", "f", method=report), "새 초안"]
    tid = None
    for retry in (False, True):
        start = len(luna.inputs)
        luna.replies = selection + ['## 보고\n\n□ 검토']
        tid = say(pc,path,'luna',q,writing_mode='auto' if auto else 'off',
                  **({'retry_of':tid} if retry else {'current_only':manual,'onedit':{'mode':'working'}}))
        assert len(luna.inputs) - start == (3 if auto else 1)
        for packet in luna.inputs[start:]:
            assert not any(v in dump(packet) for v in ('orchard','3819','paired tables','old12345'))
        turn = pc.get(path).json()['turns'][-1]
        assert not turn['refs']
        timing = next(r for r in turn['receipts'] if 'generationSeconds' in r)
        assert 0 <= timing['contextSeconds'] <= timing['generationSeconds']
        assert 0 <= timing['toolSeconds'] <= timing['generationSeconds']
        assert any(r.get('currentOnly') for r in turn['receipts'])
    luna.replies = ['다시 확인']
    say(pc,path,'luna','orchard baseline 다시 확인')
    assert 'old12345' in dump(luna.inputs[-1])


def test_markdown_and_csv_citations_keep_separate_values(tmp_path,monkeypatch):
    monkeypatch.setenv("CHATNEXT_EMBEDDING", "lexical")
    model=Recorder()
    with opened(galpi.create_app(tmp_path/"app",model)) as (client,_,_,chat):
        ids=[]
        for filename,body in [("goal.md","# 교육 목표\n대상 37명"),("budget.csv","부서,예산\n운영과,8540")]:
            response=client.post("/api/files",content=body.encode(),headers={"X-Filename":filename})
            response.raise_for_status()
            ids.append(response.json()["id"])
        model.replies=["대상 37명 [S1], 운영과 예산 8540 [S2]"]
        send(client,chat,"첨부 자료만 참고하여 대상과 예산을 확인해 줘.", files=ids,use_attached=True)
        turn=client.get(chat).json()["turns"][-1]
        for sid,value in zip(ids,("37","8540")):
            assert value in dump(model.inputs[-1])
            assert value in turn["answer"]
            refs=[client.get(f"/api/turns/{turn['id']}/references/{index}").json()
                  for index,ref in enumerate(turn["refs"],1) if ref["source"]==sid]
            assert any(ref.get("source")==sid and value in ref.get("excerpt","") for ref in refs),refs
