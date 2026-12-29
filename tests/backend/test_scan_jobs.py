import io
from PIL import Image
import pytest
from fastapi import HTTPException
from reportlab.pdfgen.canvas import Canvas
from galpi.backend import scan_jobs as jobs
from galpi.backend.store import Store
from galpi.backend.materials import ingest


def mixed(count):
    out=io.BytesIO()
    page=Canvas(out)
    for n in range(count):
        page.drawString(30,780,"Heading "+str(n))
        page.drawInlineImage(Image.new("RGB",(100,100),"white"),30,120,width=400,height=400)
        page.showPage()
    page.save()
    return out.getvalue()


def test_pdf_helpers_only_receive_conversion_settings(monkeypatch):
    import os
    import subprocess
    from pathlib import Path
    from galpi.backend import extraction, ocr

    # Exercise all three utilities, including the raster used for OCR previews.
    data = mixed(1)
    monkeypatch.setenv("GALPI_TEST_PARENT_ONLY", "synthetic")
    run = subprocess.run
    observed = {}

    def record(argv, **options):
        tool = Path(argv[argv.index("--") + 1]).name
        env = options.get("env")
        observed[tool] = (
            env is not None and set(env) == {"PATH", "LANG", "HOME", "OMP_THREAD_LIMIT"},
            "--core=0" in argv,
        )
        return run(argv, **options)

    monkeypatch.setattr(subprocess, "run", record)
    monkeypatch.setattr(ocr, "_infer", lambda data, deadline: None)
    result = extraction.extract("example.pdf", data)
    assert any("Heading 0" in b["text"] for b in result["blocks"])
    assert set(observed) == {"pdftotext", "pdfimages", "pdftoppm"}
    assert all(isolated and no_core for isolated, no_core in observed.values())
    assert os.environ["GALPI_TEST_PARENT_ONLY"] == "synthetic"


def test_pdf_tool_failures_keep_their_public_warnings(monkeypatch):
    from galpi.backend import extraction, ocr

    assert "pdf_conversion_failed" in extraction.extract("empty.pdf", b"")["warnings"]
    monkeypatch.setattr(ocr.shutil, "which", lambda *args, **kwargs: None)
    assert "pdf_reader_unavailable" in extraction.extract("draft.pdf", mixed(1))["warnings"]


def test_queue_resume_retry_and_citations(tmp_path,monkeypatch):
    store=Store(tmp_path)
    calls=[]
    def read(self,data,warnings,page):
        calls.append(page)
        if page==2 and calls.count(2)==1:
            warnings.add("ocr_busy")
            return ""
        warnings.update(["ocr_korean_v5","ocr_text"])
        self.cells={2:[1,1,100,30]}
        return f"Heading {page-1}\nresult {page}"
    monkeypatch.setattr(jobs.ScanBudget,"read",read)
    sid=ingest(store,"u","test.pdf",mixed(22),initial_approval=1,defer_vectors=True,reuse_workspace="")
    assert calls==[1]
    with store.db() as db:
        assert jobs.info(db,sid)["remaining"]==21
        db.executemany("INSERT INTO galpi_skill_vectors(kind,item,fingerprint,contract) VALUES('source',?,?,'v1')",
                       [(sid,""),(sid,"previous")])
        old=list(map(tuple,db.execute("SELECT n,loc,body FROM blocks WHERE source=? ORDER BY n",(sid,))))
    assert jobs.step(store)
    store=Store(tmp_path)
    while jobs.step(store):
        pass
    with store.db() as db:
        assert jobs.info(db,sid)["pages"]==[2]
        assert [r[0] for r in db.execute("SELECT fingerprint FROM galpi_skill_vectors WHERE item=?", (sid,))]==["previous"]
        assert not jobs.retry(db,"other",sid)
        assert jobs.retry(db,"u",sid)
        assert not jobs.retry(db,"u",sid)
    assert jobs.step(store) and not jobs.step(store)
    assert calls==list(range(1,23))+[2]
    with store.db() as db:
        rows=list(map(tuple,db.execute("SELECT n,loc,body FROM blocks WHERE source=? ORDER BY n",(sid,))))
        assert len(rows)==44 and rows[:len(old)]==old
        assert db.execute("SELECT status FROM sources WHERE id=?",(sid,)).fetchone()[0]=="extracted"
    assert jobs.preview(store,"u",sid,"page 2/OCR 2")["cell"]
    with pytest.raises(HTTPException):
        jobs.preview(store,"v",sid,"page 2/OCR 2")


def test_revoke_during_scan(tmp_path,monkeypatch):
    store=Store(tmp_path)
    monkeypatch.setattr(jobs.ScanBudget,"read",lambda *args:"first")
    sid=ingest(store,"u","test.pdf",mixed(2),initial_approval=1,defer_vectors=True,reuse_workspace="")
    def revoked(*args):
        with store.db() as db:
            db.execute("UPDATE sources SET approved=0 WHERE id=?",(sid,))
        return "must not be published"
    monkeypatch.setattr(jobs.ScanBudget,"read",revoked)
    assert jobs.step(store)
    with store.db() as db:
        assert not db.execute("SELECT 1 FROM blocks WHERE body LIKE 'must%'").fetchone()
        assert not jobs.retry(db,"u",sid)


def test_postgres_worker_and_release_gate(tmp_path,monkeypatch):
    import os
    from uuid import uuid4
    from galpi import operations
    from galpi.pg_transfer import postgres, statement
    from galpi.pg_primary import initialize
    from tests.galpi.test_storage import populate
    if os.getenv("GALPI_TEST_PG")!="1":
        pytest.skip("disposable PostgreSQL only")
    root=tmp_path/"work"
    ns="galpi_scan"+uuid4().hex
    monkeypatch.setenv("GALPI_WORK_DATA",str(root))
    monkeypatch.delenv("GALPI_INKLING_ACCOUNTS",raising=False)
    original_read=jobs.ScanBudget.read
    monkeypatch.setattr(jobs.ScanBudget,"read",lambda self,data,warnings,page:f"인식 {page}")
    with postgres() as pg:
        initialize(root,pg,ns)
        populate(root)
        try:
            store=Store(root)
            sid=ingest(store,"user","mixed.pdf",mixed(2),initial_approval=1,defer_vectors=True,reuse_workspace="")
            assert jobs.step(store)
            with store.db() as db:
                assert db.execute("select count(*) from blocks where source=?",(sid,)).fetchone()[0]==4
            assert operations.check("idle")["idle"]
            monkeypatch.setattr(jobs.ScanBudget,"read",original_read)
            monkeypatch.setenv("GALPI_ONEDIT_HOST_ORIGIN","https://chat.example.org")
            monkeypatch.setenv("GALPI_ONEDIT_EDITOR_ORIGIN","https://editor.example.org")
            monkeypatch.setenv("OPENAI_API_KEY","fixture")
            monkeypatch.setenv("UPSTAGE_API_KEY","fixture")
            from pathlib import Path
            if not Path(".models/ocr/ko.onnx").is_file():
                monkeypatch.setattr(operations,"artifacts",lambda: {"ocr":"simulated"})
            assert operations.check("preflight")["idle"]
            assert "last_24h" in operations.check("report")
        finally:
            pg.execute(statement("DROP SCHEMA {} CASCADE", ns))
