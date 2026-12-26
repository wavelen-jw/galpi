"""Result parity and query counts, independent of machine speed."""
import json

import numpy as np

from galpi.backend import materials
from galpi.backend.store import Store
from galpi import shared


def test_shared_history_search_reads_the_reachable_branch_once(tmp_path):
    store = Store(tmp_path)
    with store.db() as db:
        db.executemany(
            "INSERT INTO turns(id,owner,parent,question,answer) VALUES(?,?,?,?,?)",
            [
                ("base", "a", None, "공통 Straße", "답변"),
                ("one", "a", "base", "봄", "출발"),
                ("two", "a", "base", "가을", "출발"),
                ("sibling", "a", "base", "누락", "비공개"),
                ("foreign", "b", None, "공통", "비공개"),
                ("gap", "a", "foreign", "겨울", "도착"),
            ],
        )
        heads = ["one", "two", "base", "gap", "foreign", "missing"]
        for query in ("공통", "STRASSE", "봄 출발", "가을", "도착", "비공개", "누락"):
            needle = query.casefold()
            expected = {head for head in heads if any(
                needle in t["question"].casefold() or needle in t["answer"].casefold()
                for t in store.history(db, "a", head))}
            statements = []
            db.set_trace_callback(statements.append)
            got = store.matching_heads(db, "a", heads, needle)
            db.set_trace_callback(None)
            assert expected == set(heads) & got.keys()
            if query == "STRASSE":
                assert got["two"] == got["one"]
                assert got["two"]["turnId"] == "base" and got["two"]["hit"] == "Straße"
            assert len(statements) == 1


def test_scoped_file_index_with_short_and_long_terms(tmp_path, monkeypatch):
    store = Store(tmp_path)
    owner = shared.Member("account", "luna", {})
    monkeypatch.setenv("CHATNEXT_EMBEDDING", "e5")
    c = materials.contract()
    with store.db() as db:
        db.executescript(shared.SCHEMA)
        for name, user, version in (("old", owner, 1), ("new", owner, 2), ("external", "b", 3)):
            db.execute("INSERT INTO sources(id,owner,name,version) VALUES(?,?,?,?)",
                       (name, user, "서식.txt", version))
            db.execute("INSERT INTO galpi_editions VALUES(?, 'series', '')", (name,))
            db.executemany("INSERT INTO blocks(source,n,body,vec_contract,vec) VALUES(?,?,?,?,?)", [
                (name, 1, "도서관 안내", c.key, bytes(c.dim * 8)),
                (name, 2, "보강" if name == "new" else "복원", c.key, bytes(c.dim * 4)),
                (name, 3, "행사", "former", bytes(c.dim * 8)),
            ])
        for query in ("복원 도서관", "도서관 복원", "복원 복원 서식", "도서관 행사 복원"):
            result, = shared.catalog(db, owner, query)
            assert result == dict(id="old", editions=2, newest="new", total=3, ready=1, origin="", model=None)
        assert shared.catalog(db, owner, "복원 보강") == []
        assert len(shared.catalog(db, owner, "")) == 2


def test_ranked_query_count_does_not_scale_with_top_k(tmp_path, monkeypatch):
    store = Store(tmp_path)
    monkeypatch.setenv("CHATNEXT_EMBEDDING", "e5")
    c = materials.contract()
    q = np.zeros(c.dim, dtype=np.float32)
    q[0] = 1
    with store.db() as db:
        for source, user, granted in (("D", "a", 1), ("D2", "a", 0), ("D3", "b", 1)):
            db.execute("INSERT INTO sources(id,owner,name,approved) VALUES(?,?,?,?)",
                       (source, user, source+".txt", granted))
            for i in range(1,41):
                title, body = q * (1-i/100), q * (i/100)
                text = "자료 보강" if i % 4 == 0 else "자료를 함께 보강"
                db.execute("INSERT INTO blocks(source,n,body,vec_contract,vec,structure) VALUES(?,?,?,?,?,?)",
                           (source,i,text,c.key,np.concatenate([title, body]).tobytes(),json.dumps({"cell":i})))
        counts = {}
        for limit in (1, 8, 31):
            statements = []
            db.set_trace_callback(statements.append)
            similarities = {}
            hits = materials.ranked(db, "a", "자료 보강", limit, bounds=(3,36), query_vector=q,
                                    similarities=similarities, include_structure=True)
            db.set_trace_callback(None)
            # Only client queries. FTS5 can issue internal ("-- ...") schema probes on the first lookup.
            counts[limit] = sum(sql.lstrip().lower().startswith("select") for sql in statements)
            assert len(hits) == limit and hits[0]["n"] == 4
            assert all(h["source"] == "D" and 3 <= h["n"] <= 36 for h in hits)
            assert set(similarities) == {("D", h["n"]) for h in hits}
            for h in hits:
                assert abs(similarities["D", h["n"]] - (1-h["n"]/100)) < 1e-6
        assert 0 < counts[1] == counts[8] == counts[31]
