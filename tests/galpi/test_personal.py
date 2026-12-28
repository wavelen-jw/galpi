"""Galpi personal use with a scripted primary model and temporary stores."""
from fastapi.testclient import TestClient

from tests.core.test_app import Recorder, send
from tests.core.test_indexing import drain, vectors
from galpi.backend.local import Local
from galpi.backend.store import dump
from galpi import create_app
from tests.galpi.test_application import action, opened, result
from tests.galpi.test_decisions import mark
from tests.galpi.test_onedit import api, isolated
from tests.galpi.test_workspace import chat, file, offline


def change(quote, operation="save", target=None, kind="preference", cid="m"):
    return action("personal_memory", cid, action=operation, quote=quote, kind=kind, record=target)


def memories(c):
    return c.get("/api/memories").json()


def local(p):
    backend = Local("http://127.0.0.1:1/v1", "offline")
    backend.stream = p.stream
    return backend


def test_remember_correct_forget_and_receipts(tmp_path):
    p = Recorder()
    with opened(create_app(tmp_path/"a", local(p))) as (c, st, owner, path):
        a, b = "항상 결론을 맨 앞에 둬", "앞으로는 근거를 먼저 적어줘"
        p.replies = [change(a), "기억했습니다."]
        origin = send(c, path, a + ". 나머지는 평소처럼.")
        saved, = memories(c)
        assert saved["body"] == a and saved["source"] == origin and saved["confirmed"]
        assert result(p,"m")["status"] == "on_completion"
        receipt = c.get(path).json()["turns"][-1]["receipts"][-1]
        assert receipt["memoryActions"] == ["save"]
        later = chat(c)
        p.replies = ["작성했습니다. [S1]"]
        t = send(c, later, "이메일을 작성해줘")
        assert a in dump(p.inputs[-1]) and "나머지는 평소처럼" not in dump(p.inputs[-1])
        ref = f"/api/turns/{t}/references/1"
        assert c.get(ref).json()["source"] == saved["id"]  # UI resolves it from /memories
        p.replies = [change(b,"update","S1"),"저장했습니다."]
        send(c, later, b)
        edited, = memories(c)
        assert edited["body"] == b and edited["id"] != saved["id"]
        assert c.get(ref).status_code == 404
        p.replies = [change("이 선호를 잊어줘","forget",edited["id"]), "삭제했습니다."]
        send(c, chat(c), "이 선호를 잊어줘")
        assert b in dump(p.inputs[-2]) and a not in dump(p.inputs[-2])
        assert not memories(c)
        p.replies = [action("search","check",query="맨 앞에"), "끝"]
        send(c, chat(c), "다시 확인해 줘")
        assert a not in dump(p.inputs[-1]) and b not in dump(p.inputs[-1])
        assert a in c.get(path).json()["turns"][0]["question"]  # chat itself is intact
        assert not vectors(st)


def test_writing_and_memory_share_the_final_receipt(api):
    api.model.replies = [action("writing_method","read1",method="press-release"),
                         change("일정은 항상 표로 적어줘"), "완료"]
    send(api,api.chat,"일정은 항상 표로 적어줘",writing_mode="auto")
    receipt = api.get(api.chat).json()["turns"][-1]["receipts"][-1]
    assert receipt["memoryActions"] == ["save"] and receipt["writingMode"] == "auto"
    assert receipt["writingSkill"]["key"] == "press-release"


def test_staging_invalid_quote_other_context_disabled_and_duplicate(tmp_path):
    p = Recorder()
    with opened(create_app(tmp_path/"a", p)) as (c, _, _, path):
        p.replies = [change("모델이 제안한 결정"),"완료"]
        send(c,path,"초안 하나 써줘")
        assert result(p,"m")["error"] == "literal_current_user_quote_required"
        assert not memories(c)
        p.replies = [change("세 문단을 선호합니다"),change("세 문단을 선호합니다",cid="d"),"완료"]
        send(c,path,"세 문단을 선호합니다")
        assert result(p,"d")["status"] == "already_remembered"
        pref, = memories(c)
        p.replies = [change("삭제해","forget","S999"),"확인"]
        send(c,path,"삭제해")
        assert result(p,"m")["error"] == "read_memory_before_changing"
        assert memories(c)[0]["id"] == pref["id"]
        c.put("/api/personalize",json={"enabled":False}).raise_for_status()
        send(c,chat(c),"선호 확인")
        assert pref["body"] not in dump(p.inputs[-1])
        c.delete("/api/memories/"+pref["id"]).raise_for_status()
        c.put("/api/personalize",json={"enabled":True}).raise_for_status()
        send(c,chat(c),"선호 확인")
        assert pref["body"] not in dump(p.inputs[-1]) and not memories(c)


