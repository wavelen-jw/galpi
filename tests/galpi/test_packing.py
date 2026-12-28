"""Capacity and verified address tests. Only temporary local stores, no network."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from galpi.core import context
from tests.core.test_context import prior, store
from tests.core.test_execution import Wire
from galpi.backend.compaction import Capabilities
from galpi.backend.runtime import limits
from galpi.backend.store import dump
from galpi.packing import _groups, _parts, refill
from galpi.runtime import Run, generate
from tests.galpi.test_projection import package, put, table


def raw(n=160, width=130):
    return "\n".join(f"{i} " + "z" * width for i in range(1, n+1)).encode()


def files(st):
    return [put(st, raw(), "report.txt")] + [
        put(st, f"section {i}".encode(), f"note{i}.txt") for i in range(10)]


def make(st, previous=None, ids=(), *, select=None, question="original request", wire=None):
    key = prior(st, "Trunning", previous, question=question, status="running",
                answer="", attachments=dump(ids))
    params = SimpleNamespace(target=select, web=False, history=False, correction=False)
    instance = Run(st, "self", key, params, wire or Wire([]), None)
    return instance, instance.view()


def doc(frame, index=0):
    return [r for r in frame.records if "blocks" in r][index]


def previous(st, sid, n, *, parent=None, answer="see [S1]", sources=None, **kw):
    with st.db() as db:
        row = db.execute("select s.name, b.loc from sources s join blocks b on b.source=s.id "
                         "where s.id=? and b.n=?", (sid, n)).fetchone()
    ref = dict(source=sid, location=row["loc"], title=row["name"])
    return prior(st, "Td", parent, attachments=dump(sources or [sid]), refs=dump([ref]),
                 answer=answer, **kw)


def collapsed(frames):
    snapshot = {id(r): r.copy() for f in frames for r in f.records if "blocks" in r}
    for f in frames[:-1]:
        f.index_files()
    return snapshot


def test_surplus_reaches_uneven_files_without_moving_or_replacing_view(store):
    original = files(store)
    run, frames = make(store, ids=original)
    now = frames[-1]
    initial = doc(now)["passages"].copy()
    old = run.evidence.refs.copy()
    assert len(initial) < 160
    items, audit = refill(run, frames, {}, {}, 200_000)
    assert items[-1]["content"][-1]["text"] == "original request"
    assert [r["source"] for r in now.records if "blocks" in r] == original
    assert sum(limits(_parts(r)) for r in now.records if "blocks" in r) <= 160_000
    assert all(row in doc(now)["passages"] for row in initial)
    assert "access" not in doc(now) and "ranges" not in doc(now)
    assert run.evidence.refs[:len(old)] == old
    assert [r["n"] for r in doc(now)["passages"]] == list(range(1, 161))
    assert audit["added_blocks"] == 160 - len(initial)
    new = next(x for x in doc(now)["passages"] if x not in initial)
    b, = run.evidence.tool("read", dict(source=new["ref"], start=1, count=1))
    assert (b["n"], b["body"]) == (new["n"], new["body"])
    assert not refill(run, frames, {}, {}, 200_000)


def test_previous_citation_beats_file_order_and_keeps_original_position(store):
    sid = put(store, raw(18, 700), "older.txt")
    tid = previous(store, sid, 17)
    run, view = make(store, tid)
    shortened = collapsed(view)
    items, event = refill(run, view, shortened, {}, 1_200)
    assert event["linked_groups"] == 1
    assert [(r["n"], r["ref"]) for r in doc(view[0])["passages"]] == [(17, "S1")]
    assert "Partial" in doc(view[0])["access"]
    assert [x["role"] for x in items] == ["user", "assistant", "user"]
    assert items[1]["content"] == "see [S1]"
    assert sid not in dump(items[-1]) and "z"*200 in dump(items[0])
    assert view[-1].question == "original request"


def test_explicit_answer_precedes_latest_and_restores_the_exact_old_address(store):
    sid = put(store, raw(18, 700), "old.txt")
    tid = previous(store, sid, 15)
    with store.db() as db:
        refs = db.execute("select refs from turns where id=?", (tid,)).fetchone()[0]
    head = prior(store, "Tother", tid, refs=refs)
    run, view = make(store, head, select=tid)
    _, event = refill(run, view, collapsed(view), {}, 1_200)
    assert doc(view[0])["passages"][0]["n"] == 15 and event["linked_groups"] == 1
    assert any(r.get("selected_answer") == tid for r in view[-1].records)


@pytest.mark.parametrize("reason", ["unknown", "quoted", "changed", "ambiguous", "incomplete"])
def test_stale_or_invalid_assistant_links_have_no_priority(store, reason):
    sid = put(store, raw(20, 700), "prior.txt")
    answer = {"unknown": "[S600]", "quoted": "hello"}.get(reason, "see [S1]")
    tid = previous(store, sid, 18, answer=answer)
    if reason == "ambiguous":
        with store.db() as db:
            db.execute("update blocks set loc=(select loc from blocks where source=? and n=18) "
                       "where source=? and n=19", (sid, sid))
    run, view = make(store, tid, question="quoted [S1]")
    if reason == "changed":
        run.evidence.refs[0] = {"source": sid, "title": "prior.txt", "location": "file"}
    if reason == "incomplete":
        view[0].answer = "[S1] …"
    _, event = refill(run, view, collapsed(view), {}, 1_200)
    assert not event["linked_groups"]
    assert [r["n"] for r in doc(view[0])["passages"]] == [1]


def test_oversize_source_exact_paragraph_not_its_siblings(store):
    sid = put(store, raw(600, 540), "large.txt")
    # Even an individually oversized text file keeps a verifiable original address.
    tid = previous(store, sid, 299)
    run, view = make(store, tid)
    assert "access" in doc(view[0])
    snapshot = collapsed(view)
    _, event = refill(run, view, snapshot, {}, 1_020)
    assert event["linked_groups"] == 1
    assert [r["n"] for r in doc(view[0])["passages"]] == [299]
    assert "access" in doc(view[0])


def test_duplicate_attachments_and_conflicting_editions_do_not_gain_extra_copies(store):
    first = put(store, raw(60), "edition.txt")
    other = put(store, raw(61), "edition.txt")
    alias = put(store, raw(60), "renamed.txt")
    tid = previous(store, first, 18, sources=[first, other, alias])
    run, view = make(store, tid)
    snap = collapsed(view)
    assert not refill(run, view, snap, {}, 200_000)
    assert all(not r.get("passages") for r in view[0].records)


def test_reattach_skips_old_copy(store):
    sid = put(store, raw(10), "a.txt")
    head = previous(store, sid, 3)
    run, view = make(store, head, ids=[sid])
    saved = {id(doc(view[0])): doc(view[0]).copy()}
    view[0].index_files()
    assert not refill(run, view, saved, {}, 8_000)
    assert "passages" in doc(view[-1]) and "passages" not in doc(view[0])


def test_joined_and_nested_cells_restore_together_or_remain_addressable(store):
    body = lambda x: '<p><run charPrIDRef="1"><t>' + x + '</t></run></p>'
    name = put(store, package(table(body('parent')+table(body('inside'))+body('tail'))))
    head = previous(store, name, 2)
    run, view = make(store, head)
    before = doc(view[0])["passages"].copy()
    assert len(before) == 3
    snap = collapsed(view)
    assert not refill(run, view, snap, {}, 220)
    assert "passages" not in doc(view[0])
    _, event = refill(run, view, snap, {}, 8_000)
    assert event["linked_groups"] == 1
    assert doc(view[0])["passages"] == before
    assert doc(view[0])["passages"][1]["cell"]["parentCell"]
    assert "access" not in doc(view[0])


def test_no_new_mid_paragraph_or_partial_sheet():
    rows = [{"body":"a"*10000}, {"body":"tail"}, {"body":"xyz"}, {"cells":["x"]}, {"cells":["y"]}]
    assert [len(g) for g in _groups(rows)] == [2, 1, 2]


@pytest.mark.parametrize("boundary", ["revoked", "epoch"])
def test_grant_rechecked_before_text_reappears(store, boundary):
    sid = put(store, raw(10), "a.txt")
    head = previous(store, sid, 2)
    run, view = make(store, head)
    snap = collapsed(view)
    with store.db() as db:
        if boundary == "revoked":
            db.execute("update sources set approved=0 where id=?", (sid,))
        else:
            db.execute("update users set epoch=epoch+1 where id='self'")
    with pytest.raises(PermissionError):
        refill(run, view, snap, {}, 2_000)


def test_branch_workspace_and_withdrawal(store):
    sid = put(store, raw(10), "a.txt")
    head = previous(store, sid, 2)
    prior(store, "Tsibling", answer="OFFBRANCH")
    with store.db() as db:
        db.execute("insert into withheld values('self',?)", (head,))
    foreign = prior(store, "Telse", head, workspace="other", answer="OUTSIDE")
    run, frames = make(store, foreign)
    assert len(frames) == 1
    assert not refill(run, frames, {}, {}, 99_000)
    assert all(s not in dump(context.flatten(frames)) for s in ("OFFBRANCH", "OUTSIDE", "zzzzzzzzzz"))


def test_whole_older_exchange_can_reopen_but_never_partly(store):
    old = prior(store, "Told", question="before"*210, answer="reply"*290)
    run, frames = make(store, old)
    original = context.flatten(frames)
    prev = frames[0]
    history = {old: (prev.question, prev.answer)}
    prev.shorten("question")
    prev.shorten("answer")
    assert not refill(run, frames, {}, history, 30)
    assert len(prev.shortened) == 2
    items, audit = refill(run, frames, {}, history, 6_000)
    assert items == original and audit["restored_exchanges"] == 1


def execute(run):
    events = []

    async def emit(k, v):
        events.append((k, v))

    asyncio.run(generate(run.store, run.owner, run.turn, run.params, run.provider, emit))
    assert events[-1][0] == "done" and events[-1][1]["status"] == "completed"
    assert len(run.provider.calls) == 1
    msg, final, cap = run.provider.calls[0]
    assert not final and cap == run.provider.capabilities.output
    return msg, events[-1][1]["receipts"]


@pytest.mark.parametrize("exact", [True, False])
def test_different_provider_windows_keep_tool_reserve(store, exact):
    wire = Wire(["ok"])
    wire.capabilities = Capabilities(35_000, 4_000, exact_count=exact)
    wire.compact_at = 20_000
    calls = []

    async def count(items, tools):
        calls.append(limits(items))
        return (limits(items)+limits(tools))//4 + 2_048

    wire.count_input = count
    run, frames = make(store, ids=files(store), wire=wire)
    fixed = context.flatten(frames)
    request, receipts = execute(run)
    assert request[-1]["content"][-1] == fixed[-1]["content"][-1]
    rec = json.loads(request[-1]["content"][0]["text"].removeprefix(context.BOUNDARY))[0]
    assert all(x in rec["passages"] for x in doc(frames[-1])["passages"])
    assert any(r.get("operation") == "attachment_refill" for r in receipts)
    if exact:
        assert calls and "access" not in rec
    else:
        assert not calls and "access" in rec
        assert limits(request)+run.overhead+4_000+31_000//8 <= 35_000


def test_cannot_commit_unsendable_grant_or_phantom_refs(store):
    wire = Wire(["ok"])
    wire.capabilities = Capabilities(34_000, 4_000, exact_count=True)
    wire.compact_at = 19_000
    run, frames = make(store, ids=files(store), wire=wire)
    base = context.flatten(frames)

    async def count(items, tools):
        return 9_000 if items == base else 33_999

    wire.count_input = count
    items, receipts = execute(run)
    assert items == base
    assert not any(r.get("operation") == "attachment_refill" for r in receipts)
    with store.db() as db:
        refs = json.loads(db.execute("select refs from turns where id=?", (run.turn,)).fetchone()[0])
    assert refs == run.evidence.refs


def test_unneeded_refill_is_a_noop_for_ordinary_chat(store):
    run, frames = make(store, previous=prior(store,"Tplain"), wire=Wire(["ok"]))
    items, receipts = execute(run)
    assert items == context.flatten(frames)
    assert not any(r.get("operation") == "attachment_refill" for r in receipts)


def test_limits_shared_between_large_and_small_existing_grants(store):
    ids = [put(store, raw(360, 300+i), f"mixed{i}.txt") for i in range(3)] + files(store)[1:]
    run, frames = make(store, ids=ids)
    records = [r for r in frames[-1].records if r.get("blocks")]
    before = [len(d["passages"]) for d in records]
    _, audit = refill(run, frames, {}, {}, 400_000)
    assert audit["documents"] == 3
    assert sum(limits(_parts(rec)) for rec in records) <= 160_000
    assert all(len(rec["passages"]) > old for rec, old in zip(records[:3],before))
    for r in records:
        assert [x["n"] for x in r["passages"]] == sorted(set(x["n"] for x in r["passages"]))
        assert bool("access" in r) == (len(r["passages"]) < r["blocks"])


def test_recovered_body_and_comment_have_same_structure_as_exact_read(store):
    para = '<p><run><t>before</t><ctrl><fieldBegin type="MEMO" id="1"><subList>' \
           '<p><run><t>review</t></run></p></subList></fieldBegin></ctrl><t>after</t></run></p>'
    sid = put(store, package(para))
    run, view = make(store, previous(store, sid, 1))
    snap = collapsed(view)
    refill(run, view, snap, {}, 8_000)
    p = doc(view[0])["passages"][0]
    b, = run.evidence.tool("read", dict(source=p["ref"], start=1, count=1))
    assert p["parts"] == b["parts"]
    assert any(x["kind"] == "review_comment" for x in p["parts"])


def test_older_exchange_reopened_after_real_fit_skips_a_larger_pair(store):
    before = "reopen-me" * 380
    large = "too-large-" * 4100
    old = prior(store, "Told", question="original text", answer=before)
    head = prior(store, "Tlatest", old, answer=large)
    wire = Wire(["ok"])
    wire.capabilities = Capabilities(40_000, 4096)
    run, frames = make(store, head, wire=wire)
    baseline, _ = context.fit(frames, 35_904 - 35_904//8 - run.overhead, None)
    assert before not in dump(baseline)
    sent, receipts = execute(run)
    assert before in dump(sent) and large not in dump(sent)
    assert any(r.get("restored_exchanges") == 1 for r in receipts)
    assert limits(sent) + run.overhead <= 35_904 - 35_904//8


def test_unrelated_files_cannot_gain_priority_from_prior_citation(store):
    old = put(store, raw(60, 700), "old.txt")
    new = put(store, b"other", "new.txt")
    run, view = make(store, previous(store, old, 33), [new])
    _, audit = refill(run, view, collapsed(view), {}, 1_140)
    assert audit["linked_groups"] == 0
    assert [x["n"] for x in doc(view[0])["passages"]] == [1]


def test_cited_table_is_completed_even_when_only_the_cited_cell_was_visible(store):
    p = '<p><run><t>first</t></run></p>'
    sid = put(store, package(table(p + p.replace("first", "second"))))
    run, view = make(store, previous(store, sid, 1))
    rec = doc(view[0])
    orig = rec.copy()
    rec["access"] = "selected"
    rec["passages"] = rec["passages"][:1]
    _, audit = refill(run, view, {id(rec): orig}, {}, 2_000)
    assert audit["linked_groups"] == 1 and audit["added_blocks"] == 1
    assert rec["passages"] == orig["passages"]


def test_repeated_source_does_not_fill_a_second_copy(store):
    sid = put(store, raw(80, 660), "twice.txt")
    tid = previous(store, sid, 11)
    many = [sid] + files(store)[1:]
    run, frames = make(store, tid, many)
    assert len(doc(frames[0])["passages"]) == 80
    assert len(doc(frames[-1])["passages"]) < 80
    assert not refill(run, frames, {}, {}, 180_000)


@pytest.mark.parametrize(("brackets", "expected"), [
    ("(S3·S4·S7·S8) 【S9】 （S5，S6）", {3,4,5,6,7,8,9}),
    ("(S1·S65) (S4) [link](S1·S3)", set()),
    ("[ S4 ] [S1, S2] [S4]", {1, 2, 4}),
    ("[S3，S7 – S10，S3]", {3, 7, 8, 9, 10}),
    ("[S1—S32, S33-S64]", set(range(1, 65))),
    ("[S1-S32, S33-S64, S3]", set()),
    ("[S0, S4] [S1,S65] [S2,wrong] [S1—S33] [S7-S6]", set()),
    ("[S1~S3] [S6-8]", {1, 2, 3, 6, 7, 8}),
    ("[S1, S" + "9" * 501 + "] [S4]", {4}),
])
def test_bracketed_sources_are_bounded_and_checked_as_a_group(brackets, expected):
    assert context._cited_numbers(brackets, 64) == expected


@pytest.mark.parametrize("selected", [False, True])
def test_grouped_assistant_references_address_the_same_visible_blocks(store, selected):
    sid = put(store, raw(26, 700), "notes.txt")
    with store.db() as db:
        refs = [dict(source=sid, title="notes.txt", location=row[0]) for row in db.execute(
            "select loc from blocks where source=? and n>=21 order by n", (sid,))]
    previous_id = prior(store, "Tcited", attachments=dump([sid]), refs=dump(refs),
                        answer="old [ S4 ] [S1, S2] [S3, S9] [S2]")
    run, frames = make(store, previous_id, select=previous_id if selected else None)
    _, audit = refill(run, frames, collapsed(frames), {}, 2_500)
    assert audit["linked_groups"] == 3
    expected = {"S1": 21, "S2": 22, "S4": 24}
    assert {b["ref"]: b["n"] for b in doc(frames[0])["passages"]} == expected
    if selected:
        mapping, = [r for r in frames[1].records if "citations_from_assistant" in r]
        assert mapping["sources"][0]["block_by_ref"] == expected


def test_optional_count_timeout_keeps_authorized_projection_and_no_phantom_links(store):
    wire = Wire(["ok"])
    wire.capabilities = Capabilities(34_000, 4_000, exact_count=True)
    wire.compact_at = 19_000
    run, frames = make(store, ids=files(store), wire=wire)
    base = context.flatten(frames)
    looked_at = []

    async def count(items, tools):
        if items == base:
            return 9_000
        looked_at.append(len(items))
        raise TimeoutError

    wire.count_input = count
    sent, receipts = execute(run)
    assert looked_at == [len(base)]
    assert sent == base and len(wire.calls) == 1
    with store.db() as db:
        assert json.loads(db.execute("select refs from turns where id=?", (run.turn,)).fetchone()[0]) == run.evidence.refs
    assert any(r.get("operation") == "refill_count_unavailable" for r in receipts)


@pytest.mark.parametrize("condition", ["revoked", "cancelled"])
def test_optional_measurement_never_masks_revocation_or_cancellation(store, condition):
    wire = Wire(["not allowed"])
    wire.capabilities = Capabilities(34_000, 4_000, exact_count=True)
    wire.compact_at = 19_000
    run, frames = make(store, ids=files(store), wire=wire)
    base = context.flatten(frames)
    events = []

    async def count(items, tools):
        if items == base:
            return 9_000
        if condition == "cancelled":
            raise asyncio.CancelledError()
        with store.db() as db:
            db.execute("update users set epoch=epoch+1 where id=?", (run.owner,))
        raise TimeoutError

    async def emit(k, payload):
        events.append((k, payload))

    wire.count_input = count
    asyncio.run(generate(run.store, run.owner, run.turn, run.params, wire, emit))
    assert events[-1][0] == "done" and events[-1][1]["status"] == "cancelled"
    assert not wire.calls


def test_native_attachments_stay_on_original_path_even_if_fit_drops_media(store):
    from base64 import b64decode
    from io import BytesIO
    from zipfile import ZipFile

    body = "".join("<p><run><t>%d %s</t></run></p>" % (j, "a" * 500) for j in range(80))
    hwpx = BytesIO(package(body))
    with ZipFile(hwpx, "a") as archive:
        archive.writestr("BinData/test.png", b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUB"
            "AScY42YAAAAASUVORK5CYII="))
    sid = put(store, hwpx.getvalue())
    wire = Wire(["ok"])
    wire.native_media = True
    wire.capabilities = Capabilities(34_000, 4_000, exact_count=True)
    wire.compact_at = 19_000

    async def count(items, tools):
        return limits(items)

    wire.count_input = count
    run, frames = make(store, previous(store, sid, 31), wire=wire)
    assert any(i["type"] == "input_image" for i in frames[0].media)
    _, receipts = execute(run)
    assert any(r.get("operation") == "view" for r in receipts)
    assert not any(r.get("operation") == "attachment_refill" for r in receipts)


@pytest.mark.parametrize("reverse", [True, False])
def test_aligned_editions_only_flag_different_originals(store, reverse):
    ids = [put(store, ("title\n\n"+body+"\n\nunchanged").encode(), "notice.txt")
           for body in ("report", "updated report")]
    if reverse:
        ids.reverse()
    _, frames = make(store, ids=ids)
    assert [doc(frames[-1], n)["different_body_at_n"] for n in (0, 1)] == [[2], [2]]
    frames[-1].index_files()
    assert all("different_body_at_n" not in d for d in frames[-1].records)
