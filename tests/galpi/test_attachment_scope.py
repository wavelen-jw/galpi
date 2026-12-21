"""Request-scoped attachment selection, including attempted tool follow-ups."""
import pytest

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
    from galpi.runtime import _ATTACHMENTS_ONLY
    assert bool(_ATTACHMENTS_ONLY.search(text)) == match
