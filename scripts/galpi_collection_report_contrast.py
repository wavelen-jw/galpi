"""Paired live runs on synthetic HWPX. Run each topic in its own isolated PostgreSQL store.

    bash scripts/isolated_postgres.sh .venv/bin/python -m scripts.galpi_collection_report_contrast \
        --live-synthetic policy OUTPUT [--baseline PRIOR_OUTPUT]

Re-run parsing and Onedit layout after a fix without more provider requests:

    .venv/bin/python -m scripts.galpi_collection_report_contrast --replay-layout OUTPUT policy REPLAY

Inputs are always generated here. A prior directory is used for equality checks only.
Compare the original runs, readings, draft and reopened page separately. No reference
answer, test metadata, or baseline output is passed to the model.
"""

import argparse
import asyncio
from dataclasses import dataclass
from datetime import date
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Any
from uuid import uuid4
from zipfile import ZipFile

from defusedxml import ElementTree as ET
from fastapi import APIRouter, Depends, FastAPI
from fastapi.routing import APIRoute

from galpi import collection, collection_mail, collection_receipts, collection_report, shared
from galpi.backend.store import digest
from galpi.collection_insight import manuscript
from galpi.collection_reading import notes
from galpi.models import LUNA
from galpi.onedit import weekly
from galpi.onedit.assets import Config
from galpi.pg_primary import initialize, postgres
from galpi.website import private_models
from scripts.galpi_collection_report_live import Measured
from scripts.galpi_collection_report_samples import _GENERATE


@dataclass(frozen=True)
class Topic:
    title: str
    instruction: str
    fields: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    corrected: tuple[str, ...]


TOPICS = {
    "policy": Topic(
        "생활권 야간 돌봄 정책 추진현황",
        "추진 상황과 확대 여부를 판단할 근거를 보고해 줘.",
        ("기관명", "사업명", "운영 거점", "추진 단계", "확인 근거", "추가 운영 조건"),
        (
            ("봄여울시", "도서관 저녁 돌봄", "12곳", "정식 운영",
             "방과 후부터 귀가까지 인계 기록과 야간 근무표를 대조했다. 전담 인력 배치와 보호자 귀가 동의를 확인했다.",
             "인근 학교와 인계 명단을 공동 관리하는 거점에 한해 신규 신청을 받는다."),
            ("너른들군", "마을회관 밤마실교실", "9곳", "정식 운영",
             "마을별 인솔자와 귀가 차량을 함께 배정해 귀가 대장을 매일 작성한다. 차량 동승 인력도 배치했다.",
             "귀가 차량의 좌석과 동승 인력을 함께 확보한 마을부터 신규 신청을 받는다."),
            ("반달빛구", "아파트 공동돌봄방", "4곳", "시범 운영",
             "공동 공간은 확보했지만 인솔자가 귀가 차량에 동승하면 현장에 남을 대체 인력이 없다.",
             "교대 인력을 확보할 때까지 신규 모집을 보류한다."),
        ),
        ("봄여울시", "도서관 저녁 돌봄", "2곳", "시범 운영",
         "개소 예정지를 제외하고 실제 운영 중인 거점만 집계했다. 해당 거점은 야간 교대 인력이 부족해 단축 운영 중이다.",
         "교대 인력과 귀가 동의를 확인하기 전에는 신규 모집을 보류한다."),
    ),
    "budget": Topic(
        "생활 인프라 정비 예산 집행실적",
        "집행 실적과 부진 원인, 필요한 조치를 보고해 줘.",
        ("기관명", "사업명", "예산액", "집행액", "지급 기준", "잔여 공정"),
        (
            ("물안개시", "시장 보행로 포장", "100억원", "80억원",
             "기성 검사에 합격한 구간의 지급액만 포함했다. 계약액과 지급액은 구분했다.",
             "남은 구간은 영업시간과 겹쳐 상인회와 야간 작업 시간을 협의하고 있다."),
            ("바람결군", "통학로 조명 교체", "100억원", "30억원",
             "등기구 납품이 늦어져 검사가 끝난 구간에만 대금을 지급했다.",
             "공급처의 납품 가능 물량을 확인한 뒤 구간별 분할 검사를 검토한다."),
            ("산호빛구", "하천 산책로 난간 보수", "100억원", "70억원",
             "준공 구간 중 하중 시험을 통과한 구간의 대금만 지급했다.",
             "접합부 재시공 구간은 추가 하중 시험 전까지 지급을 유보한다."),
        ),
        ("물안개시", "시장 보행로 포장", "100억원", "95억원",
         "기성 검사에 합격한 구간의 지급액만 포함했다. 계약액과 지급액은 구분했다.",
         "남은 구간은 영업시간과 겹쳐 상인회와 야간 작업 시간을 협의하고 있다."),
    ),
    "issues": Topic(
        "재난 안내 현안 및 애로사항",
        "주요 애로사항과 대응 방향을 보고해 줘.",
        ("기관명", "사업명", "미수신 가구", "확인된 문제", "현장 조치", "남은 제약"),
        (
            ("노을섬군", "섬마을 대피 안내", "36가구", "항구 인근 음영 구간에서 문자를 받지 못했다.",
             "선착장 방송으로 대피 장소를 추가 안내했다. 낮 시간에 실시한 청취 시험은 통과했다.",
             "방송 장비 작동 여부를 출항 전에 점검한다."),
            ("새벽숲시", "산촌 산불 안내", "18가구", "능선 뒤편 주택에서 문자 수신이 불규칙했다.",
             "마을 방송으로 대피로를 함께 안내하자 현장 인원이 청취를 확인했다.",
             "정전 시에도 방송할 수 있게 예비 전원을 점검한다."),
            ("맑은샘구", "지하상가 침수 안내", "7가구", "전입 가구의 등록 정보가 갱신되지 않아 안내 대상에서 빠졌다.",
             "관리사무소와 입주 명부를 대조해 누락 가구에 직접 안내했다.",
             "방송 보강과 별도로 입주 변동 시 등록 절차를 확인한다."),
        ),
        ("노을섬군", "섬마을 대피 안내", "36가구", "항구 인근 음영 구간에서 문자를 받지 못했다.",
         "선착장 방송으로 대피 장소를 추가 안내했다. 낮 시간에 실시한 청취 시험은 통과했다.",
         "야간에는 방음문을 닫아 실내에서 방송이 들리지 않았다. 야간에는 방송에만 의존하지 않고 가구별 진동 수신기를 먼저 시험한다."),
    ),
}


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2))


