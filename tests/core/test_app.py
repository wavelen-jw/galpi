"""Authenticated ASGI tests, no sockets, live stores or external model calls."""

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from fastapi.testclient import TestClient

from galpi.core.app import create_app
from galpi.backend import api, runtime


class Recorder:
    key = "fixture/test"

    def __init__(self):
        self.inputs = []
        self.replies = []

    async def stream(self, inputs, tools, final, cap):
        self.inputs.append(json.loads(json.dumps(inputs)))
        reply = self.replies.pop(0) if self.replies else "기본 응답"
        if isinstance(reply, dict):
            output = [reply]
        else:
            yield "delta", reply
            output = [dict(type="message", role="assistant",
                           content=[dict(type="output_text", text=reply, annotations=[])])]
        yield "response", dict(status="completed", output=output)


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("CHATNEXT_EMBEDDING", "lexical")
    monkeypatch.delenv("CHATNEXT_PREVIEW_EXAMPLES", raising=False)


def send(client, chat, text, **options):
    parent = client.get(chat).json()["head"]
    response = client.post(chat + "/send", json=dict(text=text, approve=True, parent=parent, **options))
    response.raise_for_status()
    events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    assert events[-1]["type"] == "done" and events[-1]["value"]["status"] == "completed"
    return events[-1]["value"]["turn"]


def test_private_entry_and_branch(tmp_path, monkeypatch):
    from galpi.core.engine import generate

    provider = Recorder()
    root = tmp_path / "private"
    monkeypatch.setenv("CHATNEXT_DATA", str(tmp_path / "existing"))
    app = create_app(root, provider)
    assert api.generate is runtime.generate
    send_route = next(r for r in app.routes if r.path == "/api/chats/{cid}/send")
    assert send_route.endpoint.__globals__["generate"] is generate
    assert not (tmp_path / "existing").exists()
    assert app.state.store.root == root
    with TestClient(app) as client:
        assert client.get("/api/demo").json()["enabled"] is False
        assert client.get("/api/chats").status_code == 401
        assert client.post("/api/files", content=b"data").status_code == 401
        token = app.state.store.identity("A")
        client.headers["Authorization"] = "Bearer " + token
        assert client.get("/api/me").json()["provider"] == provider.key
        chat = "/api/chats/" + client.post("/api/chats").json()["id"]
        assert client.post(chat + "/send", json={"text": "unapproved"}).status_code == 403
        assert not provider.inputs
        provider.replies = ["첫 본문", "다른 문안", "분기 응답"]
        first = send(client, chat, "첫 질문", workspace="agenda")
        second = send(client, chat, "독립 질문")
        branch = "/api/chats/" + client.post(chat + "/branch", json={"before": second}).json()["id"]
        send(client, branch, "이전 기준으로 다시", target=first)
        assert "첫 본문" in str(provider.inputs[-1])
        assert "다른 문안" not in str(provider.inputs[-1])
        assert client.get(chat).json()["head"] == second
        assert client.get(branch).json()["turns"][-1]["answer"] == "분기 응답"
        client.headers["Authorization"] = "Bearer " + app.state.store.identity("B")
        assert client.get(chat).status_code == 404
        assert client.get("/api/turns/" + first).status_code == 404
    # An approved store reopens only under its original provider.
    with TestClient(create_app(root, provider)) as client:
        client.headers["Authorization"] = "Bearer " + token
        assert client.get(chat).json()["head"] == second
    other = Recorder()
    other.key = "different/model"
    with pytest.raises(ValueError, match="unrecognized_store"):
        create_app(root, other)


def test_authorized_file_tool_and_revocation(tmp_path):
    provider = Recorder()
    app = create_app(tmp_path / "new", provider)
    with TestClient(app) as client:
        client.headers["Authorization"] = "Bearer " + app.state.store.identity("A")
        chat = "/api/chats/" + client.post("/api/chats").json()["id"]
        body = b"Nature exhibit: marker-zinc"
        sid = client.post("/api/files", content=body, headers={"x-filename": "nature.txt"}).json()["id"]
        file = "/api/files/" + sid
        assert client.post(chat + "/send", json={"text": "x", "approve": True, "files": [sid]}).status_code == 403
        assert not provider.inputs
        client.put(file + "/permission", json={"enabled": True}).raise_for_status()
        send(client, chat, "자료 받아줘.", files=[sid])
        assert "marker-zinc" in str(provider.inputs[-1])
        provider.replies = [
            dict(type="function_call", name="read", call_id="r1",
                 arguments=json.dumps(dict(source=sid, start=1, count=1))),
            "자료를 확인했습니다.",
        ]
        turn = send(client, chat, "그 자료의 문구를 찾아줘.")
        result = next(i for i in provider.inputs[-1] if i.get("call_id") == "r1" and i["type"] == "function_call_output")
        original = json.loads(result["output"])[0]
        assert "marker-zinc" in original["body"]
        ref = f"/api/turns/{turn}/references/{original['ref'][1:]}"
        assert client.get(ref).json()["source"] == sid
        assert client.get(file + "/download").content == body
        other = {"Authorization": "Bearer " + app.state.store.identity("A")}
        assert client.get(file + "/download", headers=other).status_code == 404
        assert client.get(ref, headers=other).status_code == 404
        client.put(file + "/permission", json={"enabled": False}).raise_for_status()
        assert client.get(ref).status_code == 404
        send(client, chat, "다음 질문")
        assert "marker-zinc" not in str(provider.inputs[-1])