def test_failed_final_answer_discards_staged_memory(tmp_path):
    p = Recorder()
    with opened(create_app(tmp_path/"a", p)) as (c, _, _, path):
        p.replies = [change("선호는 첫 줄 요약"), ""]
        res = c.post(path+"/send",json=dict(text="선호는 첫 줄 요약",approve=True))
        assert res.is_success and "on_completion" in dump(p.inputs[-1])
        assert c.get(path).json()["turns"][0]["status"] != "completed"
        assert not memories(c)


def test_style_and_matched_facts_only_and_decision_chain(tmp_path):
    p = Recorder()
    with opened(create_app(tmp_path/"a", p)) as (c, st, owner, path):
        def save(text, kind="fact"):
            p.replies = [change(text,kind=kind),"기억했습니다"]
            send(c,path,text,workspace="garden",history=True)
        save("내 글은 요점부터","method")
        save("도서관 개장일은 8월 3일로 정함")
        save("야외전시 수요일로 확정")
        t = send(c,path,"어린이 체험은 유료입장 제외",history=True)
        m = mark(c,path,t,"유료입장","exclude",reason="형평성 유지",reusable=True).json()["id"]
        send(c,chat(c),"도서관 일정",workspace="garden",history=True)
        assert "요점부터" in dump(p.inputs[-1]) and "8월 3일" in dump(p.inputs[-1])
        assert "수요일" not in dump(p.inputs[-1]) and "형평성" not in dump(p.inputs[-1])
        send(c,chat(c),"유료입장 계획",workspace="garden",history=True)
        assert "형평성" in dump(p.inputs[-1]) and "exclude" in dump(p.inputs[-1])
        c.post("/api/decisions/"+m+"/withdraw").raise_for_status()
        send(c,chat(c),"유료입장 계획",workspace="garden",history=True)
        assert "형평성" not in dump(p.inputs[-1])
        send(c,chat(c),"도서관 일정",workspace="other",history=True)
        assert "8월 3일" not in dump(p.inputs[-1]) and "요점부터" not in dump(p.inputs[-1])


def test_local_default_auto_lookup_keeps_history_opt_out(tmp_path):
    p = Recorder()
    with opened(create_app(tmp_path/"a",local(p))) as (c, _, _, path):
        file(c,"notice.txt","해오름 부두 번호는 37",approve=False)
        # Ordinary discovery uses the user's original, not the model's unapproved draft.
        p.replies = ["해오름 준비 날짜는 금요일"]
        send(c,path,"해오름 행사 안내. 행사는 목요일이야.")
        p.replies = [action("search","s",query="해오름"),"안내"]
        send(c,chat(c),"언제 어디에 모이면 돼?")
        assert "목요일" in dump(result(p,"s")) and "번호는 37" in dump(result(p,"s"))
        assert "금요일" not in dump(result(p,"s"))
        p.replies = [action("search","s",query="해오름"),"안내"]
        send(c,chat(c),"이전 답변과 자료를 비교해줘")
        assert "금요일" in dump(result(p,"s")) and "번호는 37" in dump(result(p,"s"))
        p.replies = [action("search","s",query="해오름"),"안내"]
        send(c,chat(c),"이전 답변과 자료를 비교해줘",history=False)
        assert "목요일" not in dump(result(p,"s"))
        assert "금요일" not in dump(result(p,"s")) and "번호는 37" in dump(result(p,"s"))


