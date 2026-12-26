"""Exercise chat inputs with local, deterministic query and passage vectors."""
from contextlib import closing, nullcontext
import json
import sqlite3
from types import SimpleNamespace

import numpy as np
import pytest

from galpi.backend import materials
from galpi.backend.store import dump
from galpi.core import nemotron
from galpi.writing import personal, semantic
from tests.galpi.test_account_continuity import say
from tests.galpi.test_accounts import SECOND, browsers, register
from tests.galpi.test_application import action, result
from tests.galpi.test_personal_skills import act, pin, upload
from tests.galpi.test_website import site, _thread
from tests.galpi.test_writing import compose


def _encoder(monkeypatch, site, record):
    def encode(texts, role):
        record(texts, role)
        vectors = []
        for text in texts:
            v = np.zeros(nemotron.CONTRACT.dim, np.float32)
            v[0 if role == "query" or "배상액" in text else 1] = 1
            vectors.append(v)
        return vectors

    index = site.web.work.state.store.history_index
    monkeypatch.setattr(type(index), "cold_encoder", property(lambda self: False))
    monkeypatch.setattr(materials, "embed", encode)
    monkeypatch.delenv("CHATNEXT_EMBEDDING", raising=False)


@pytest.mark.parametrize("copy", [False, True])
def test_deep_pending_semantic_match_in_manual_and_auto(browsers, site, monkeypatch, copy):
    a, b = browsers(), browsers()
    register(a)
    register(b, SECOND)
    # Test both no lexical match and an incidental common heading on every row.
    label = "상담 " if copy else ""
    text = "\n".join(f"{label}머리말 {i}" for i in range(600)) + "\n" + label + "본문" * 3000 + "배상액은 38만원"
    public = upload(a, "manual.txt", text)
    private = upload(a, "secret.txt", "SECRET 배상액")
    item = act(a, "save", title="민원 상담", prompt="절차 안내", audience="all", attachments=[
        dict(source=public, role="knowledge", share=True),
        dict(source=private, role="knowledge")]).json()
    if copy:
        item = act(b, "copy", **pin(item)).json()
        a.delete("/work/luna/api/files/" + public).raise_for_status()
    seen = []
    _encoder(monkeypatch, site, lambda texts, role: seen.append((texts, role)))
    luna, solar = site.models
    q = "민원 상담으로 손해 보상금을 알려줘"
    # A directly selected public skill need not be in the auto menu.
    path = _thread(b)
    say(b, path, "solar", q, onedit=compose(**pin(item)))
    assert "배상액은 38만원" in dump(solar.inputs)
    assert b.get(path).json()["turns"][-1]["receipts"][-1]["writingSkill"]["deliveredSha256"]
    if not copy:
        act(b, "add", **pin(item), added=True).raise_for_status()
    luna.replies = [action("writing_method", "pick", method=item["key"], scope="document"), "안내"]
    say(b, _thread(b), "luna", q, writing_mode="auto")
    assert "배상액은 38만원" not in dump(luna.inputs[0])
    delivered = result(luna, "pick")
    assert "배상액은 38만원" in delivered["guidance"]
    assert delivered["knowledge_scope"] and "not_a_source" not in delivered
    assert "머리말" not in dump([luna.inputs, solar.inputs])
    assert "SECRET" not in dump([luna.inputs, solar.inputs, seen])
    assert all(len(texts) <= semantic.PENDING_LIMIT for texts, _ in seen)


def test_manual_revocation_between_retrieval_and_release(browsers, site, monkeypatch):
    a, b = browsers(), browsers()
    register(a)
    register(b, SECOND)
    doc = upload(a, "cancel.txt", "배상액은 23만원")
    item = act(a, "save", title="민원 상담", prompt="절차 안내", audience="all",
               attachments=[dict(source=doc, role="knowledge", share=True)]).json()
    revoked = []

    def revoke(texts, role):
        if role == "passage" and "배상액" in dump(texts):
            act(a, "delete", **pin(item)).raise_for_status()
            revoked.append(True)

    _encoder(monkeypatch, site, revoke)
    response = b.post(_thread(b) + "/send", json=dict(
        text="얼마나 보상받나요?", model="solar", auto_tools=True,
        approve=True, onedit=compose(**pin(item))))
    done = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")][-1]
    assert revoked and done["value"]["status"] == "cancelled"
    assert not site.models[1].inputs


