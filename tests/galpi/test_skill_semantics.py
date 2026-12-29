"""Synthetic local vectors only. Verification at the model input and ACL boundaries."""
from contextlib import nullcontext
from types import SimpleNamespace

import numpy as np
import pytest

from galpi.backend import embeddings, materials
from galpi.backend.store import dump
from galpi.core import nemotron
from galpi.core.query_vectors import QueryVectors
from galpi.writing import semantic
from galpi.writing.lookup import Lookup, shortlist
from tests.galpi.test_account_continuity import say
from tests.galpi.test_accounts import SECOND, browsers, register
from tests.galpi.test_application import action, result
from tests.galpi.test_personal_skills import global_skill_sharing, act, pin, upload
from tests.galpi.test_skill_selection import capture
from tests.galpi.test_website import site, _thread


def test_semantic_position_and_lexical_fallback():
    items = {str(i): dict(title=f"방문 {i}", description="방문") for i in range(4)}
    items["x"] = dict(title="교통비", description="요금")
    assert list(shortlist(items, "방문 1", None)) == ["1", "0", "2"]
    assert list(shortlist(items, "방문 1", None, {"x": .6, "3": .01})) == ["1", "x", "0"]
    assert list(shortlist(items, "방문 1", "2", {"x": .6, "3": .01})) == ["2", "1", "x", "0"]
    assert list(shortlist(items, "방문 1과 방문 2", None, {"x": .6, "3": .4})) == ["1", "2", "x"]


def test_refine_respects_withdrawal_and_minimum_score(monkeypatch):
    lookup = Lookup()
    lookup.pool = {"x": dict(title="행정 상담", description="시민의 불편 신고")}
    lookup.query = "어디로 찾아가야 할까요?"
    lookup.failed = True
    monkeypatch.setattr(semantic, "score", lambda *_: pytest.fail("withdrawn menu"))
    assert lookup.refine(None) is None

    lookup.failed = False
    monkeypatch.setattr(semantic, "score", lambda *_: (None, {"x": semantic.MIN_SCORE - .01}))
    assert lookup.refine(None) is None
    assert not lookup.methods


def test_reuse_question_and_versioned_metadata(monkeypatch):
    index = SimpleNamespace(cold_encoder=False, query_vectors=QueryVectors(), foreground=lambda _: nullcontext())
    question = "개인 질의"
    cache = {(nemotron.CONTRACT.key, question): np.array([1., 0.])}
    ev = SimpleNamespace(store=SimpleNamespace(history_index=index), scope="account", query_cache=cache)
    skill = dict(key="x", title="제목", description="사용 시점", sha256="v1", prompt="NEVER_ENCODE")
    queries = []
    def encode(texts, role):
        queries.append((role, texts))
        return [np.array([1., 0.]) for _ in texts]
    monkeypatch.setattr(materials, "embed", encode)
    monkeypatch.delenv("CHATNEXT_EMBEDDING", raising=False)
    with nemotron.selected():
        semantic.prime(ev.store, skill)
        assert semantic.score(ev, {"x": skill}, "안녕하세요!") == (None, {})
        for _ in range(2):
            assert semantic.score(ev, {"x": skill}, question)[1] == {"x": 1.}
        assert queries == [("passage", ["제목 사용 시점"])]
        assert "제목" not in repr(index.query_vectors.skill_vectors)
        semantic.score(ev, {"x": dict(skill, sha256="v2", title="다른 제목")}, question)
        assert queries[-1] == ("passage", ["다른 제목 사용 시점"])
        index.cold_encoder = True
        assert semantic.score(ev, {"x": skill}, question) == (None, {})
        index.cold_encoder = False
        def down(*args):
            raise embeddings.EmbeddingError("unavailable")
        monkeypatch.setattr(materials, "embed", down)
        assert semantic.score(ev, {"x": skill}, "새 질문") == (None, {})
        semantic.prime(ev.store, dict(skill, sha256="v3"))


