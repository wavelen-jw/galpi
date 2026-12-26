"""Exercise chat inputs with local, deterministic query and passage vectors."""
import json
import sqlite3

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
    assert "배상액은 38만원" in result(luna, "pick")["guidance"]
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
    db.executescript("CREATE TABLE blocks(source,n,vec_contract,vec,body); CREATE TABLE galpi_skill_passages(material,n,body);")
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
    db.executescript("CREATE TABLE blocks(source,n,vec_contract,vec,body); CREATE TABLE galpi_skill_passages(material,n,body);")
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
