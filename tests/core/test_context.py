"""Run against fresh temporary stores only, using local text and generated image fixtures."""
import asyncio
import io
import json
import time
from types import SimpleNamespace

import pytest
from PIL import Image

from galpi.core import context, solar, tools
from galpi.backend.materials import ingest
from galpi.backend.runtime import limits
from galpi.backend.store import Store, dump


DEST = "offline/synthetic"
POLICY = DEST + "/v1/history=0/web=0"


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("CHATNEXT_EMBEDDING", "lexical")
    st = Store(tmp_path / "store")
    with st.db() as db:
        db.execute("insert into users(id,org,token,epoch) values('self','test','x',1),('other','test','y',1)")
    return st


def prior(st, tid, parent=None, **overrides):
    row = dict(id=tid, owner="self", parent=parent, question=f"ask-{tid}", answer=f"text-{tid}",
               status="completed", attachments="[]", epoch=1, provider=POLICY,
               created=123, refs="[]", workspace="project")
    row.update(overrides)
    with st.db() as db:
        db.execute("insert into turns(id,owner,parent,question,answer,status,attachments,epoch,provider,"
                   "created,refs,workspace) values(:id,:owner,:parent,:question,:answer,:status,:attachments,"
                   ":epoch,:provider,:created,:refs,:workspace)", row)
    return tid


def scene(st, head=None, *, question="지금 요청", files=(), target=None, personal=False,
          native=False, web=False, history=False):
    ev = tools.Sources(st, "self", 1, history, personal, DEST, head, "project")
    ev.policy_id = POLICY.partition("/history=")[2]
    opts = SimpleNamespace(web=web, history=history, target=target)
    row = dict(id="Tcurrent", parent=head, epoch=1, provider=POLICY, workspace="project",
               question=question, attachments=dump(files))
    with st.db() as db:
        view = context.assemble(db, row, opts, SimpleNamespace(native_media=native), ev)
    return view, ev


def read(ev, source):
    return ev.tool("read", dict(source=source, start=1, count=1), dense=False)


def test_lineage_and_exact_current_request(store):
    first = prior(store, "Tbase", answer="이전 문안 그대로")
    prior(store, "Tsibling", first)
    prior(store, "Tother", owner="other")
    head = prior(store, "Twithheld", first)
    with store.db() as db:
        db.execute("insert into withheld values('self',?)", (head,))
        store.add_items(db, first, "output", [{"type": "lab_reasoning", "reasoning": "opaque-fixture"}])
    head = prior(store, "Tfailed", head, status="failed")
    head = prior(store, "Tworkspace", head, workspace="elsewhere")
    head = prior(store, "Tdestination", head, provider="foreign/synthetic/v1/history=0/web=0")
    head = prior(store, "Tlast", head)
    q = "  두 번째만 고쳐 줘.\n나머지는 유지.\n"
    frames, ev = scene(store, head, question=q, target=first)
    items = context.flatten(frames)
    assert [x["role"] for x in items] == ["user", "assistant", "user", "assistant", "user"]
    assert items[1]["content"] == "이전 문안 그대로"
    assert items[-1]["content"][-1] == {"type": "input_text", "text": q}
    assert items[-1]["content"][0]["text"].startswith(context.BOUNDARY)
    selected = frames[-1].records[0]
    assert selected["selected_answer"] == first and selected["ref"] == "S1"
    assert ev.refs[0]["source"] == first
    assert "opaque-fixture" not in dump(items)
    for tid in ["Tsibling", "Tother", "Twithheld", "Tfailed", "Tworkspace", "Tdestination"]:
        assert tid not in dump(items)
        with pytest.raises(PermissionError):
            read(ev, tid)
        with pytest.raises(PermissionError, match="target_unavailable"):
            scene(store, head, target=tid)


def test_epoch_policy_and_provider_visibility(store):
    a = prior(store, "Told", epoch=0, question="업무" * 2500)
    b = prior(store, "Tpolicy", a, provider=POLICY.replace("history=0", "history=1"))
    c = prior(store, "Tvisible", b, provider=POLICY.replace("/v1/", "/v2/"), answer="초안" * 2500)
    frames, ev = scene(store, c)
    assert [f.answer is None for f in frames] == [True, True, False, True]
    assert not any(f.records for f in frames) and not ev.refs
    for target in (a, b, c):
        with pytest.raises(PermissionError):
            scene(store, c, target=target)
    view, _ = context.fit(frames, 5500, None)
    assert "read_from" not in dump(view) and "text-Told" not in dump(view)
    for tid in (a, b):
        with pytest.raises((PermissionError, ValueError)):
            read(ev, tid + "@answer:0-4")
        assert not read(ev, tid)["answer"]


