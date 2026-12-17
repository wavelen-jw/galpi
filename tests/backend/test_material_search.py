from galpi.backend.materials import attachment, encoder, ingest, ranked
from galpi.backend.store import Store


def test_large_attachment_ranges_and_table_coordinates(tmp_path, monkeypatch):
    monkeypatch.setenv("CHATNEXT_EMBEDDING", "e5")
    monkeypatch.setenv("CHATNEXT_E5_DIR", str(tmp_path / "missing"))
    encoder.cache_clear()
    store = Store(tmp_path)
    content = (
        "code,reading\n" + "\n".join(f"probe-{i},{i * 13}" for i in range(700))
    ).encode()
    sid = ingest(store, "owner", "measurements.csv", content)
    with store.db() as db:
        db.execute("update sources set approved=1 where id=?", (sid,))
        info, media = attachment(store, db, "owner", sid, 8000)
        assert not media and len(info["passages"]) < info["blocks"]
        assert info["ranges"][0]["start"] == 1
        assert info["ranges"][-1]["end"] == 701
        assert all(
            a["end"] + 1 == b["start"]
            for a, b in zip(info["ranges"], info["ranges"][1:])
        )
        assert all(b["loc"] and b["cells"] for b in info["passages"])
        assert (
            db.execute("select count(*) from blocks where source=?", (sid,)).fetchone()[
                0
            ]
            == 701
        )
    encoder.cache_clear()


def test_search_scope_legacy_vectors_and_visibility(tmp_path, monkeypatch):
    import numpy as np

    import galpi.backend.materials as m

    monkeypatch.setattr(m, "encoder", lambda: True)
    monkeypatch.setattr(
        m, "embed", lambda texts, role=None: [np.array([1, 0], dtype="float32") for _ in texts]
    )
    store = Store(tmp_path)
    ids = [
        ingest(store, owner, str(i) + ".txt", b"calibration evidence")
        for i, owner in enumerate(["a", "a", "a", "b"])
    ]
    with store.db() as db:
        db.execute("update sources set approved=1 where id!=?", (ids[2],))
        db.execute(
            "update blocks set vec=? where source=?",
            (np.array([1, 0], np.float32).tobytes(), ids[0]),
        )
        assert {h["source"] for h in ranked(db, "a", "calibration evidence")} == set(
            ids[:2]
        )
        for sid in ids:
            assert {
                h["source"] for h in ranked(db, "a", "calibration evidence", source=sid)
            } == ({sid} if sid in ids[:2] else set())
