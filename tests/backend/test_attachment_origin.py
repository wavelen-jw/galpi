import json

from galpi.backend.runtime import mark_attachment_order
from tests.backend.test_chat import chat, env as env, run


def test_order_is_not_renumbered_by_the_catalog_window():
    def turn(id, files, **overrides):
        return {
            "id": id,
            "epoch": 1,
            "provider": "test",
            "status": "completed",
            "attachments": json.dumps(files),
        } | overrides

    past = [
        turn("old", ["old-epoch"], epoch=0),
        turn("withdrawn", ["hidden"]),
        turn("other", ["other-provider"], provider="elsewhere"),
        turn("interrupted", ["partial"], status="incomplete"),
        turn("ok", [f"doc{i}" for i in range(41)]),
    ]
    current = turn("current", ["doc40", "new"], status="running")
    catalog = [{"source": sid} for sid in ("outside", "doc40", "new")]
    mark_attachment_order(catalog, past, current, {"withdrawn"})
    assert [s.get("attachment_order_in_this_branch") for s in catalog] == [None, 41, 42]


def test_branch_sibling_and_revocation_limit_order_metadata(env):
    c, provider, _ = env
    ids = []
    for name in ("left", "right", "other"):
        sid = c.post(
            "/api/files", content=name.encode(), headers={"x-filename": name + ".txt"}
        ).json()["id"]
        c.put(
            "/api/files/" + sid + "/permission", json={"enabled": True}
        ).raise_for_status()
        ids.append(sid)
    cid = chat(c)
    run(c, cid, "first", files=ids[:1])
    run(c, cid, "second", files=ids[1:2])
    head = c.get("/api/chats/" + cid).json()["head"]
    branch = c.post("/api/chats/" + cid + "/branch", json={"before": head}).json()["id"]
    run(c, branch, "sibling", files=ids[2:])

    def order():
        parts = provider.inputs[-1][-1]["content"]
        data = json.loads(parts[0]["text"].split("\n", 1)[1])
        catalog = next(
            x["available_documents"] for x in data if "available_documents" in x
        )
        return {d["source"]: d.get("attachment_order_in_this_branch") for d in catalog}

    assert order() == {ids[0]: 1, ids[1]: None, ids[2]: 2}
    c.put(
        "/api/files/" + ids[0] + "/permission", json={"enabled": False}
    ).raise_for_status()
    run(c, branch, "new generation")
    assert order() == {ids[1]: None, ids[2]: None}