def test_pending_deduplicates_and_reaches_last_file(monkeypatch):
    monkeypatch.delenv("CHATNEXT_EMBEDDING", raising=False)
    db = sqlite3.connect(":memory:")
    db.executescript("CREATE TABLE blocks(source,n,vec_contract,vec,body); CREATE TABLE galpi_skill_passages(material,n,body);"
                     "CREATE TABLE galpi_skill_vectors(kind,item,fingerprint,contract,vec);")
    assets = [dict(id=i, source=None, material=i) for i in range(personal.MAX_MATERIALS)]
    db.executemany("INSERT INTO galpi_skill_passages VALUES(?,?,?)",
                   ((a["id"], n, "특별 조항" if n == 180 else "반복된 안내") for a in assets for n in range(200)))
    with nemotron.selected():
        _, missing = semantic.passages(db, assets, None)
    assert len(missing) <= semantic.PENDING_LIMIT
    assert {k for k, n, text in missing if text == "특별 조항" and n == 180} == {a["id"] for a in assets}
    db.close()


def test_indexed_or_short_files_do_not_waste_the_pending_budget(monkeypatch):
    monkeypatch.delenv("CHATNEXT_EMBEDDING", raising=False)
    db = sqlite3.connect(":memory:")
    db.executescript("CREATE TABLE blocks(source,n,vec_contract,vec,body); CREATE TABLE galpi_skill_passages(material,n,body);"
                     "CREATE TABLE galpi_skill_vectors(kind,item,fingerprint,contract,vec);")
    db.executemany("INSERT INTO blocks VALUES('long',?,NULL,NULL,?)", ((i, str(i)) for i in range(80)))
    db.execute("INSERT INTO galpi_skill_passages VALUES('copy',1,'짧은 안내문')")
    assets = [dict(id="a", source="long", material=None), dict(id="b", source="indexed", material=None),
              dict(id="c", source=None, material="copy")]
    with nemotron.selected():
        q = np.zeros(nemotron.CONTRACT.dim, np.float32)
        q[0] = 1
        db.execute("INSERT INTO blocks VALUES('indexed',1,?,?,'기존 색인')", (nemotron.CONTRACT.key, q.tobytes()*2))
        ranked, missing = semantic.passages(db, assets, q)
    assert ranked["b"] == (1., 1) and ("c", 1, "짧은 안내문") in missing
    assert sum(key == "a" for key, _, _ in missing) == semantic.PENDING_LIMIT - 1
    db.close()


def _passage_test(monkeypatch, rows):
    """An idealized local index. No provider or encoder is loaded."""
    monkeypatch.delenv("CHATNEXT_EMBEDDING", raising=False)
    question = "잃어버린 물건은 어디서 찾나요?"
    asset = dict(role="knowledge", source="doc", material=None, id="a")
    vector = np.zeros(nemotron.CONTRACT.dim, np.float32)
    vector[0] = 1
    encoded = []

    def encode(texts, role):
        assert role == "passage"
        encoded.extend(texts)
        return [vector * (.9 if "유실물" in text else .01) for text in texts]

    monkeypatch.setattr(materials, "embed", encode)
    with nemotron.selected(), closing(sqlite3.connect(":memory:")) as db:
        db.executescript("CREATE TABLE blocks(source,n,vec_contract,vec,body); CREATE TABLE galpi_skill_passages(material,n,body);"
                     "CREATE TABLE galpi_skill_vectors(kind,item,fingerprint,contract,vec);")
        for n, (body, score) in enumerate(rows):
            blob = None if score is None else (vector * score).tobytes() * 2
            db.execute("INSERT INTO blocks VALUES('doc',?,?,?,?)", (n, nemotron.CONTRACT.key, blob, body))
        store = SimpleNamespace(db=lambda: nullcontext(db))
        positions = personal._matches(store, lambda _: [asset], vector, question, "", None)
        return personal._excerpt(db, asset, personal.keywords(question), 16384, positions["a"]), encoded