def native(root, script, payload):
    return subprocess.run(
        ["node", "--input-type=module", "-e", script], cwd=root, input=payload,
        env={"LANG": "C.UTF-8"}, check=True, capture_output=True, timeout=60,
    ).stdout


def fixtures(root, topic):
    def form(values):
        fields = list(zip(topic.fields, values, strict=True))
        return [fields[:3], *(f"{k}: {v}" for k, v in fields[3:])]

    records = {str(i): form(row) for i, row in enumerate(topic.rows)}
    records.update(request=form(("",) * len(topic.fields)), corrected=form(topic.corrected))
    native(root, _GENERATE, json.dumps(dict(title=topic.title, records=records, checks={})).encode())
    return {name: (root / f"{name}.hwpx").read_bytes() for name in records}


def runs(raw):
    with ZipFile(BytesIO(raw)) as archive:
        assert archive.testzip() is None
        for filename in archive.namelist():
            if filename.startswith("Contents/section") and filename.endswith(".xml"):
                root = ET.fromstring(archive.read(filename))
                yield from (t.text.strip() for t in root.iterfind(".//{*}t") if t.text and t.text.strip())


_REOPEN = """
import {readFileSync} from "node:fs";
import {initSync,HwpDocument} from "./engine.mjs";
initSync({module: readFileSync("engine.wasm")});
const doc=HwpDocument.openExternalDocument(readFileSync(0),"hwpx");
console.log(JSON.stringify({pages:doc.pageCount(),svg:doc.renderPageSvg(0)}));
doc.free();
"""


def reopen(temp, path):
    out, name = path.parent, path.stem
    reopened = json.loads(native(temp, _REOPEN, path.read_bytes()))
    assert reopened["pages"] == 1
    (out / f"{name}.svg").write_text(reopened["svg"])
    body = "\n".join(runs(path.read_bytes()))
    (out / f"{name}.txt").write_text(body)
    page = "".join(n.text or "" for n in ET.fromstring(reopened["svg"]).findall(".//{*}text"))
    assert "".join(body.split()) == "".join(page.split())