def test_original_range_recovery_and_recent_selected_priority(store):
    draft = "변경 금지 원본 " * 220
    long_text = "승인한 원문📌\n" * 1200
    original = prior(store, "Tchosen", answer=draft)
    mid = prior(store, "Tmiddle", original, answer=long_text)
    latest = prior(store, "Tlast", mid, answer="최근 초안 " * 400)
    frames, ev = scene(store, latest, target=original)
    items, receipt = context.fit(frames, 18000, original)
    assert limits(items) <= 18000 and not receipt["omitted_turns"]
    assert [r["turn"] for r in receipt["reduced"]] == [mid]
    assert items[1]["content"] == draft and items[5]["content"] == "최근 초안 " * 400
    assert long_text not in dump(items)
    hint = frames[1].shortened["answer"]
    assert hint["omitted"] == [180, len(long_text) - 180]
    piece = read(ev, hint["read_from"])
    assert piece["body"] == long_text[180:1080] and piece["source"] == mid
    assert ev.refs[int(piece["ref"][1:]) - 1]["location"] == "answer:180-1080"
    assert read(ev, mid)["answer"] == long_text
    with pytest.raises(ValueError):
        read(ev, mid + "@answer:0-901")


def test_whole_turn_eviction_preserves_request_and_selected(store):
    start = prior(store, "Tstart")
    last = start
    for i in range(30):
        last = prior(store, f"T{i}", last, answer="내용" * 90)
    frames, ev = scene(store, last, target=start)
    items, receipt = context.fit(frames, 3500, start)
    assert limits(items) <= 3500 and 0 < receipt["omitted_turns"] < 30
    assert [i["role"] for i in items] == ["user", "assistant"] * (len(items) // 2) + ["user"]
    assert items[1]["content"] == "text-Tstart" and items[-2]["content"] == "내용" * 90
    assert "older_turns_not_in_view" in dump(items[-1]) and "ask-T0" not in dump(items)
    assert read(ev, "T0")["question"] == "ask-T0"
    assert items[-1]["content"][-1]["text"] == "지금 요청"


def test_many_files_live_permissions_stable_refs_and_budget(store):
    docs = [ingest(store, "self", "report.txt", f"public sample {i}".encode()) for i in range(43)]
    other = ingest(store, "other", "other.txt", b"not from this user")
    blocked = ingest(store, "self", "forbidden.txt", b"not approved")
    with store.db() as db:
        db.execute("update sources set approved=1 where id<>?", (blocked,))
    for sid in [other, blocked]:
        with pytest.raises(PermissionError):
            scene(store, files=[sid])
    frames, ev = scene(store, files=docs)
    records = frames[0].records
    assert [d["source"] for d in records] == docs
    assert [d["version"] for d in records] == list(range(1, 44))
    assert len(ev.refs) == 86
    for d in records:
        assert read(ev, d["source"])[0]["ref"] == d["passages"][0]["ref"]
    prior_id = prior(store, "Tfiles", attachments=dump(docs), refs=dump(ev.refs))
    frames, ev2 = scene(store, prior_id)
    assert ev2.refs == ev.refs
    view, receipt = context.fit(frames, limits(context.flatten(frames)) - 1, None)
    assert receipt["reduced"][0]["part"] == "files"
    assert "public sample" not in dump(view) and "forbidden.txt" not in dump(view)
    assert read(ev2, docs[42])[0]["body"] == "public sample 42"
    with store.db() as db:
        db.execute("update sources set approved=0 where id=?", (docs[42],))
    with pytest.raises(PermissionError):
        read(ev2, docs[42])
    with pytest.raises(PermissionError):
        scene(store, prior_id)


def test_media_is_explicitly_excluded_on_text_only_routes(store):
    stream = io.BytesIO()
    Image.new("RGB", (3, 2)).save(stream, format="PNG")
    img = ingest(store, "self", "generated.png", stream.getvalue())
    with store.db() as db:
        db.execute("update sources set approved=1")
    text, _ = scene(store, files=[img])
    assert "media_not_sent" in dump(context.flatten(text)) and not text[0].media
    vision, _ = scene(store, files=[img], native=True)
    assert [p["type"] for p in context.flatten(vision)[0]["content"]] == [
        "input_text", "input_image", "input_text",
    ]


def test_memory_is_not_a_user_instruction_or_an_implicit_decision(store):
    with store.db() as db:
        for key, owner, scope, confirmed, active, kind in [
            ("ok", "self", "project", 1, 1, "preference"),
            ("other", "other", "global", 1, 1, "preference"),
            ("else", "self", "elsewhere", 1, 1, "preference"),
            ("pending", "self", "global", 0, 0, "preference"),
            ("revoked", "self", "global", 1, 0, "preference"),
            ("decision", "self", "project", 1, 1, "experience"),
        ]:
            db.execute("insert into memories values(?,?,?,?,?,?,?,?,?)",
                       (f"M{key}", owner, f"body-{key}", scope, "Trequest", confirmed, active, 100, kind))
    frames, ev = scene(store, personal=True)
    items = context.flatten(frames)
    assert len(items) == 1 and items[0]["content"][-1]["text"] == "지금 요청"
    assert "body-ok" in dump(items) and "confirmed_records_available" in dump(items)
    assert "body-decision" not in dump(items) and read(ev, "Mdecision")["body"] == "body-decision"
    for key in ["other", "else", "pending", "revoked"]:
        assert f"body-{key}" not in dump(items)
        with pytest.raises(PermissionError):
            read(ev, f"M{key}")
    frames, no_personal = scene(store)
    assert not frames[0].records
    with pytest.raises(PermissionError):
        read(no_personal, "Mok")


def test_web_isolation(store):
    head = prior(store, "Tprivate")
    for opts in [dict(head=head), dict(target=head), dict(files=["Dfile"]), dict(history=True)]:
        with pytest.raises(PermissionError):
            scene(store, web=True, **opts)
    frames, ev = scene(store, web=True)
    assert not frames[0].records and not ev.refs


def test_failed_tool_reads_never_publish_citations(store):
    head = prior(store, "Thuge", answer="가" * 50000)
    _, ev = scene(store, head)
    opts = SimpleNamespace(web=False, target=None)
    access = tools.Access(ev, {}, opts, None, lambda db: None, time.monotonic() + 10)

    def run():
        call = dict(name="read", call_id="test", arguments=dump(dict(source=head, start=1, count=1)))
        item, audit = asyncio.run(access.run(call, 0))
        assert item["call_id"] == "test" and not ev.refs
        assert json.loads(item["output"])["error"] == audit["outcome"]
        return audit["outcome"]

    assert run() == "range_too_large"
    with store.db() as db:
        db.execute("insert into withheld values('self', ?)", (head,))
    assert run() == "unavailable_or_invalid_request"
    access.until = time.monotonic() - 1
    assert run() == "time_budget"


def test_solar_c1_null_only_normalizes_unscoped_search(store, solar_store):
    p = solar.provider(store.root.parent / "budget", api_key="synthetic-only", limit_usd=0.1)
    d1 = ingest(store, "self", "brief.txt", b"quartz version one")
    d2 = ingest(store, "self", "brief.txt", b"quartz version two")
    other = ingest(store, "other", "brief.txt", b"quartz other user")
    revoked = ingest(store, "self", "withdrawn.txt", b"quartz revoked")
    with store.db() as db:
        db.execute("update sources set approved=1 where id<>?", (revoked,))

    def search(source, *, files=(), question="자료 검색", target=None, provider=p):
        ev = tools.Sources(store, "self", 1, False, False, p.key.rsplit("/", 1)[0])
        row = dict(attachments=dump(files), question=question, workspace="project")
        opts = SimpleNamespace(web=False, target=target)
        access = tools.Access(ev, row, opts, provider, lambda db: None, time.monotonic() + 10)
        args = dump(dict(collection="documents", query="quartz", source=source))
        call = dict(name="search", call_id="c1", arguments=args)
        item, receipt = asyncio.run(access.run(call, 0))
        assert call["arguments"] == args
        assert revoked not in item["output"] and other not in item["output"]
        return receipt["outcome"], {ref["source"] for ref in ev.refs}

    assert search("null") == search(None) == ("returned", {d1, d2})
    assert search(d1) == ("returned", {d1})
    for opts in [dict(files=[d2]), dict(question=d2), dict(question="brief.txt 확인"), dict(target="T0")]:
        assert search("null", **opts) == ("invalid_search_source_scope", set())
    assert not search("null", provider=SimpleNamespace(key="non-solar/dummy"))[1]
    assert not search("NULL")[1]


def test_conversation_citation_includes_entire_matching_interval(store):
    original = "자료" * 410 + "누락방지표식 " + "검증" * 30
    first = prior(store, "Tfirst", answer=original)
    _, ev = scene(store, first)
    hits = ev.tool("search", {"collection": "conversations", "query": "누락방지표식", "source": None}, dense=False)
    hit = next(h for h in hits if h["source"] == first and "@answer:" in h["range_source"])
    assert hit["excerpt"] == original == read(ev, hit["range_source"])["body"]
    with store.db() as db:
        db.execute("insert into withheld values('self',?)", (first,))
    assert not ev.tool("search", {"collection": "conversations", "query": "누락방지표식", "source": None}, dense=False)
