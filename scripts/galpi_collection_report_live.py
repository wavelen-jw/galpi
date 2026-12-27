"""Opt-in live model check. Only generated fixtures enter an isolated PostgreSQL store."""

import argparse
import asyncio
from datetime import date
import json
import os
from pathlib import Path
from io import BytesIO
from zipfile import ZipFile
from defusedxml import ElementTree as ET
from tempfile import TemporaryDirectory
from uuid import uuid4
from typing import Any
from fastapi.routing import APIRoute

from fastapi import APIRouter, Depends, FastAPI
from galpi import collection, collection_mail, collection_receipts, collection_report, shared
from galpi.backend.store import digest, dump
from galpi.backend.runtime import Luna, visible_answer_text
from galpi.collection_reading import MARKER, notes
from galpi.models import LUNA
from galpi.pg_primary import initialize, postgres
from galpi.website import private_models
from scripts.galpi_collection_report_samples import AGENCIES, TITLE, cases, samples


class Measured(Luna):
    def __init__(self, out, long):
        super().__init__()
        self.calls = []
        self.out = out
        self.long = long
        self.coverage = []
        self.expected = {}
        self.latest = {}
        self.correction = False

    def check(self, group, response):
        from scripts.galpi_collection_report_samples import long_evidence

        summaries = notes(response, group)
        for key, body in group.items():
            i = int(key[1:]) - 1
            corrected = self.correction and i == 0
            raw = self.expected["corrected" if corrected else str(i)]
            # Independently enumerate text in the unmodified HWPX, not the
            # application's extraction cache. Only the agency field is masked.
            with ZipFile(BytesIO(raw)) as z:
                runs = [
                    t.text.strip() for f in z.namelist()
                    if f.startswith("Contents/section") and f.endswith(".xml")
                    for t in ET.fromstring(z.read(f)).iterfind(".//{*}t")
                    if t.text and t.text.strip() and t.text.strip() != AGENCIES[i][0]
                ]
            found = 0
            pos = 0
            for run in runs:
                at = body.find(run, pos)
                if at >= 0:
                    found += 1
                    pos = at + len(run)
            expected = long_evidence(i, corrected) if self.long else ()
            compact = "".join(summaries[key].split())
            record = dict(agency=key, corrected=corrected, chars=len(body), runs=len(runs),
                          matched=found, sha256=digest(raw), input_sha256=digest(body.encode()),
                          evidence=expected, in_input=[w in body for w in expected],
                          in_analysis=["".join(w.split()) in compact for w in expected],
                          summary=summaries[key])
            self.coverage.append(record)
            self.latest[key] = summaries[key]
        (self.out / "coverage.json").write_text(json.dumps(self.coverage, ensure_ascii=False, indent=2))
        print("read", len(self.coverage), "input mismatches",
              [r["agency"] for r in self.coverage if r["matched"] != r["runs"]],
              "quote mismatches", [r["agency"] for r in self.coverage if not all(r["in_analysis"])], flush=True)

    async def stream(self, inputs, tools, final, cap):
        assert not tools and final
        stage = "format"
        group = {}
        data = {}
        if len(inputs) == 1 and MARKER in inputs[0]["content"]:
            stage = "read"
            group = json.loads(inputs[0]["content"].split(MARKER, 1)[1])
            print("reading", list(group), sum(map(len, group.values())), flush=True)
        elif len(inputs) == 1:
            stage = "draft"
            data = json.loads(inputs[0]["content"].split("제출 자료(JSON)\n")[-1])
            assert len(data["agencies"]) == data["applied"]
            assert all(self.latest[k] == v["text"] for k, v in data["agencies"].items())
            print("draft", data["applied"], data["metrics"], len(data["changed"]), flush=True)
        async for event, result in super().stream(inputs, tools, final, cap):
            if event == "response":
                assert isinstance(result, dict)
                response: dict[str, Any] = result
                text = "".join(visible_answer_text(i) for i in response["output"] if i["type"] == "message")
                info: dict[str, Any] = dict(
                    stage=stage,
                    model=response["model"],
                    status=response["status"],
                    output_cap=cap,
                    reason=(response.get("incomplete_details") or {}).get("reason"),
                    usage=response["usage"]["total_tokens"],
                    input_sha256=digest(dump(inputs).encode()),
                    output_sha256=digest(text.encode()),
                    request_sha256=digest(response["request_id"].encode()),
                )
                if stage == "read":
                    info["documents"] = list(group)
                    if info["status"] == "completed":
                        self.check(group, text)
                if stage == "draft":
                    info.update(agencies=data["applied"], changed=len(data["changed"]))
                    (self.out / f"{len(self.calls)+1:02d}-evidence.json").write_text(
                        json.dumps(data, indent=2, ensure_ascii=False)
                    )
                self.calls.append(info)
                (self.out / "requests.json").write_text(json.dumps(self.calls, indent=2))
                if stage != "read" and info["status"] == "completed":
                    (self.out / f"{len(self.calls):02d}-{stage}.txt").write_text(text)
                if stage == "draft":
                    assert all(v["cases"] for v in data["agencies"].values())
                print(info["stage"], info["model"], info["status"], info["usage"], flush=True)
            yield event, result