def replay_layout(temp, out, topic, prior):
    """Regenerate only from unedited model outputs. No model, account, store or mail access."""
    from galpi.collection_reading import anchors

    config = Config("https://galpi.test", "https://editor.galpi.test")
    release, assets = config.assets()
    bridge = SimpleNamespace(config=config, release=release, assets=assets)
    weekly._engine(assets, temp)
    docs = fixtures(temp, topic)
    previous = json.loads((prior / "inputs.json").read_text())
    assert previous["instruction"] == topic.instruction
    assert previous["sha256"] == {k: digest(v) for k, v in docs.items()}
    agencies = {f"A{i+1}": row[0] for i, row in enumerate(topic.rows)}
    calls = json.loads((prior / "requests.json").read_text())
    outputs = {}
    evidence = None
    for i, call in enumerate(calls, 1):
        if call["stage"] == "draft":
            evidence = json.loads((prior / f"{i:02d}-evidence.json").read_text())

        if call["stage"] != "format" or call["status"] != "completed":
            continue
        result = (prior / f"{i:02d}-format.txt").read_bytes()
        assert digest(result) == call["output_sha256"]
        # A measured page overflow may have triggered a second format call.
        assert evidence is not None
        assert evidence["instruction"] == topic.instruction and evidence["title"] == topic.title
        assert evidence["agencies"].keys() == agencies.keys()
        name = "before" if len(evidence["changed"]) == len(agencies) else "after"
        outputs[name] = (result, evidence)

    checks = []
    for name, (result, evidence) in outputs.items():
        original = {}
        for i, key in enumerate(agencies):
            fixture = "corrected" if name == "after" and i == 0 else str(i)
            original[key] = dict(text="\n".join(runs(docs[fixture])))
        _, quotes = anchors(dict(agencies=original), evidence)
        slots = {**evidence["slots"], **agencies, **quotes}
        title, entries = manuscript(result.decode(), slots, evidence.get("previous"))
        rows = collection_report.overlay(entries, {})
        for markdown, _ in collection_report.manuscripts(title, rows):
            rendered = collection_report.render(bridge, markdown)
            if rendered.get("error") != "overflow":
                break
        assert not rendered.get("error") and rendered["pages"] == 1 and not rendered["overflow"]
        path = out / f"{name}.hwpx"
        path.write_bytes(rendered["hwpx"])
        assert digest(path.read_bytes()) == digest(rendered["hwpx"])
        reopen(temp, path)
        checks.append(dict(name=name, replay=True, new_calls=0, format_sha256=digest(result),
                           sha256=digest(rendered["hwpx"]), pages=1, xml_svg_equal=True))
        save(out / "checks.json", checks)
    assert checks
    print("REPLAY", topic.title, list(outputs), flush=True)


class Comparison(Measured):
    def __init__(self, out, topic):
        super().__init__(out, False)
        self.topic = topic

    def check(self, group, response):
        summaries = notes(response, group)
        for key, body in group.items():
            i = int(key[1:]) - 1
            corrected = self.correction and i == 0
            raw = self.expected["corrected" if corrected else str(i)]
            name = self.topic.rows[i][0]
            source = [run for run in runs(raw) if run != name]
            pos = 0
            for run in source:
                pos = body.index(run, pos) + len(run)
            assert name not in body
            self.coverage.append(dict(agency=key, corrected=corrected, sha256=digest(raw),
                                      runs=len(source), source=source, input=body, summary=summaries[key]))
            self.latest[key] = summaries[key]
        save(self.out / "coverage.json", self.coverage)


