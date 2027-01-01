"""Read-only release and model checks. Never persist or print prompts or keys."""
import argparse
import asyncio
import hashlib
import io
import json
import os
import time
from pathlib import Path

from .backend.postgres import select_schema
from .backend.store import digest
from .core.inkling import configured
from .models import DEFAULTS
from .onedit.assets import Config
from .pg_primary import MARKER
from .pg_transfer import postgres


def metrics(rows):
    totals = {}
    for key, status, receipts in rows:
        key = (key or "").partition("/history=")[0]
        name = next((m.id for m in DEFAULTS if m.matches(key)), "other")
        if key.startswith("comparison/thinkingmachines%2Finkling-2-small/"):
            name = "inkling"
        group = totals.setdefault(name, dict(turns=0, completed=0, failed=0, errors=0,
            tokens=0, reported_usd=0.0, unpriced_calls=0))
        group["turns"] += 1
        group["completed"] += status == "completed"
        group["failed"] += status in ("failed","incomplete","interrupted")
        for entry in json.loads(receipts or "[]"):
            group["errors"] += entry.get("operation") in ("provider_paused","provider_error","provider_rate_limit")
            usage = entry.get("usage")
            if not usage:
                continue
            group["tokens"] += usage.get("total_tokens") or ((usage.get("input_tokens") or 0)+(usage.get("output_tokens") or 0))
            if isinstance(usage.get("cost_usd"), (float,int)):
                group["reported_usd"] += usage["cost_usd"]
            else:
                group["unpriced_calls"] += 1
    return totals


async def probe(adapter):
    await adapter.verify_public_route()
    answer = ""
    verified = False
    async for kind, data in adapter.stream([{"role":"user","content":"Reply only with GALPI_OK"}], [], True, 1024):
        if kind == "delta":
            answer += data
        elif kind == "response":
            verified = (data.get("provider")==adapter.profile.provider and
                        data.get("route")==adapter.profile.route and data.get("status")=="completed")
    if not verified or "GALPI_OK" not in answer:
        raise RuntimeError("route_probe_failed")


def idle(db):
    for query, code in [
        ("SELECT 1 FROM turns WHERE status='running' LIMIT 1", "active_turns"),
        ("SELECT 1 FROM team_rooms LIMIT 1", "active_rooms"),
    ]:
        if db.execute(query).fetchone():
            raise RuntimeError(code)


def artifacts():
    manifest = json.loads(Path("dist/onedit.json").read_bytes())
    if not manifest.get("runtime") or manifest != json.loads(Path(".onedit/current/release.json").read_bytes()):
        raise RuntimeError("onedit_mismatch")
    config = Config.configured() or Config("https://chat.example.org","https://editor.example.org")
    config.assets()
    check_ocr()
    return dict(onedit=manifest["version"],ocr="korean_v5")


def check_ocr():
    from PIL import Image, ImageDraw, ImageFont
    from .backend.materials import structured
    from .backend.ocr import resources
    _, model = resources()
    for line in Path("docs/ocr-models.sha256").read_text().splitlines():
        expected, path = line.split()
        file = model if path.endswith("ko.onnx") else model.with_name(Path(path).name)
        with file.open("rb") as stream:
            if hashlib.file_digest(stream,"sha256").hexdigest()!=expected:
                raise RuntimeError("ocr_checksum")
    image = Image.new("RGB",(1300,280),"white")
    font = ImageFont.truetype("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",66,index=1)
    ImageDraw.Draw(image).text((55,80),"서울시 접수번호 20271234",font=font,fill="black")
    for ext in ("PNG","PDF"):
        buf = io.BytesIO()
        image.save(buf,format=ext)
        data = structured("sample."+ext.lower(),buf.getvalue())
        text = "".join(b["text"] for b in data["blocks"]).replace(" ","")
        if "서울시접수번호20271234" not in text or "ocr_korean_v5" not in data["warnings"]:
            raise RuntimeError("ocr_probe_failed_"+ext)


def check(mode):
    if mode=="artifacts":
        return artifacts()
    from .closed_env import enabled
    if mode=="probe" and enabled():
        raise RuntimeError("use_closed_admin_probe")
    if mode=="probe":
        models = configured()
        if not models:
            raise RuntimeError("inkling_unconfigured")
        adapter = models[0][1]
        asyncio.run(probe(adapter))
        return dict(verified=adapter.profile.route)
    root = Path(os.environ["GALPI_WORK_DATA"]) if os.getenv("GALPI_WORK_DATA") else Path(os.environ["GALPI_HOME"])/"work"
    marker = json.loads((root/MARKER).read_bytes())
    result = {}
    if mode=="preflight":
        if not Config.configured():
            raise RuntimeError("onedit_origins_unset")
        if enabled():
            from .closed_models import bindings
            closed_profiles = bindings()
            result["closed_candidates"] = len(closed_profiles)-1
        elif not all(os.getenv(k) for k in ("OPENAI_API_KEY","UPSTAGE_API_KEY")):
            raise RuntimeError("model_configuration_missing")
        result.update(artifacts())
    with postgres() as pg:
        pg.execute("SET TRANSACTION READ ONLY")
        select_schema(pg,marker)
        if mode=="report":
            with pg.cursor(name="activity") as cur:
                cur.execute("SELECT provider,status,receipts FROM turns WHERE created >= %s",(int(time.time())-86400,))
                return dict(last_24h=metrics(cur))
        if mode=="preflight":
            for table in ("galpi_connectors", "galpi_connector_results", "galpi_connector_citations"):
                if not pg.execute("SELECT to_regclass(%s)", (table,)).fetchone()[0]:
                    raise RuntimeError("upgrade_connectors_required")
            if os.getenv("GALPI_OPS", "1") != "0":
                if not pg.execute("SELECT to_regclass('galpi_model_usage')").fetchone()[0]:
                    raise RuntimeError("upgrade_model_usage_required")
                from .model_usage import Settings
                Settings()
            if enabled():
                for spec, _ in closed_profiles:
                    prior = pg.execute("SELECT value FROM settings WHERE name=%s", ("work.model."+spec.id,)).fetchone()
                    if prior and prior[0]!=digest(spec.destination.encode()):
                        raise RuntimeError("changed_work_destination")
            models = [] if enabled() else configured()
            if not models and os.getenv("GALPI_INKLING_ACCOUNTS"):
                raise RuntimeError("inkling_unconfigured")
            for spec, adapter in models:
                pin = pg.execute("SELECT value FROM settings WHERE name='work.model.inkling'").fetchone()
                if pin and pin[0]!=digest(spec.destination.encode()):
                    raise RuntimeError("changed_work_destination")
                result["inkling"] = adapter.profile.route
        idle(pg)
    return dict(result,idle=True)


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["artifacts","probe","report","preflight","idle"])
    args = parser.parse_args()
    try:
        print(json.dumps(check(args.mode),ensure_ascii=False,indent=2))
    except Exception as exc:
        code = str(exc) if type(exc) is RuntimeError and str(exc).isidentifier() else type(exc).__name__
        parser.exit(1,"Check failed: "+code+"\n")