async def run(root, out, long):
    with postgres() as pg:
        initialize(root, pg, "galpi_synthetic_" + uuid4().hex)
    provider = Measured(out, long)
    work = private_models(root, [(LUNA, provider)])
    bridge = work.state.onedit
    store = bridge.store
    user = "synthetic"
    with store.db() as db:
        db.executescript(shared.SCHEMA)
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            """INSERT INTO galpi_accounts(email,workspace,verifier,created,signup_browser,first_login)
                   VALUES('test@example.org',?,'disabled',1,'synthetic',1)""",
            (user,),
        )
        shared.ensure(db, user, ["luna"])
    if long:
        from scripts.galpi_collection_report_samples import long_samples
        docs = long_samples(bridge.assets)
    else:
        docs = samples(bridge.assets)
    provider.expected = docs
    originals = out / "originals"
    originals.mkdir()
    for key, raw in docs.items():
        (originals / (key + ".hwpx")).write_bytes(raw)
    fields = collection.Start(
        requestId="sample47", title=TITLE, deadline=date(2026, 12, 31), names=[n for n, _ in AGENCIES]
    )
    job = collection.create(store, user, fields, "template.hwpx", docs["request"])
    router = APIRouter()
    app = FastAPI()
    app.state.store = store
    collection_mail.install(app, router, Depends(lambda: None))
    download = next(
        r.endpoint
        for r in router.routes
        if isinstance(r, APIRoute) and r.path.endswith("/files/{source}/download")
    )

    async def board() -> dict[str, Any]:
        return await collection.dashboard(store, None, user, job)

    targets = (await board())["targets"]
    assert len(targets) == 47 and all(t["doc"] for t in targets)

    async def change(action, **fields):
        state = (await board())["report"]
        if fields.get("ai"):
            fields.update(aiFullText=True, aiModel=state["aiModel"], aiBinding=state["aiBinding"])
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            collection_report.change(
                store,
                db,
                job,
                user,
                collection_report.Change(action=action, version=state["version"], **fields),
            )

    instruction = "서류 재제출과 재문의가 줄어든 이유를 비교하고, 처리 건수와 절감 시간, 최대 절감 사례와 확대 조건을 보고해 줘."
    (out / "instruction.txt").write_text(instruction)
    await change("save", ai=True, instruction=instruction)

    def deliver(i, correction=False):
        item = dict(
            sender=AGENCIES[i][1],
            stamp=1000 + i + 100 * correction,
            target=targets[i]["id"],
            subject=TITLE,
            threaded=True,
            reason="",
            correction=correction,
        )
        key = "corrected" if correction else str(i)
        collection_receipts.receive(store, user, job, item, "실적.hwpx", docs[key], key)

    checks = []

    async def verify(name, n, corrected=False):
        # The normal worker coalesces uploads and picks up the durable generation.
        async with asyncio.timeout(1200):
            while True:
                await asyncio.sleep(1)
                with store.db() as db:
                    state = db.execute(
                        "SELECT state FROM collection_report_runs WHERE job=?", (job,)
                    ).fetchone()[0]
                if state not in ("waiting", "pending"):
                    break
        status = await board()
        report = status["report"]
        if report["status"] == "failed":
            print("Retrying failed report once using the normal action", name, report["error"], flush=True)
            await change("retry")
            async with asyncio.timeout(1200):
                while True:
                    await asyncio.sleep(1)
                    status = await board()
                    report = status["report"]
                    if report["status"] != "pending":
                        break
        print(name, status["applied"], report["status"], report["error"], flush=True)
        if report["status"] == "failed":
            (out / "failure.json").write_text(
                json.dumps(dict(calls=provider.calls, error=report["error"]), ensure_ascii=False)
            )
        assert (
            report["aiSources"] == n
            and report["aiUsed"]
            and report["status"] in ("review", "ready")
            and status["applied"] == n
        )
        current = report["current"]
        assert current["pages"] == 1 and all(
            i["applied"] == t["applied"]
            for i, t in zip(current["inputs"], status["targets"][:n], strict=True)
        )
        (out / (name + "-lines.json")).write_text(json.dumps(report["lines"], ensure_ascii=False, indent=2))
        assert report["status"] == "ready", [line["id"] for line in report["lines"] if line["proposal"]]
        expected = cases(corrected)[:n]
        hours = sum(c.hours for c in expected)
        count = sum(c.count for c in expected)
        joined = " ".join(line["text"] for line in report["lines"]).replace(",", "")
        totals_visible = f"{hours}시간" in joined and f"{count}건" in joined
        resp = download(user, job, current["source"])
        assert resp.status_code == 200
        path = out / (name + ".hwpx")
        path.write_bytes(resp.body)
        with store.db() as db:
            record = db.execute(
                """SELECT s.hash, r.ai_used, r.lines, r.version FROM collection_reports r
                        JOIN sources s ON s.id=r.source WHERE r.job=? AND r.source=?""",
                (job, current["source"]),
            ).fetchone()
            assert record["hash"] == digest(resp.body) == digest(path.read_bytes()) and record["ai_used"]
        method = json.loads(record["lines"])[0]["method"]
        checks.append(
            dict(
                name=name,
                totals_visible=totals_visible,
                ai_sources=report["aiSources"],
                method="policy-report",
                method_sha256=method,
                version=record["version"],
                applied=n,
                hours=hours,
                count=count,
                sha256=digest(resp.body),
                pages=1,
            )
        )
        (out / "checks.json").write_text(json.dumps(dict(calls=provider.calls, reports=checks), indent=2))
        assert totals_visible
        return current

    async with collection_report.attached(bridge):
        for i in range(30):
            deliver(i)
        await verify("01-interim", 30)
        for i in range(30, 47):
            deliver(i)
        await verify("02-full", 47)
        note = "민원인의 재방문과 담당자의 반복 확인을 줄인 사례를 중심으로 확대 조건 검토"
        before_edit = len(provider.calls)
        await change("save", edits={"overview": note})
        prior = await verify("03-edited", 47)
        assert len(provider.calls) == before_edit
        await change("confirm")
        provider.correction = True
        deliver(0, True)
        await verify("04-corrected", 47, True)
        final = await board()
        assert len(final["targets"][0]["history"]) == 2
        assert any(r["text"] == note and r["edited"] for r in final["report"]["lines"])
        assert download(user, job, prior["source"]).body == (out / "03-edited.hwpx").read_bytes()
        assert final["report"]["confirmed"][0]["source"] == prior["source"]
        completed = [x for x in provider.calls if x["status"] == "completed"]
        assert sum(x["stage"] == "format" for x in completed) >= 3
        assert {x["changed"] for x in completed if x["stage"] == "draft"} == {30, 17, 1}
        checks[-1].update(edited_text_preserved=True, confirmed_unchanged=True, history=2)
        (out / "checks.json").write_text(json.dumps(dict(calls=provider.calls, reports=checks), indent=2))
        assert len(provider.coverage) == 48 and len(provider.latest) == 47
        assert sum(r["corrected"] for r in provider.coverage) == 1
        assert all(r["matched"] == r["runs"] and all(r["in_input"]) for r in provider.coverage)
        assert all(all(r["in_analysis"]) for r in provider.coverage)
        print("PASS 47", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live-synthetic", action="store_true", required=True)
    parser.add_argument("--long", action="store_true")
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    if os.getenv("GALPI_TEST_PG") != "1" or not os.getenv("PGHOST", "").startswith("/tmp/galpi-check."):
        parser.error("Use scripts/isolated_postgres.sh")
    os.environ.update(
        GALPI_ONEDIT_HOST_ORIGIN="https://galpi.test",
        GALPI_ONEDIT_EDITOR_ORIGIN="https://editor.galpi.test",
        CHATNEXT_EMBEDDING="lexical",
    )
    args.out.mkdir(parents=True, exist_ok=False)
    with TemporaryDirectory() as tmp:
        asyncio.run(run(Path(tmp) / "work", args.out, args.long))