async def run(temp, out, topic, baseline):
    root = temp / "store"
    with postgres() as pg:
        initialize(root, pg, "galpi_contrast_" + uuid4().hex)
    provider = Comparison(out, topic)
    bridge = private_models(root, [(LUNA, provider)]).state.onedit
    store = bridge.store
    user = "synthetic"
    with store.db() as db:
        db.executescript(shared.SCHEMA)
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            """INSERT INTO galpi_accounts(email,workspace,verifier,created,signup_browser,first_login)
                   VALUES('test@example.org',?,'disabled',1,'synthetic',1)""", (user,),
        )
        shared.ensure(db, user, ["luna"])

    weekly._engine(bridge.assets, temp)
    docs = provider.expected = fixtures(temp, topic)
    originals = out / "originals"
    originals.mkdir()
    for name, raw in docs.items():
        (originals / f"{name}.hwpx").write_bytes(raw)
    manifest = dict(instruction=topic.instruction, title=topic.title,
                    sha256={k: digest(v) for k, v in docs.items()})
    save(out / "inputs.json", manifest)
    if baseline:
        assert json.loads((baseline / "inputs.json").read_text()) == manifest
        assert all((baseline / "originals" / f"{k}.hwpx").read_bytes() == v for k, v in docs.items())

    fields = collection.Start(requestId="contrast", title=topic.title, deadline=date(2026, 12, 31),
                              names=[r[0] for r in topic.rows])
    job = collection.create(store, user, fields, "서식.hwpx", docs["request"])
    router = APIRouter()
    app = FastAPI()
    app.state.store = store
    collection_mail.install(app, router, Depends(lambda: None))
    download = next(r.endpoint for r in router.routes
                    if isinstance(r, APIRoute) and r.path.endswith("/files/{source}/download"))

    async def board() -> dict[str, Any]:
        return await collection.dashboard(store, None, user, job)

    targets = (await board())["targets"]
    assert len(targets) == len(topic.rows) and all(t["doc"] for t in targets)

    async def change(action, **kwargs):
        report = (await board())["report"]
        if kwargs.get("ai"):
            kwargs.update(aiFullText=True, aiModel=report["aiModel"], aiBinding=report["aiBinding"])
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            collection_report.change(store, db, job, user, collection_report.Change(
                action=action, version=report["version"], **kwargs))

    def deliver(i, correction=False):
        key = "corrected" if correction else str(i)
        item = dict(sender=f"office{i}@example.org", stamp=1000 + i + 100 * correction,
                    target=targets[i]["id"], subject=topic.title, threaded=True, reason="", correction=correction)
        collection_receipts.receive(store, user, job, item, "회신.hwpx", docs[key], key)

    checks = []

    async def wait_for_report():
        async with asyncio.timeout(1200):
            while True:
                await asyncio.sleep(1)
                status = await board()
                report = status["report"]
                if report["status"] not in ("waiting", "pending"):
                    return status, report

    async def verify(name):
        status, report = await wait_for_report()
        if report["status"] == "failed":
            # Measure the service's own recovery. A manual retry here could
            # conceal a broken automatic publication or a stopped generation.
            save(out / f"{name}-failure.json", dict(error=report["error"], recovery=report["recovery"],
                                                    calls=len(provider.calls)))
        print(name, status["applied"], report["status"], report["error"], flush=True)
        save(out / f"{name}-lines.json", report["lines"])
        n = len(topic.rows)
        assert status["applied"] == report["aiSources"] == n and report["aiUsed"]
        assert report["status"] == "ready"
        current = report["current"]
        assert current["pages"] == 1
        assert all(i["applied"] == t["applied"] for i, t in zip(current["inputs"], status["targets"], strict=True))
        resp = download(user, job, current["source"])
        assert resp.status_code == 200
        path = out / f"{name}.hwpx"
        path.write_bytes(resp.body)
        with store.db() as db:
            record = db.execute(
                """SELECT s.hash, r.ai_used, r.version FROM collection_reports r
                   JOIN sources s ON s.id=r.source WHERE r.job=? AND r.source=?""",
                (job, current["source"]),
            ).fetchone()
        assert record["hash"] == digest(resp.body) == digest(path.read_bytes()) and record["ai_used"]
        reopen(temp, path)
        checks.append(dict(name=name, pages=1, sha256=record["hash"], version=record["version"],
                           applied=n, xml_svg_equal=True, recovery=report["recovery"]))
        save(out / "checks.json", checks)
        return current

    await change("save", ai=True, instruction=topic.instruction)
    for i in range(len(topic.rows)):
        deliver(i)
    async with collection_report.attached(bridge):
        prior = await verify("before")
        await change("confirm")
        provider.correction = True
        deliver(0, True)
        await verify("after")
        status = await board()
        assert len(status["targets"][0]["history"]) == 2
        assert status["report"]["confirmed"][0]["source"] == prior["source"]
        assert download(user, job, prior["source"]).body == (out / "before.hwpx").read_bytes()
        assert len(provider.coverage) == len(topic.rows) + 1 and provider.coverage[-1]["corrected"]
        assert {r["changed"] for r in provider.calls if r["stage"] == "draft"} == {len(topic.rows), 1}
        checks[-1].update(confirmed_unchanged=True, history=2, same_baseline_inputs=bool(baseline))
        save(out / "checks.json", checks)
        print("PASS", topic.title, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--live-synthetic", action="store_true")
    mode.add_argument("--replay-layout", type=Path)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("topic", choices=TOPICS)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    if args.live_synthetic and (
        os.getenv("GALPI_TEST_PG") != "1" or not os.getenv("PGHOST", "").startswith("/tmp/galpi-check.")
    ):
        parser.error("Use scripts/isolated_postgres.sh")
    os.environ.update(GALPI_ONEDIT_HOST_ORIGIN="https://galpi.test",
                      GALPI_ONEDIT_EDITOR_ORIGIN="https://editor.galpi.test", CHATNEXT_EMBEDDING="lexical")
    args.out.mkdir(parents=True, exist_ok=False)
    with TemporaryDirectory() as tmp:
        if args.replay_layout:
            replay_layout(Path(tmp), args.out, TOPICS[args.topic], args.replay_layout)
        else:
            asyncio.run(run(Path(tmp), args.out, TOPICS[args.topic], args.baseline))
