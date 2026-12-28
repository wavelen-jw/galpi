import io
import json
import pytest
from fastapi.testclient import TestClient
from galpi.backend.api import create_app
from galpi.backend.materials import structured
from galpi.backend.local import Local


class Wire:
    key = "test/wire"

    def __init__(self):
        self.inputs = []
        self.next = []

    async def stream(self, inputs, tools, final, cap):
        self.inputs.append(json.loads(json.dumps(inputs)))
        event = self.next.pop(0) if self.next else "ok"
        if event == "error":
            raise RuntimeError("synthetic_error")
        if isinstance(event, list):
            output = event
        else:
            yield "delta", event
            output = [
                {
                    "type": "reasoning",
                    "encrypted_content": "opaque_fixture",
                    "summary": [],
                },
                {
                    "type": "message",
                    "role": "assistant",
                    "content": [
                        {"type": "output_text", "text": event, "annotations": []}
                    ],
                },
            ]
        yield "response", {"status": "completed", "id": "fixture", "output": output}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("CHATNEXT_EMBEDDING", "e5")
    monkeypatch.setenv("CHATNEXT_E5_DIR", str(tmp_path / "absent"))
    from galpi.backend.materials import encoder

    encoder.cache_clear()
    provider = Wire()
    app = create_app(tmp_path, provider)
    with TestClient(app) as c:
        c.headers["Authorization"] = "Bearer " + app.state.store.identity("A")
        yield c, provider, app.state.store
    encoder.cache_clear()


def chat(c):
    return c.post("/api/chats").json()["id"]


def run(c, cid, text, **kwargs):
    head = c.get("/api/chats/" + cid).json()["head"]
    r = c.post(
        "/api/chats/" + cid + "/send",
        json={"text": text, "approve": True, "parent": head} | kwargs,
    )
    r.raise_for_status()
    return [
        json.loads(line[6:])
        for line in r.text.splitlines()
        if line.startswith("data: ")
    ]


def upload(c):
    r = c.post(
        "/api/files",
        content=b"synthetic deposit 47",
        headers={"x-filename": "memo.txt"},
    )
    return r.json()["id"]


def test_order_native_and_single_call(env):
    c, p, _ = env
    cid = chat(c)
    run(c, cid, "one")
    run(c, cid, "two")
    assert len(p.inputs) == 2 and p.inputs[1] == p.inputs[0] + [
        {"type": "reasoning", "encrypted_content": "opaque_fixture", "summary": []},
        {
            "type": "message",
            "role": "assistant",
            "content": [{"type": "output_text", "text": "ok", "annotations": []}],
        },
        p.inputs[1][-1],
    ]
    assert "opaque_fixture" not in c.get("/api/chats/" + cid).text


def test_local_tool_failure_and_final_budget(env):
    c, p, _ = env
    call = [
        {
            "type": "function_call",
            "call_id": "c1",
            "name": "read",
            "arguments": '{"source":"missing","start":1,"count":1}',
        }
    ]
    p.next = [call] * 4 + ["partial evidence"]
    events = run(c, chat(c), "search")
    assert events[-1]["value"]["status"] == "completed" and len(p.inputs) == 5
    for inp in p.inputs[1:]:
        assert inp[-1]["call_id"] == "c1" and "error" in inp[-1]["output"]


def test_consent_isolation_and_revoke(env):
    c, p, s = env
    cid = chat(c)
    sid = upload(c)
    base = "/api/chats/" + cid + "/send"
    assert c.post(base, json={"text": "x"}).status_code == 403
    assert (
        c.post(base, json={"text": "x", "approve": True, "files": [sid]}).status_code
        == 403
    )
    c.put("/api/files/" + sid + "/permission", json={"enabled": True})
    run(c, cid, "inspect", files=[sid])
    assert "synthetic deposit" in str(p.inputs[-1])
    assert c.get("/api/files/" + sid + "/download").content == b"synthetic deposit 47"
    c.put("/api/files/" + sid + "/permission", json={"enabled": False})
    run(c, cid, "continue")
    assert "opaque_fixture" not in str(p.inputs[-1]) and "synthetic deposit" not in str(
        p.inputs[-1]
    )
    for org in ["A", "B"]:
        c.headers["Authorization"] = "Bearer " + s.identity(org)
        assert c.get("/api/chats/" + cid).status_code == 404
        assert c.get("/api/files/" + sid + "/download").status_code == 404
        assert c.get("/api/files").json() == []
        assert (
            c.put(
                "/api/files/" + sid + "/permission", json={"enabled": True}
            ).status_code
            == 404
        )
    del c.headers["Authorization"]
    assert c.get("/api/chats").status_code == 401


