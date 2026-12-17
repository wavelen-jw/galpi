import json
from unittest.mock import patch
from tests.backend.test_chat import chat, env, run


def register(client, index, body=None):
    content = body or f"Stored code anchor{index}."
    response = client.post(
        "/api/files", content=content.encode(),
        headers={"X-Filename": f"file-{index}.txt", "X-Reuse-Identical": "1"},
    )
    response.raise_for_status()
    return response.json()["id"]


def test_batch_links_all_in_order_and_resolves_original(env):
    client, provider, store = env
    docs = [register(client, i) for i in range(43)]
    for sid in docs:
        client.put(f"/api/files/{sid}/permission", json={"enabled": True}).raise_for_status()
    cid = chat(client)
    for count in [9,43]:
        result = run(client,cid,"첨부 원문을 사용해.", files=docs[:count]+docs[:1])[-1]["value"]
        assert result["status"]=="completed"
        turn = client.get(f"/api/chats/{cid}").json()["turns"][-1]
        assert turn["attachments"] == docs[:count]
        ctx = json.loads(provider.inputs[-1][-1]["content"][0]["text"].split("\n",1)[1])
        assert [x["source"] for x in ctx if "passages" in x] == docs[:count]
    sid = docs[-1]
    provider.next = [[dict(type="function_call",name="search",call_id="s",
                      arguments=json.dumps(dict(collection="documents",source=None,query="anchor42")))],
                     [dict(type="function_call",name="read",call_id="r",
                      arguments=json.dumps(dict(source=sid,start=1,count=1)))], "확인"]
    result=run(client,cid,"anchor42 자료를 다시 찾아줘.")[-1]["value"]
    assert result["status"]=="completed"
    search=json.loads(next(i["output"] for i in provider.inputs[-1] if i.get("call_id")=="s" and i["type"]=="function_call_output"))
    assert any(i["source"]==sid for i in search["passages"])
    location=json.loads(next(i["output"] for i in provider.inputs[-1] if i.get("call_id")=="r" and i["type"]=="function_call_output"))[0]
    ref=client.get(f"/api/turns/{result['turn']}/references/{location['ref'][1:]}").json()
    assert ref["source"]==sid and "anchor42" in location["body"]
    assert all(client.get(f"/api/files/{doc}/download").content == f"Stored code anchor{i}.".encode() for i,doc in enumerate(docs))
    other = {"Authorization":"Bearer "+store.identity("second")}
    assert client.get(f"/api/files/{sid}/download",headers=other).status_code==404
    client.put(f"/api/files/{sid}/permission",json={"enabled":False}).raise_for_status()
    before=len(provider.inputs)
    response=client.post(f"/api/chats/{cid}/send",json={"parent":result["turn"],"text":"check","approve":True,"files":docs})
    assert response.status_code==403 and len(provider.inputs)==before
    done=run(client,cid,"계속")[-1]["value"]
    assert done["status"]=="completed" and "Stored code anchor42." not in str(provider.inputs[-1])


def test_reselection_obeys_latest_owned_version_and_consent(env):
    c, _, store = env
    first=register(c,1,"first")
    with patch("galpi.backend.materials.parsed_blocks",side_effect=AssertionError("duplicate extraction")):
        assert register(c,1,"first")==first
    second=register(c,1,"second")
    third=register(c,1,"first")
    assert len({first,second,third})==3
    assert register(c,1,"first")==third
    assert [r["version"] for r in sorted(c.get("/api/files").json(), key=lambda x:x["version"])]==[1,2,3]
    # Existing API clients still explicitly create a version.
    fourth=c.post("/api/files",headers={"X-Filename":"file-1.txt"},content=b"first").json()["id"]
    assert fourth not in {first,second,third}
    c.headers["Authorization"]="Bearer "+store.identity("other")
    assert register(c,1,"first") not in {first,second,third,fourth}
    assert not c.get("/api/files").json()[0]["approved"]
