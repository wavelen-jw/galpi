"""Site-wide instructions. Only the existing operations administrator may publish changes."""
import asyncio
import json
from html import escape
from urllib.parse import parse_qsl

from starlette.exceptions import HTTPException
from starlette.responses import HTMLResponse, RedirectResponse

from .backend.edit_guidance import BASE_INSTRUCTIONS, CITATION, INKLING_ADDITION, SOLAR_ADDITION
from .backend.store import dump, uid
from .writing.profiles import REPORT_DRAFT

KEY = "galpi.instructions.v1"
URL = "/work/ops/instructions"
DEFAULTS = dict(report=REPORT_DRAFT, luna="", solar=SOLAR_ADDITION, inkling=INKLING_ADDITION,
                base=BASE_INSTRUCTIONS, citation=CITATION)
LABELS = dict(report="보고서 1차 집필", luna="루나", solar="솔라", inkling="잉클링",
              base="공통 기본 지침", citation="출처 인용")
LIMITS = dict(report=6000, luna=1500, solar=1500, inkling=1500, base=3000, citation=500)


def load(store):
    with store.db() as db:
        row = db.execute("SELECT value FROM settings WHERE name=?", (KEY,)).fetchone()
    if not row:
        return DEFAULTS, ""
    record = json.loads(row[0])
    return DEFAULTS | record["overrides"], record["revision"]


def save(store, revision, values):
    overrides = {k: v for k, v in values.items() if v != DEFAULTS[k]}
    version = uid()
    updated = dump(dict(revision=version, overrides=overrides))
    with store.db() as db:
        row = db.execute("SELECT value FROM settings WHERE name=?", (KEY,)).fetchone()
        if revision != (json.loads(row[0])["revision"] if row else ""):
            return False
        if row:
            changed = db.execute("UPDATE settings SET value=? WHERE name=? AND value=?",
                                 (updated, KEY, row[0]))
        else:
            changed = db.execute("INSERT INTO settings(name,value) VALUES(?,?) ON CONFLICT(name) DO NOTHING",
                                 (KEY, updated))
        return version if changed.rowcount == 1 else None


def page(values, revision, message="", status=200):
    from .ops_log import STYLE

    def field(k):
        default = DEFAULTS[k]
        rows = {"report": 18, "base": 5, "citation": 2}.get(k, 3)
        badge = "기본값" if values[k] == default else "수정됨"
        required = "" if k in ("luna", "solar", "inkling") else "required"
        return f'''<article><nav><label for="{k}">{LABELS[k]}</label><span>최대 {LIMITS[k]:,}자　<em>{badge}</em></span></nav>
        <textarea id="{k}" name="{k}" rows="{rows}" maxlength="{LIMITS[k]}" {required}
        placeholder="추가 지침 없음" spellcheck="false">{escape(values[k])}</textarea>
        <details><summary>기본값 보기</summary><pre>{escape(default or "추가 지침 없음")}</pre></details>
        <label><input type="checkbox" name="reset_{k}" value="1"> 저장할 때 이 항목을 기본값으로 복원</label></article>'''

    notice = f'<p role="alert" class="{"bad" if status != 200 else "notice"}">{escape(message)}</p>' if message else ""
    return HTMLResponse(f'''<!doctype html><html lang="ko"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1"><title>AI 지침 관리 · 모두의 행정AI</title>
    <style>{STYLE}</style><header><b>모두의 행정AI　/　관리자</b><a href="/work/ops">운영 현황</a></header>
    <main><h1>AI 지침 관리</h1><p>저장하면 모든 사용자의 다음 요청부터 적용됩니다. 진행 중인 답변에는 영향을 주지 않습니다.
    지침은 외부 모델에 전송되므로 개인정보와 비밀값을 입력하지 마세요.</p>{notice}
    <form class="guides" method="post" action="{URL}">
    <input type="hidden" name="revision" value="{escape(revision)}">
    <h2>보고서 작성</h2><p>보고서 작성법을 직접 지정하거나 자동 선택하면 1차 집필에 적용됩니다. 부분 수정과 2차 서식 적용은 별도로 처리됩니다.</p>
    {field("report")}
    <h2>모델별 추가 지침</h2><p>해당 모델의 일반 대화와 문서 작성에 공통으로 적용됩니다. 비우면 추가 지침을 보내지 않습니다.</p>
    {field("luna")}{field("solar")}{field("inkling")}
    <h2>전체 모델 공통 지침</h2><p>세 모델의 시스템 메시지에 사용됩니다. 간소화된 호출에서는 인용할 근거가 있을 때만 출처 지침을 붙입니다.</p>
    {field("base")}{field("citation")}
    <nav class="publish"><a href="{URL}">변경 취소</a><button type="submit">변경 사항 저장</button></nav>
    </form></main></html>''', status_code=status)


async def handle(req, store):
    if req.method == "GET":
        values, revision = await asyncio.to_thread(load, store)
        return page(values, revision, "저장했습니다." if revision and req.query_params.get("saved") == revision else "")
    if req.method != "POST":
        raise HTTPException(405)
    if req.headers.get("content-type", "").partition(";")[0] != "application/x-www-form-urlencoded":
        raise HTTPException(415)
    body = bytearray()
    async for part in req.stream():
        if len(body) + len(part) > 160000:
            raise HTTPException(413)
        body.extend(part)
    try:
        pairs = parse_qsl(body.decode(), keep_blank_values=True, strict_parsing=True, errors="strict", max_num_fields=13)
    except ValueError:
        raise HTTPException(400) from None
    fields = dict(pairs)
    required = set(DEFAULTS) | {"revision"}
    if len(fields) != len(pairs) or not required <= fields.keys() <= required | {"reset_"+k for k in DEFAULTS}:
        raise HTTPException(400)
    revision = fields["revision"]
    values = {k: default if fields.get("reset_"+k) == "1" else fields[k].replace("\r\n", "\n").strip()
              for k, default in DEFAULTS.items()}
    for k, value in values.items():
        if len(value) > LIMITS[k] or "\0" in value or (not value and k in ("report", "base", "citation")):
            return page(values, revision, f"{LABELS[k]} 내용을 확인하세요. 최대 {LIMITS[k]}자입니다.", 400)
    saved = await asyncio.to_thread(save, store, revision, values)
    if not saved:
        return page(values, revision, "다른 관리자가 먼저 저장했습니다. 입력 내용을 복사한 뒤 최신 설정을 다시 열어 주세요.", 409)
    return RedirectResponse(URL + "?saved=" + saved, status_code=303)
