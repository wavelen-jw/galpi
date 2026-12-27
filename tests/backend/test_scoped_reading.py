import json
import pytest
from galpi.backend.history import records, extract_range, segments
from galpi.backend.runtime import Evidence
from galpi.backend.sections import outline
from galpi.backend.materials import ingest
from tests.backend.test_chat import env, run, chat


def test_ranges_partition_original_unicode_and_preserve_roles():
    text = "이전 질문\n## 아래 절\n" + "가🚲 " * 900 + "\n| 마감 | 9일 |"
    records_ = list(records([dict(id="T1", question="원문", answer=text, created=12)]))
    answers = [r for r in records_ if r["location"].startswith("answer")]
    assert "".join(r["body"] for r in answers) == text
    for r in answers:
        assert extract_range({"answer": text}, r["location"])["body"] == r["body"]
    with pytest.raises(ValueError):
        extract_range({"answer": None}, answers[-1]["location"])


def test_outline_skips_markup_in_code_and_checks_date():
    b = [
        dict(text=v, locator=str(i))
        for i, v in enumerate(
            [
                "# 원본",
                "```",
                "# 예시",
                "```",
                "## 준비",
                "현장 메모",
                "회의 / 2026.02.31.",
                "1. 개요",
            ]
        )
    ]
    nav = outline("원본.md", b)
    assert all(r["title"] != "예시" for r in nav)
    assert not any("date" in r for r in nav)
    assert nav[-1]["end"] == len(b)


def test_scoped_doc_read_search_revoke_version_and_other_owner(env):
    c, p, s = env
    with s.db() as db:
        owner = db.execute("select id from users").fetchone()[0]
    e = Evidence(s, owner, 0, False, False, "test")
    data = "# 구판\n## 운송\n초록 상자\n# 신판\n## 소독\n파란 상자"
    doc = ingest(s, owner, "판본.md", data.encode())
    c.put(f"/api/files/{doc}/permission", json={"enabled": True})
    nav = e.tool("search", dict(query="", collection="outline", source=doc))
    item = next(r for r in nav["sections"] if r["title"] == "신판")
    within = e.tool(
        "search", dict(query="상자", source=item["source"], collection="documents")
    )
    if isinstance(within, dict):
        within = within["passages"]
    assert all(r["n"] >= 4 for r in within) and within
    original = e.tool("read", dict(source=item["source"], start=1, count=30))
    assert [r["n"] for r in original] == [4, 5, 6] and all(
        r["source"] == doc for r in original
    )
    with pytest.raises(PermissionError):
        Evidence(s, "foreign", 0, False, False, "test").tool(
            "read", dict(source=item["source"], start=1, count=1)
        )
    c.put(f"/api/files/{doc}/permission", json={"enabled": False})
    with s.db() as db:
        assert not db.execute("select 1 from document_outlines").fetchone()
    with pytest.raises(PermissionError):
        e.tool("read", dict(source=item["source"], start=1, count=1))


def test_history_range_read_and_correction_firewall(env):
    c, p, s = env
    cid = chat(c)
    p.next = ["## 점검\n표지의 열쇠는 남색 봉투에 둔다."]
    tid = run(c, cid, "일지", workspace="a")[-1]["value"]["turn"]
    with s.db() as db:
        o = db.execute("select id from users").fetchone()[0]
    evidence = Evidence(s, o, 0, False, False, "test", tid, "a")
    hits = evidence.tool(
        "search", dict(collection="conversations", query="남색", source=None)
    )
    cleaned = evidence.tool(
        "read", dict(source=hits[0]["range_source"], start=1, count=1)
    )
    assert cleaned["role"] == "answer" and "남색" in cleaned["body"]
    with pytest.raises(PermissionError):
        Evidence(s, o, 0, False, False, "test", tid, "b").tool(
            "read", dict(source=hits[0]["range_source"], start=1, count=1)
        )
    with s.db() as db:
        s.invalidate(db, o)
    with pytest.raises(ValueError):
        Evidence(s, o, 1, False, False, "test", tid, "a").tool(
            "read", dict(source=hits[0]["range_source"], start=1, count=1)
        )


def test_scoped_range_reindex_resumes_and_revoke_drops_vectors(tmp_path, monkeypatch):
    import numpy as np
    from galpi.backend import materials, reindex
    from galpi.backend.store import Store

    monkeypatch.setenv("CHATNEXT_EMBEDDING", "e5")
    monkeypatch.setattr(reindex, "encoder", lambda: True)
    monkeypatch.setattr(
        materials,
        "embed",
        lambda texts, role: [np.zeros(materials.contract().dim, np.float32) for _ in texts],
    )
    s = Store(tmp_path)
    s.identity("test")
    s.bind_destination("test")
    with s.db() as db:
        owner = db.execute("select id from users").fetchone()[0]
        for i in range(18):
            db.execute(
                """insert into turns(id,owner,question,answer,status,attachments,epoch,provider,created,workspace)
                        values(?,?,?,?,'completed','[]',0,'test/local',?,?)""",
                (
                    f"T{i}",
                    owner,
                    f"질문 {i}",
                    f"답변 {i}",
                    i,
                    "lab" if i < 17 else "other",
                ),
            )
        db.execute(
            "insert into record_vectors values(?,?,?,?,?)",
            (owner, "T0", "old", bytes(2048), "old"),
        )
    first = reindex.rebuild(s, owner, "lab", "test", max_batches=1)
    assert first["paused"] and first["updated_records"] == 24
    second = reindex.rebuild(s, owner, "lab", "test")
    assert not second["paused"] and second["updated_records"] == 10
    assert reindex.rebuild(s, owner, "lab", "test")["updated_records"] == 0
    with s.db() as db:
        assert not db.execute(
            "select 1 from record_vectors where record='T0' or record like 'T17@%'"
        ).fetchone()
        s.invalidate(db, owner)
        assert not db.execute(
            "select 1 from record_vectors where owner=?", (owner,)
        ).fetchone()