def test_backfill_idempotent_and_restarts_unfinished_turns(tmp_path,monkeypatch):
    from galpi.backend import materials, reindex
    import numpy as np
    def mock(texts, role):
        calls.extend(texts)
        return [np.ones(materials.contract().dim,dtype=np.float32) for _ in texts]
    calls = []
    p, root = Recorder(), tmp_path/"a"
    with opened(create_app(root,local(p))) as (c,st,owner,path):
        sid = file(c,"notice.txt","지하 역사 개통은 6월",approve=False)
        t = send(c,path,"서가 정리")
        hidden = send(c,path,"보류한 항목")
        with st.db() as db:
            db.execute("insert into withheld values(?,?)",(owner,hidden))
            sha = db.execute("select hash from sources where id=?",(sid,)).fetchone()[0]
        assert not vectors(st)
    monkeypatch.delenv("CHATNEXT_EMBEDDING")
    # This test uses a NumPy encoder. Keep the writer's CPU affinity and
    # five-second drain check independent of optional PyTorch cold startup.
    monkeypatch.setattr("galpi.core.index_resources.find_spec", lambda name: None)
    monkeypatch.setattr(materials,"embed",mock)
    monkeypatch.setattr(materials,"encoder",lambda:True)
    monkeypatch.setattr(reindex,"encoder",lambda:True)
    for round in range(3):
        calls.clear()
        app = create_app(root,local(p))
        with TestClient(app):
            st = app.state.store
            drain(st.history_index)
            assert not st.history_index.errors
            assert len(vectors(st)) == 2 and all(s.startswith(t+"@") for s in vectors(st))
            assert "보류한 항목" not in str(calls)
            with st.db() as db:
                assert db.execute("select hash from sources where id=?",(sid,)).fetchone()[0] == sha
                assert db.execute("select length(vec) from blocks where source=?",(sid,)).fetchone()[0] == 2048*8
                if round == 0:
                    assert len(calls) >= 4
                    db.execute("delete from record_vectors where starts_with(record,?)",(t+"@answer:",))
                elif round == 1:
                    assert calls == ["answer 기본 응답"]
                else:
                    assert not calls


def test_explicit_cancel_between_tool_and_final_does_not_write(tmp_path):
    import asyncio
    from threading import Event
    from concurrent.futures import ThreadPoolExecutor
    staged = Event()
    class Pause(Recorder):
        async def stream(self, *args):
            if self.inputs:
                staged.set()
                await asyncio.Event().wait()
            async for pair in super().stream(*args):
                yield pair
    p = Pause()
    with opened(create_app(tmp_path/"a", p)) as (c, _, _, path):
        p.replies = [change("목차는 항상 한 줄")]
        with ThreadPoolExecutor(max_workers=1) as pool:
            f = pool.submit(c.post, path+"/send", json={"text":"목차는 항상 한 줄", "approve":True})
            assert staged.wait(5)
            turn = c.get(path).json()["head"]
            assert not memories(c)
            c.post("/api/runs/"+turn+"/stop").raise_for_status()
            assert "cancelled" in f.result(timeout=6).text
            assert not memories(c)


def test_update_to_known_preference_retires_only_the_old_value(tmp_path):
    p = Recorder()
    with opened(create_app(tmp_path/"a", p)) as (c,st,owner,path):
        old, new = "도표는 맨 아래", "도표는 맨 위"
        for quote in (old,new):
            p.replies = [change(quote),"확인"]
            send(c,chat(c),quote,history=True)
        first = next(m for m in memories(c) if m["body"]==old)
        with st.db() as db:
            for key in [first["id"],first["source"]+"@question:0-8",first["source"]+"@answer:0-2","Tother@answer:0-2"]:
                db.execute("insert into record_vectors(owner,record,vec) values(?,?,?)",(owner,key,b"marker"))
        p.replies = [change(new,"update",first["id"]), "확인"]
        send(c,path,"정정. "+new,history=True)
        assert [m["body"] for m in memories(c)] == [new]
        assert vectors(st) == ["Tother@answer:0-2"]


def test_new_manual_memory_keeps_existing_turns_and_files(tmp_path):
    p = Recorder()
    with opened(create_app(tmp_path/"a",local(p))) as (c,st,owner,path):
        sid = file(c,"note.txt","확정 일정 9월 5일",approve=False)
        p.replies=["유지해야 할 첫 초안"]
        send(c,path,"초안",files=[sid])
        c.put("/api/memories/new",json=dict(body="명사형으로",kind="preference",
              scope="global",confirmed=True)).raise_for_status()
        send(c,path,"줄여 줘")
        assert all(t in dump(p.inputs[-1]) for t in ["유지해야 할 첫 초안","확정 일정 9월 5일","명사형으로"])