def test_memory_lifecycle(env):
    c, p, _ = env
    cid = chat(c)

    def setmem(text, mid="new", active=True, confirmed=True):
        return c.put(
            "/api/memories/" + mid,
            json={
                "scope": "global",
                "body": text,
                "active": active,
                "confirmed": confirmed,
            },
        ).json()["id"]

    m = setmem("marble", confirmed=False)
    run(c, cid, "hello")
    assert "marble" not in str(p.inputs[-1])
    setmem("marble", m)
    run(c, cid, "hello")
    assert "marble" in str(p.inputs[-1])
    setmem("cobalt", m)
    run(c, cid, "hello")
    assert (
        "cobalt" in str(p.inputs[-1])
        and "marble" not in str(p.inputs[-1])
        and "opaque_fixture" not in str(p.inputs[-1])
    )
    setmem("cobalt", m, False)
    run(c, cid, "hello")
    assert "cobalt" not in str(p.inputs[-1])
    setmem("cobalt", m)
    c.put("/api/personalize", json={"enabled": False})
    run(c, cid, "hello")
    assert "cobalt" not in str(p.inputs[-1])
    c.delete("/api/memories/" + m)
    assert c.get("/api/memories").json() == []


def test_version_branch_and_failure(env):
    c, p, s = env
    cid = chat(c)
    run(c, cid, "initial")
    head = c.get("/api/chats/" + cid).json()["head"]
    assert (
        c.post(
            "/api/chats/" + cid + "/send", json={"text": "collision", "approve": True}
        ).status_code
        == 409
    )
    branch = c.post("/api/chats/" + cid + "/branch", json={"before": head}).json()["id"]
    p.next = ["error"]
    events = run(c, branch, "edit")
    assert events[-1]["value"]["status"] == "failed"
    run(c, branch, "retry")
    assert "edit" not in str(p.inputs[-1])
    assert c.get("/api/chats/" + cid).json()["head"] == head
    assert len(c.get("/api/chats/" + branch).json()["turns"]) == 2


def test_provider_swap_and_retention(env):
    c, p, s = env
    cid = chat(c)
    run(c, cid, "initial")
    p.key = "test/other"
    run(c, cid, "again")
    assert "opaque_fixture" not in str(p.inputs[-1]) and "ok" in str(p.inputs[-1])
    with s.db() as db:
        db.execute("update turns set created=0")
    s.prune(1)
    assert c.get("/api/chats/" + cid).json()["turns"]
    s.prune(1, transient=True)
    assert not c.get("/api/chats/" + cid).json()["turns"]


def test_unapproved_web_context(env):
    c, p, _ = env
    cid = chat(c)
    run(c, cid, "private")
    assert (
        c.post(
            "/api/chats/" + cid + "/send",
            json={
                "text": "web",
                "web": True,
                "approve": True,
                "parent": c.get("/api/chats/" + cid).json()["head"],
            },
        ).status_code
        == 400
    )


def test_real_extraction_formats():
    from openpyxl import Workbook
    from docx import Document
    from pptx import Presentation

    b = io.BytesIO()
    w = Workbook()
    w.active.append(["가", 42])
    w.save(b)
    assert structured("s.xlsx", b.getvalue())["blocks"][0]["cells"] == ["가", "42"]
    b = io.BytesIO()
    w = Document()
    w.add_heading("Title")
    w.add_table(rows=1, cols=1).cell(0, 0).text = "Cell"
    w.save(b)
    assert "cell" in structured("s.docx", b.getvalue())["blocks"][-1]
    b = io.BytesIO()
    w = Presentation()
    slide = w.slides.add_slide(w.slide_layouts[0])
    slide.shapes.title.text = "Slide 1"
    w.save(b)
    assert structured("s.pptx", b.getvalue())["blocks"][0]["text"] == "Slide 1"
    assert structured("f.csv", b'"a,b",3\n"x\ny",4')["blocks"][1]["cells"] == [
        "x\ny",
        "4",
    ]
    assert structured("bad.hwpx", b"broken")["status"] == "failed"
    assert structured("bad.gif", b"broken")["status"] == "unsupported"


def test_closed_contract():
    for url in [
        "https://example.org",
        "http://remotehost",
        "http://user@127.0.0.1/api",
    ]:
        with pytest.raises(ValueError):
            Local(url, "inkling")


def test_candidate_forget_and_delete_branch(env):
    c, p, s = env
    cid = chat(c)
    call = {
        "type": "function_call",
        "name": "suggest_memory",
        "call_id": "m1",
        "arguments": json.dumps({"quote": "jade-17", "scope": "global"}),
    }
    p.next = [[call], "pending"]
    run(c, cid, "remember jade-17")
    m = c.get("/api/memories").json()[0]
    assert not m["confirmed"] and not m["active"]
    assert c.delete("/api/memories/" + m["id"]).is_success
    run(c, cid, "what do you know?")
    assert "jade-17" not in str(p.inputs[-1])
    head = c.get("/api/chats/" + cid).json()["head"]
    branch = c.post("/api/chats/" + cid + "/branch", json={"before": head}).json()["id"]
    c.delete("/api/chats/" + cid)
    assert c.get("/api/chats/" + cid).status_code == 404
    assert len(c.get("/api/chats/" + branch).json()["turns"]) == 1
    c.delete("/api/chats/" + branch)
    with s.db() as db:
        assert db.execute("select count(*) from turns").fetchone()[0] == 0