@pytest.mark.parametrize("copy", [False, True])
def test_semantic_share_and_independent_copy(browsers, site, monkeypatch, copy, global_skill_sharing):
    a, b = browsers(), browsers()
    register(a)
    register(b, SECOND)
    published = upload(a, "public.txt", "시청 민원실 접수처는 서관입니다.")
    unpublished = upload(a, "private.txt", "UNPUBLISHED")
    skill = act(a, "save", title="행정 상담", description="시민의 불편 신고",
                prompt="LOCATION_GUIDE", audience="all", attachments=[
                    dict(source=published, role="knowledge", share=True),
                    dict(source=unpublished, role="knowledge", share=False)]).json()
    act(a, "save", title="NOT_ADDED", prompt="PRIVATE_PROMPT", audience="all").raise_for_status()
    if copy:
        skill = act(b, "copy", **pin(skill)).json()
        a.put("/work/luna/api/files/"+published+"/permission", json={"enabled": False}).raise_for_status()
    else:
        act(b, "add", **pin(skill), added=True).raise_for_status()
    key = skill["key"]
    path = _thread(b)
    luna, solar = site.models
    menus = capture(luna)
    recorded = []
    def encode(texts, role):
        recorded.extend(texts)
        # New members also have starter editions. Give unrelated titles an
        # orthogonal vector so the top matches do not depend on registration order.
        vectors = np.zeros((len(texts), nemotron.CONTRACT.dim), np.float32)
        for i, text in enumerate(texts):
            related = role == "query" or "행정 상담" in text or "서관" in text
            vectors[i, 0 if related else 1] = 1
        return list(vectors)

    monkeypatch.setattr(materials, "embed", encode)
    index = site.web.work.state.store.history_index
    monkeypatch.setattr(type(index), "cold_encoder", property(lambda self: False))
    monkeypatch.delenv("CHATNEXT_EMBEDDING", raising=False)
    luna.replies = [action("writing_method", "pick", method=key), "서관"]
    q = "어디로 찾아가야 할까요?"
    say(b, path, "luna", q, writing_mode="auto")
    assert menus[0]["parameters"]["properties"]["method"]["enum"] == [key]
    assert "서관" not in dump(luna.inputs[0]) and "LOCATION_GUIDE" not in dump(luna.inputs[0])
    assert "서관" in result(luna, "pick")["guidance"]
    assert all(x not in dump(recorded) for x in ("UNPUBLISHED", "NOT_ADDED", "PRIVATE_PROMPT", "LOCATION_GUIDE"))
    assert recorded.count(q) == 1
    if not copy:
        act(b, "add", **pin(skill), added=False).raise_for_status()
        follow = capture(solar)
        say(b, path, "solar", q, writing_mode="auto")
        assert key not in dump(follow) and "LOCATION_GUIDE" not in dump(solar.inputs)
    else:
        size = len(recorded)
        say(b, _thread(b), "solar", "금액", writing_mode="off")
        assert "행정 상담" not in dump(recorded[size:])


def test_plain_indexed_vector_beats_filename_and_ignores_stale_contract(pg_session, monkeypatch):
    monkeypatch.delenv("CHATNEXT_EMBEDDING", raising=False)
    db = pg_session
    with nemotron.selected():
        contract = materials.contract()
        q = np.zeros(contract.dim, np.float32)
        q[0] = 1
        blank = np.zeros_like(q)
        for n, c, a, b in [(1, contract.key, q, blank), (2, contract.key, blank, q), (3, "stale", q, q)]:
            db.execute("INSERT INTO blocks(source,n,vec_contract,vec,body) VALUES(?,?,?,?,?)", ("s", n, c, a.tobytes()+b.tobytes(), str(n)))
        ranked, missing = semantic.passages(db, [dict(source="s", material=None, id="a")], q)
        assert ranked["a"] == (1., 2) and missing == [("a", 3, "3")]
        db.executemany("INSERT INTO blocks(source,n,vec_contract,vec,body) VALUES(?,?,?,?,?)",
                       (("large", i, contract.key, blank.tobytes() * 2, "") for i in range(128)))
        db.execute("INSERT INTO blocks(source,n,vec_contract,vec,body) VALUES(?,?,?,?,?)",
                   ("large", 128, contract.key, blank.tobytes()+q.tobytes(), "last"))
        ranked, missing = semantic.passages(db, [dict(source="large", material=None, id="b")], q)
        assert ranked["b"] == (1., 128) and not missing