@pytest.mark.parametrize("score", [1., .01])
def test_indexed_long_paragraph_delivers_the_scored_window(monkeypatch, score):
    # The full paragraph can score higher than any excerpt, or its prefix
    # may have been truncated before the relevant line.
    long = "서문" * 4900 + "유실물은 서관에서 인계합니다."
    text, encoded = _passage_test(monkeypatch, [(long, score)])
    assert "유실물은 서관" in text
    assert 0 < len(encoded) <= semantic.PENDING_LIMIT
    assert all(len(part) <= semantic.EXCERPT for part in encoded)


@pytest.mark.parametrize("start", [0, 2 * semantic.EXCERPT])
def test_semantic_window_is_not_moved_to_a_later_keyword(monkeypatch, start):
    text = "가" * start + "유실물은 서관에서 인계합니다." + "나" * 800 + "어디서 구매한 상품인가요?"
    guide, encoded = _passage_test(monkeypatch, [(text, .8), ("다" * 1000, .5)])
    assert "유실물은 서관" in guide and "상품" not in guide
    assert encoded and not any("다다다" in part for part in encoded)


@pytest.mark.parametrize("score", [.8, None])
def test_one_keyword_leaves_room_for_a_stronger_semantic_hit(monkeypatch, score):
    article = "유실물은 서관에서 인계합니다."
    unrelated = "어디서 구매한 상품인가요?"
    guide, encoded = _passage_test(monkeypatch, [(article, score), (unrelated, .01)])
    assert article in guide and unrelated in guide
    assert encoded == ([article] if score is None else [])
    guide, _ = _passage_test(monkeypatch, [(article, .01), (unrelated, .01)])
    assert unrelated in guide and article not in guide


def test_two_keyword_hits_use_both_slots_without_extra_encoding(monkeypatch):
    first, second = "잃어버린 우산은 1층", "물건 보관은 2층"
    guide, encoded = _passage_test(monkeypatch, [(first, None), (second, None), ("유실물은 서관", None)])
    assert first in guide and second in guide and "서관" not in guide
    assert not encoded


def test_reuse_after_model_switch_still_checks_publication(browsers, site, monkeypatch):
    author, reader = browsers(), browsers()
    register(author)
    register(reader, SECOND)
    source = upload(author, "manual.txt", "배상액은 38만원")
    shared = act(author, "save", title="민원 상담", prompt="기준에 맞게 작성", audience="all",
                 attachments=[dict(source=source, role="knowledge", share=True)]).json()
    seen = []
    _encoder(monkeypatch, site, lambda texts, role: seen.extend(texts) if role == "passage" else None)
    for m in ["luna", "solar"]:
        say(reader, _thread(reader), m, "얼마나 보상받나요?", onedit=compose(**pin(shared)))
    assert seen.count("배상액은 38만원") == 1
    assert all("배상액은 38만원" in dump(model.inputs) for model in site.models[:2])
    author.put("/work/luna/api/files/"+source+"/permission", json={"enabled": False}).raise_for_status()
    assert act(reader, "get", key=shared["key"]).status_code == 403
    calls = len(site.models[0].inputs)
    response = reader.post(_thread(reader)+"/send", json=dict(
        text="얼마나 보상받나요?", model="luna", approve=True, onedit=compose(**pin(shared))))
    assert not response.is_success
    assert calls == len(site.models[0].inputs)


def test_short_footer_does_not_displace_end_of_copied_paragraph():
    windows = [((1, i), str(i)) for i in range(23)] + [(2, "footer")]
    limited = semantic._spread(windows, semantic.PENDING_LIMIT)
    for share in (2, 8, 16):
        batch = semantic._spread(limited, share)
        assert len(batch) == share and batch[-2:] == windows[-2:]
        if share > 2:
            assert batch[0] == windows[0]
    assert semantic._spread(windows, 1) == windows[-1:]