def test_file_delete_and_version(env):
    c, p, s = env
    a, b = upload(c), upload(c)
    sources = c.get("/api/files").json()
    assert {x["version"] for x in sources} == {1, 2}
    path = s.root / "files" / sources[0]["hash"]
    assert path.is_file()
    c.delete("/api/files/" + a)
    assert path.is_file()
    c.delete("/api/files/" + b)
    assert not path.exists()


def test_destination_reconsent(env):
    c, p, s = env
    cid = chat(c)
    sid = upload(c)
    c.put("/api/files/" + sid + "/permission", json={"enabled": True})
    run(c, cid, "private previous destination", files=[sid])
    p.key = "local/other"
    s.bind_destination("local")
    run(c, cid, "new endpoint")
    assert "private previous" not in str(p.inputs[-1]) and "memo.txt" not in str(
        p.inputs[-1]
    )
    assert c.get("/api/files").json()[0]["approved"] == 0


def test_prior_originals_survive_correction_but_derived_answers_do_not(env):
    from galpi.backend.runtime import Evidence

    c, p, s = env
    cid = chat(c)
    p.next = ["derived-private-value"]
    run(c, cid, "approved original reading 23")
    head = c.get("/api/chats/" + cid).json()["head"]
    with s.db() as db:
        owner = db.execute("select id from users").fetchone()[0]
        s.invalidate(db, owner)
    with s.db() as db:
        epoch = db.execute("select epoch from users").fetchone()[0]
    e = Evidence(s, owner, epoch, True, False, "test")
    found = e.tool("search", {"query": "reading", "collection": "conversations"})
    assert "approved original reading" in str(
        found
    ) and "derived-private-value" not in str(found)
    assert e.tool("read", {"source": head, "start": 1, "count": 1})["answer"] is None


def test_large_history_recovery_is_branch_scoped(env):
    c, p, s = env
    cid = chat(c)
    p.next = ["x" * 510000]
    run(c, cid, "remember the first reading")
    previous = c.get("/api/chats/" + cid).json()["head"]
    other = chat(c)
    run(c, other, "other branch value")
    other_id = c.get("/api/chats/" + other).json()["head"]
    p.next = [
        [
            {
                "type": "function_call",
                "call_id": "lookup",
                "name": "read",
                "arguments": json.dumps({"source": other_id, "start": 1, "count": 1}),
            }
        ],
        "recovered",
    ]
    result = run(c, cid, "summarize")
    assert result[-1]["value"]["status"] == "completed"
    assert result[-1]["value"]["receipts"][0]["operation"] == "source_recovery"
    assert previous in str(p.inputs[-2]) and "other branch value" not in str(
        p.inputs[-1]
    )
    assert "unavailable" in p.inputs[-1][-1]["output"]


def test_incremental_chat_requires_an_owned_direct_successor(env):
    c, _, store = env
    cid = chat(c)
    path = "/api/chats/" + cid
    run(c, cid, "first")
    prior = c.get(path).json()
    run(c, cid, "next")
    full = c.get(path).json()
    inc = c.get(path, params={"after": prior["head"]}).json()
    assert inc == full | {"after": prior["head"], "turns": full["turns"][-1:]}
    assert prior["turns"] + inc["turns"] == full["turns"]
    for other in (full["head"], "missing", ""):
        assert c.get(path, params={"after": other}).json() == full
    run(c, cid, "later")
    assert c.get(path, params={"after": prior["head"]}).json() == c.get(path).json()
    c.headers["Authorization"] = "Bearer " + store.identity("B")
    assert c.get(path, params={"after": full["head"]}).status_code == 404


def test_search_excerpt_and_target_stay_in_the_selected_branch(env):
    c, wire, _ = env
    cid = chat(c)
    path = "/api/chats/" + cid
    wire.next = ["first 검색 Straße", "second"]
    run(c, cid, "제목")
    first = c.get(path).json()["head"]
    run(c, cid, "다른 내용")
    head = c.get(path).json()["head"]
    assert "match" not in c.get("/api/chats").json()[0]
    title_hit = c.get("/api/chats", params={"q": "제목"}).json()[0]
    assert title_hit["match"]["kind"] == "title"
    assert title_hit["preview"] == "second" and title_hit["scope"] == ""
    assert "preview" not in c.get("/api/chats").json()[0]
    match = c.get("/api/chats", params={"q": "검색 STRASSE"}).json()[0]["match"]
    assert (match["turnId"], match["kind"], match["hit"]) == (first, "answer", "검색 Straße")
    assert c.get("/api/chats", params={"q": "내용 second"}).json() == []
    params = {"at": first, "snapshot": head, "limit": 1}
    page = c.get(path, params=params).json()
    assert page["head"] == head and [t["id"] for t in page["turns"]] == [first]
    assert c.get(path, params=params | {"snapshot": first}).status_code == 409
    other = chat(c)
    run(c, other, "보호")
    assert c.get(path, params=params | {"at": c.get("/api/chats/" + other).json()["head"]}).status_code == 409
    c.delete(path).raise_for_status()
    assert c.get("/api/chats", params={"q": "STRASSE"}).json() == []
    assert c.get(path, params=params).status_code == 404