def test_pending_budget_is_shared_between_selected_files(pg_session, monkeypatch):
    monkeypatch.delenv("CHATNEXT_EMBEDDING", raising=False)
    db = pg_session
    db.executemany("INSERT INTO blocks(source,n,body) VALUES(?,?,?)", (("s", i, f"original {i}") for i in range(80)))
    db.executemany("INSERT INTO galpi_skill_passages VALUES(?,?,?)", (("m", i, f"copy {i}") for i in range(80)))
    assets = [dict(id="a", source="s", material=None), dict(id="b", source=None, material="m")]
    with nemotron.selected():
        _, missing = semantic.passages(db, assets, None)
        assert len(missing) == semantic.PENDING_LIMIT
        for asset, name in (("a", "original"), ("b", "copy")):
            positions = [n for key, n, body in missing if key == asset and body == f"{name} {n}"]
            assert len(positions) == semantic.PENDING_LIMIT // 2
            assert positions[0] == 0 and positions[-1] == 79
            assert any(30 <= p <= 50 for p in positions)


def test_window_cache_is_bounded_and_scoped_to_asset_text_store_and_contract(monkeypatch):
    def new_index():
        return SimpleNamespace(query_vectors=QueryVectors(), foreground=lambda _: nullcontext())
    seen = []

    def encode(texts, role):
        assert role == "passage"
        seen.extend(texts)
        return [np.array([1., 0.]) for _ in texts]

    monkeypatch.delenv("CHATNEXT_EMBEDDING", raising=False)
    monkeypatch.setattr(materials, "embed", encode)
    a, b = new_index(), new_index()
    with nemotron.selected():
        first = ("file1", 1, "사적 원문")
        semantic._windows(a, [first, first])
        semantic._windows(a, [first, ("file1", 1, "달라진 내용"), ("file2", 1, "사적 원문")])
        semantic._windows(b, [first])
        assert seen == ["사적 원문", "달라진 내용", "사적 원문", "사적 원문"]
        assert "사적 원문" not in repr(a.query_vectors.passage_vectors)
        monkeypatch.setattr(materials, "contract", lambda: SimpleNamespace(key="changed"))
        semantic._windows(a, [first])
        assert len(seen) == 5
        for i in range(260):
            semantic._windows(a, [("file2", i, str(i))])
        assert len(a.query_vectors.passage_vectors) == 256
        # A hit in this batch can be evicted by the first new fragment.
        assert all(x is not None for x in semantic._windows(a, [first, ("file2", 4, "4")]))


def test_reapproval_notifies_index_for_linked_knowledge_only(browsers, site, monkeypatch):
    user = browsers()
    register(user)
    knowledge = upload(user, "knowledge.txt", "업무 절차" * 200)
    example = upload(user, "example.txt", "작성 사례")
    act(user, "save", title="안내", prompt="안내문을 작성합니다.", attachments=[
        dict(source=knowledge, role="knowledge"), dict(source=example, role="example")]).raise_for_status()
    requests = []
    index = site.web.work.state.store.history_index
    monkeypatch.setattr(index, "submit_skill", lambda owner, kind, item: requests.append((kind, item)))
    for source in (knowledge, example):
        for enabled in (False, True):
            user.put("/work/luna/api/files/" + source + "/permission", json=dict(enabled=enabled)).raise_for_status()
    assert requests == [("source", knowledge)]