def test_confirmed_memory_scope_and_deletion(tmp_path):
    provider = Recorder()
    app = create_app(tmp_path / "memories", provider)
    with TestClient(app) as client:
        client.headers["Authorization"] = "Bearer " + app.state.store.identity("A")
        marker = "표의 첫 열에는 바다표범을 표기"
        provider.replies = [
            dict(type="function_call", name="suggest_memory", call_id="m1",
                 arguments=json.dumps(dict(quote=marker, scope="exhibition"))),
            "확인 요청을 보냈습니다.",
        ]

        def start(scope, text="표 구성은 어떻게 하지?"):
            path = "/api/chats/" + client.post("/api/chats").json()["id"]
            send(client, path, text, workspace=scope)

        start("exhibition", marker + "하도록 기억해줘.")
        pending, = client.get("/api/memories").json()
        assert not pending["confirmed"] and not pending["active"]
        start("exhibition")
        assert marker not in str(provider.inputs[-1])
        path = "/api/memories/" + pending["id"]
        client.put(path, json=dict(scope="exhibition", body=marker, active=True,
                                   confirmed=True)).raise_for_status()
        start("exhibition")
        assert marker in str(provider.inputs[-1])
        start("other")
        assert marker not in str(provider.inputs[-1])
        client.delete(path).raise_for_status()
        start("exhibition")
        assert marker not in str(provider.inputs[-1])


def test_stop_while_generating(tmp_path):
    entered = Event()

    class Waiting(Recorder):
        async def stream(self, inputs, tools, final, cap):
            entered.set()
            await asyncio.sleep(5)
            yield "delta", "must not appear"

    app = create_app(tmp_path / "cancel", Waiting())
    with TestClient(app) as client, ThreadPoolExecutor(max_workers=1) as pool:
        client.headers["Authorization"] = "Bearer " + app.state.store.identity("A")
        path = "/api/chats/" + client.post("/api/chats").json()["id"]
        req = pool.submit(client.post, path + "/send", json={"text": "대기", "approve": True})
        assert entered.wait(3)
        turn = client.get(path).json()["head"]
        client.post(f"/api/runs/{turn}/stop").raise_for_status()
        response = req.result(timeout=3)
        events = [json.loads(s[6:]) for s in response.text.splitlines() if s.startswith("data: ")]
        assert [e["value"]["status"] for e in events if e["type"] == "done"] == ["cancelled"]
        saved = client.get(path).json()["turns"][-1]
        assert saved["status"] == "cancelled" and not saved["answer"]


def test_unsafe_configuration_rejected_before_store_init(tmp_path, monkeypatch):
    root = tmp_path / "protected"
    root.mkdir(mode=0o700)
    db = root / "protected-data"
    db.write_bytes(b"do not open")
    with pytest.raises(ValueError, match="unrecognized_store"):
        create_app(root, Recorder())
    assert db.read_bytes() == b"do not open"
    assert list(root.iterdir()) == [db]
    link = tmp_path / "alias"
    link.symlink_to(root, target_is_directory=True)
    with pytest.raises(ValueError, match="private_data"):
        create_app(link, Recorder())
    fresh = tmp_path / "unused"
    with pytest.raises(ValueError, match="explicit_provider"):
        create_app(fresh, None)
    monkeypatch.setenv("CHATNEXT_PREVIEW_EXAMPLES", "ignored")
    with pytest.raises(ValueError, match="preview"):
        create_app(fresh, Recorder())
    assert not fresh.exists()


def test_public_or_linked_store_rejected(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ValueError, match="private_data"):
        create_app(tmp_path / "dist" / "data", Recorder())
    assert not (tmp_path / "dist").exists()
    checkout = tmp_path / "checkout"
    monkeypatch.setattr(api, "__file__", str(checkout / "galpi" / "backend" / "api.py"))
    with pytest.raises(ValueError, match="private_data"):
        create_app(checkout / "dist" / "data", Recorder())
    assert not checkout.exists()
    root = tmp_path / "agent"
    create_app(root, Recorder())
    db = root / ".galpi-primary"
    db.rename(root / "saved-marker")
    db.symlink_to(root / "saved-marker")
    with pytest.raises(ValueError, match="linked_store"):
        create_app(root, Recorder())
