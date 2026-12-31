"""Opt-in end-to-end volume check. Uses the local pinned editor and disposable PG."""

import os
import asyncio
import time
import json
import io
import hashlib
import re

import pytest
from pathlib import Path
from zipfile import ZipFile
from lxml import etree
from tests.galpi.test_form_intake import (
    manager,
    invitation,
    JOBS,
    guest,
    base,
    site,
    browsers,
    sample,
)
from galpi import (
    collection_report as report,
    collection_analysis as facts,
    collection_compile as comp,
)
from galpi.onedit.assets import Config
from scripts.form_lab.local_document import _practice_table
from concurrent.futures import ThreadPoolExecutor
from galpi.onedit.weekly import _content

root = Path(__file__).resolve().parents[2]
assets = Config.assets


def raw(n=None, seq=0):
    out = io.BytesIO()
    with ZipFile(io.BytesIO(sample)) as z, ZipFile(out, "w") as dest:
        for entry in z.infolist():
            data = z.read(entry)
            if entry.filename == "Contents/section0.xml":
                doc = etree.fromstring(data)
                _practice_table(
                    doc.find(".//{*}tbl"),
                    [
                        ("기관 코드", f"TEST{seq:04}" if n is not None else ""),
                        ("인원", f"{n}명" if n is not None else ""),
                        ("예산", f"{3 * n}만원" if n is not None else ""),
                    ],
                )
                data = etree.tostring(doc, encoding="UTF-8", xml_declaration=True)
            dest.writestr(entry, data)
    return out.getvalue()


@pytest.mark.skipif(
    not os.getenv("GALPI_FORM_VOLUME"), reason="explicit isolated volume run"
)
def test_scale(manager, browsers, monkeypatch, tmp_path):
    from scripts.galpi_eval_store import isolated_host

    isolated_host()
    here = tmp_path
    monkeypatch.chdir(root)
    bridge = manager.web.work.state.onedit
    bridge.release, bridge.assets = assets(bridge.config)

    def ok(r):
        assert r.is_success, r.status_code
        return r

    for count in map(int, os.environ["GALPI_FORM_VOLUME"].split(",")):
        assert count in {5, 100, 300, 500}
        mark = time.monotonic()
        row = {"count": count}

        def tick(k):
            nonlocal mark
            row[k] = round(time.monotonic() - mark, 3)
            mark = time.monotonic()

        names = ["가상%03d" % i for i in range(count)]
        b = ok(
            manager.post(
                JOBS,
                data=dict(
                    requestId="scale" + str(count),
                    title="가상 교육",
                    deadline="2031-01-02",
                    names=json.dumps(names),
                ),
                files={"file": ("교육.hwpx", raw())},
            )
        ).json()
        assert all(t["doc"] for t in b["targets"])
        jid = b["id"]
        status = JOBS + "/" + jid
        path = base + jid
        tick("start")
        clients = [browsers() for _ in range(4)]
        sums = {}

        def submit(i, correction=False):
            auth = invitation(b["targets"][i])
            c = clients[i % 4]
            version = ok(c.post(guest + "receive", json=auth)).json()["version"]
            n = 17 if correction else i % 10
            payload = raw(n, i)
            rec = ok(
                c.post(
                    guest + "submit",
                    data=dict(link=json.dumps(dict(auth, version=version))),
                    files={"file": ("조사.hwpx", payload)},
                )
            ).json()
            assert rec["number"] == 1 + int(correction) and not rec["review"], rec
            sums[i] = hashlib.sha256(payload).hexdigest()

        def serial(offset):
            for i in range(offset, count, 4):
                submit(i)

        with ThreadPoolExecutor(4) as pool:
            list(pool.map(serial, range(4)))
        tick("submit")
        initial = ok(manager.get(status)).json()
        assert initial["applied"] == count
        before = initial["targets"][0]["history"][0]["source"]
        submit(0, True)
        assert (
            manager.post(
                path + "/partition", json=dict(sources=[before], kind="zip")
            ).status_code
            == 409
        )
        check = ok(manager.get(status)).json()
        assert check["applied"] == count and len(check["targets"][0]["history"]) == 2
        tick("correction")
        with bridge.store.db() as db:
            items = comp.manifest(db, jid)
        assert [r["hash"] for r in items] == [sums[i] for i in range(count)]
        ids = [r["source"] for r in items]
        data = facts.collect(bridge.store, jid, items)
        totals = facts.aggregate(data, "")[0]
        print("totals", totals, flush=True)
        total = sum(i % 10 for i in range(count)) + 17
        assert str(total) + "명" in str(totals).replace(",", "") and str(
            3 * total
        ) + "만원" in str(totals).replace(",", "")
        row["totals"] = totals
        tick("analysis")
        asyncio.run(report.build(bridge, jid))
        st = ok(manager.get(status)).json()["report"]
        assert st["status"] == "ready"
        print("report", st["status"], str(st.get("error")), flush=True)
        row["report"] = st["status"]
        tick("reporttime")
        comp.build(bridge, jid)
        merged = ok(manager.get(status)).json()["compilation"]
        print("merged", merged["status"], merged["pages"], merged["error"], flush=True)
        row["merged"] = [merged["status"], merged["pages"], merged["error"]]
        tick("compile")
        assert (
            merged["status"] == "ready"
            and merged["pages"] == count
            and merged["names"] == names
        )

        def downloaded(sid):
            return ok(manager.get(status + "/files/" + sid + "/download")).content

        whole = downloaded(merged["source"])
        assert _content(whole)[1] == [
            token
            for item in items
            for token in _content((bridge.store.file_dir / item["hash"]).read_bytes())[
                1
            ]
        ]
        brief = downloaded(st["current"]["source"])
        with ZipFile(io.BytesIO(brief)) as z:
            assert "Contents/section0.xml" in z.namelist()
        row.update(
            mergedHash=hashlib.sha256(whole).hexdigest(),
            reportHash=hashlib.sha256(brief).hexdigest(),
        )
        (here / f"group{count}.hwpx").write_bytes(whole)
        (here / f"report{count}.hwpx").write_bytes(brief)
        tick("verified")
        for kind in ["zip", "hwpx"]:
            parts = ok(
                manager.post(path + "/partition", json=dict(sources=ids, kind=kind))
            ).json()
            assert sum(parts, []) == ids and all(
                0 < len(batch) <= 100 for batch in parts
            )
            row[kind + "parts"] = list(map(len, parts))
            seen = []
            for part in parts:
                payload = ok(
                    manager.post(path + "/download", json=dict(sources=part, kind=kind))
                ).content
                with ZipFile(io.BytesIO(payload)) as z:
                    if kind == "zip":
                        seen.extend(
                            hashlib.sha256(z.read(f)).hexdigest() for f in z.namelist()
                        )
                    else:
                        body = "".join(
                            "".join(etree.fromstring(z.read(k)).itertext())
                            for k in z.namelist()
                            if k.startswith("Contents/section")
                        )
                        seen.extend(int(v) for v in re.findall("TEST(\\d{4})", body))
            assert seen == (
                [sums[i] for i in range(count)] if kind == "zip" else list(range(count))
            ), seen[:4]
            tick(kind)
        print(json.dumps(row, ensure_ascii=False), flush=True)
