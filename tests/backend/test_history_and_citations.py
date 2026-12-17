import json
import pytest
from tests.backend.test_chat import chat, env, run
from galpi.backend.runtime import Evidence


def test_selected_answer_checks_branch_owner_consent_and_epoch(env):
    c, p, s = env
    a, b = chat(c), chat(c)
    p.next = ["selected baseline"]
    run(c, a, "first")
    head = c.get("/api/chats/" + a).json()["head"]

    def attempt(cid, parent, **extra):
        return c.post(
            "/api/chats/" + cid + "/send",
            json=dict(text="shorten", approve=True, parent=parent, target=head) | extra,
        )

    assert attempt(b, None).status_code == 409
    assert attempt(b, None, web=True).status_code in (400, 409)
    assert attempt(a, head, correction=True).status_code == 409
    assert attempt(a, head).status_code == 200
    assert "selected baseline" in str(p.inputs[-1][-1])
    child = c.get("/api/chats/" + a).json()["head"]
    c.put("/api/personalize", json={"enabled": False})
    assert attempt(a, child).status_code == 409
    c.headers["Authorization"] = "Bearer " + s.identity("other")
    assert attempt(chat(c), None).status_code == 409


def test_scoped_memory_and_original_search(env):
    c, p, s = env
    first = chat(c)
    run(c, first, "journal 18", workspace="North")
    rid = c.get("/api/chats/" + first).json()["head"]
    with s.db() as db:
        owner = db.execute("select id from users").fetchone()[0]

    def memory(scope, value):
        return c.put(
            "/api/memories/new",
            json=dict(body=value, kind="method", scope=scope, confirmed=True),
        ).json()["id"]

    one = memory("north", "carry violet")
    two = memory("south", "carry gold")
    run(c, chat(c), "repack", workspace="North")
    assert "carry gold" not in str(p.inputs[-1]) and "carry violet" not in str(
        p.inputs[-1]
    )
    with s.db() as db:
        epoch = db.execute("select epoch from users").fetchone()[0]
    e = Evidence(s, owner, epoch, True, True, "test", workspace="north")
    assert (
        e.tool("search", dict(collection="memory", query="carry"))[0]["source"] == one
    )
    req = dict(start=1, count=1)
    with pytest.raises(PermissionError):
        e.tool("read", dict(req, source=two))
    assert e.tool("read", dict(req, source=rid))["question_ref"]
    with pytest.raises(PermissionError):
        Evidence(s, owner, epoch, True, True, "test", workspace="south").tool(
            "read", dict(req, source=rid)
        )
    c.delete("/api/memories/" + one)
    with pytest.raises(PermissionError):
        e.tool("read", dict(req, source=one))


def test_record_vector_withdrawal(env, monkeypatch):
    import numpy as np
    import galpi.backend.materials as materials

    c, p, s = env
    monkeypatch.setattr(materials, "encoder", lambda: True)
    monkeypatch.setattr(
        materials, "embed", lambda texts, role=None: [np.array([1, 0], np.float32) for _ in texts]
    )
    mid = c.put(
        "/api/memories/new",
        json=dict(body="use red pouch", scope="global", kind="method", confirmed=True),
    ).json()["id"]
    with s.db() as db:
        owner, epoch = db.execute("select id,epoch from users").fetchone()
    e = Evidence(s, owner, epoch, True, True, "test")
    assert (
        e.tool("search", dict(collection="memory", query="return container"))[0][
            "source"
        ]
        == mid
    )
    c.delete("/api/memories/" + mid)
    with s.db() as db:
        assert not db.execute("select 1 from record_vectors").fetchone()
    assert e.tool("search", dict(collection="memory", query="return container")) == []


def test_reference_matches_record_and_expires(env):
    c, p, s = env
    cid = chat(c)
    run(c, cid, "change entered by user")
    t = c.get("/api/chats/" + cid).json()["turns"][-1]
    i = next(i for i, r in enumerate(t["refs"], 1) if r["location"] == "question")
    path = f"/api/turns/{t['id']}/references/{i}"
    assert c.get(path).json()["source"] == t["id"]
    assert c.get(path + "000").status_code == 404
    c.put("/api/personalize", json={"enabled": False})
    assert c.get(path).status_code == 404
