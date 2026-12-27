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
LABELS = dict(luna="루나", solar="솔라", inkling="잉클링",
              base="공통 기본 지침", citation="출처 인용")
LIMITS = dict(luna=1500, solar=1500, inkling=1500, base=3000, citation=500)


def load(store):
    with store.db() as db:
        row = db.execute("SELECT value FROM settings WHERE name=?", (KEY,)).fetchone()
    if not row:
        return DEFAULTS, ""
    record = json.loads(row[0])
    return DEFAULTS | record["overrides"], record["revision"]


def save(store, revision, values, defaults):
    overrides = {k: v for k, v in values.items() if v != defaults[k]}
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


STEPS = {
    "system": ("전체 공통", "모델별 추가 지침은 일반 답변과 문서 작성에 함께 적용됩니다. 간소화된 호출은 인용 근거가 있을 때만 출처 지침을 보냅니다."),
    "first": ("첫 모델 호출", "자동 모드에서 일반 답변을 하거나 작성 스킬을 선택합니다. 도구가 필요하면 허용된 범위에서 요청 후 이어서 답합니다."),
    "draft": ("1차 집필", "서로 다른 스킬을 함께 쓰면 집필과 서식을 한 번에 적용합니다. 주간업무보고 취합은 첫 쪽 요약만 한 번 작성합니다."),
    "layout": ("2차 서식 적용", "사용자 원문과 허용된 자료, 1차 원고에 공통 지침과 해당 서식을 적용합니다. 스킬마다 따로 수정할 수 있습니다."),
    "edit": ("부분 수정·후속", "부분 수정은 2차 서식 적용을 건너뜁니다. 이전 보고서 관련 지침은 해당 원문을 참조할 때만 사용합니다."),
}


def registry():
    # Open verified packages on the admin route, never during ordinary chat.
    from .writing import catalog, _weekly_guide, GUIDE, PAIR
    from .onedit.memo_batch import GUIDE as memo
    from .writing import profiles as p
    from .onedit.context import COMPOSE_AUTO, INTENT
    from .tool_menu import SEARCH, REQUEST, _HELP

    groups = {step: {} for step in STEPS}

    def add(step, key, label, text, limit=1500):
        groups[step][key] = (label, text, limit)

    for key in ("base", "citation", "luna", "solar", "inkling"):
        add("system", key, LABELS[key], DEFAULTS[key], LIMITS[key])
    add("first", "select", "스킬 선택 기준 · writing_method", p.SELECT)
    add("first", "target_priority", "작성 이력이 있는 원문 지정", p.TARGET_PRIORITY, 500)
    add("draft", "remaining", "선택 후 다른 스킬 추가 조회", p.REMAINING, 500)
    add("first", "compose_auto", "온편집에서 자동 선택", COMPOSE_AUTO)
    add("first", "attachment", "첨부자료 읽기 · 근거와 판단 구분", p.ATTACHMENT)
    add("first", "search", "자료 검색 · search", SEARCH)
    add("first", "request", "추가 도구 요청 · request_tools", REQUEST)
    for key, text in _HELP.items():
        add("first", "tool_" + key, "추가 도구 안내 · " + key, text, 500)
    add("draft", "intent_compose", "온편집 일반 작성", INTENT["compose"])
    add("layout", "finish", "서식 적용 공통 지침", p.FINISH, 3000)
    add("layout", "page", "공공보고서 서식 · 한 쪽 요청", p.PAGE)
    for item in catalog():
        key, title = item["key"], item["title"]
        if item.get("operation") == "compile-hwpx":
            add("draft", "weekly", title + " · 첫 쪽 요약", _weekly_guide(item), 6000)
            continue
        if key in p.PROFILES:
            add("first", "purpose_" + key, "자동 선택 설명 · " + title, p.PURPOSES[key], 500)
        label = title + (" · 자동 / 직접" if key in p.PROFILES else " · 직접")
        add("draft", p.draft_key(key), label, p.REPORT_DRAFT if key == "policy-report" else p.author_guide(item), 6000)
        add("layout", "format_" + key, title, item.get("principles", p.REPORT_SHAPE), 6000)
    add("draft", "draft_public-report", "스킬 없이 공공보고서 서식 지정", p.author_guide(dict(title="공공보고서")))
    add("layout", "format_public-report", "스킬 없이 공공보고서 서식 지정", p.REPORT_SHAPE, 6000)
    add("draft", "pair", "서식·제출본으로 작성 스킬 만들기", PAIR, 3000)
    add("draft", "reference", "첨부한 작성 스킬 참조 · 두 단계 공통", GUIDE)
    add("draft", "intent_form", "온편집 서식 채우기", INTENT["form"], 3000)
    add("edit", "intent_working", "온편집 작업본 수정", INTENT["working"], 3000)
    add("edit", "memo", "온편집 메모 일괄 처리", memo)
    add("edit", "revision_guide", "선택한 스킬의 부분 수정", p.REVISION, 3000)
    add("edit", "followup", "기존 보고서 후속 요청", p.policy_followup(method_only=True))
    add("edit", "shorten", "작성 이력이 없는 보고서 축약", p.SHORTEN)
    for mode, label in (("edit", "선택 영역 수정"), ("ask", "선택 영역 질문"), ("file", "저장 파일 참조")):
        add("edit", "intent_" + mode, "온편집 " + label, INTENT[mode])
    return groups


def page(groups, values, revision, message="", status=200, active="first", focus=""):
    from .ops_log import STYLE

    def field(k, label, default, limit, opened):
        value = values.get(k, default)
        badge = "기본값" if value == default else "수정됨"
        rows = min(18, max(3, len(value) // 65 + value.count("\n") + 2))
        return f'''<details class="entry" {"open" if opened else ""}>
        <summary>{escape(label)} <em>{badge}</em></summary>
        <textarea aria-label="{escape(label)}" id="{k}" name="{k}" rows="{rows}" maxlength="{limit}"
        placeholder="추가 지침 없음" spellcheck="false">{escape(value)}</textarea>
        <small>최대 {limit:,}자</small>
        <details><summary>기본값 보기</summary><pre>{escape(default or "추가 지침 없음")}</pre></details>
        <label><input type="checkbox" name="reset_{k}" value="1"> 저장할 때 이 항목을 기본값으로 복원</label></details>'''

    tabs, panels = [], []
    for step, fields in groups.items():
        title, intro = STEPS[step]
        tabs.append(f'<label><input type="radio" name="step" value="{step}" {"checked" if active == step else ""}>{title}</label>')
        entries = "".join(field(k, *spec, k == (focus or next(iter(fields)))) for k, spec in fields.items())
        panels.append(f'<div class="panel {step}"><h2>{title} · {len(fields)}개</h2><p>{intro}</p>{entries}</div>')
    notice = f'<p role="alert" class="{"bad" if status != 200 else "notice"}">{escape(message)}</p>' if message else ""
    return HTMLResponse(f'''<!doctype html><html lang="ko"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1"><title>AI 지침 관리 · 모두의 행정AI</title>
    <style>{STYLE}</style><header><b>모두의 행정AI　/　관리자</b><a href="/work/ops">운영 현황</a></header>
    <main><h1>AI 지침 관리</h1>{notice}
    <form class="guides" method="post" action="{URL}">
    <input type="hidden" name="revision" value="{escape(revision)}">
    <fieldset class="flow"><legend>작성 흐름에서 단계를 선택하세요</legend>
    <div class="route">{tabs[0]}<span>공통 기본 지침 ＋ 모델별 지침 ＋ 조건부 인용 지침</span></div>
    <div class="route"><b>자동 선택</b>{tabs[1]}<span>→</span>{tabs[2]}<span>→</span>{tabs[3]}<span>→ 사용자 검토</span></div>
    <div class="route"><b>다른 경로</b>{tabs[4]}<span>→ 지정 범위만 처리</span></div>
    <small>일반 질문 → 첫 호출에서 답변　·　스킬 직접 지정 → 1차 집필부터 시작　·　필요한 도구를 사용하면 추가 호출</small>
    </fieldset>
    {"".join(panels)}
    <p>저장하면 모든 단계의 변경 사항이 전체 사용자의 다음 요청부터 적용됩니다. 외부 모델에 전달되므로 개인정보와 비밀값을 입력하지 마세요.</p>
    <nav class="publish"><a href="{URL}">변경 취소</a><button type="submit">변경 사항 저장</button></nav>
    </form></main></html>''', status_code=status)


async def handle(req, store):
    groups = await asyncio.to_thread(registry)
    if req.method == "GET":
        values, revision = await asyncio.to_thread(load, store)
        step = req.query_params.get("step")
        return page(groups, values, revision, "저장했습니다." if revision and req.query_params.get("saved") == revision else "",
                    active=step if step in groups else "first")
    if req.method != "POST":
        raise HTTPException(405)
    if req.headers.get("content-type", "").partition(";")[0] != "application/x-www-form-urlencoded":
        raise HTTPException(415)
    defaults = {k: v for fields in groups.values() for k, (_, v, _) in fields.items()}
    body = bytearray()
    async for part in req.stream():
        if len(body) + len(part) > 2500000:
            raise HTTPException(413)
        body.extend(part)
    try:
        pairs = parse_qsl(body.decode(), keep_blank_values=True, strict_parsing=True, errors="strict",
                          max_num_fields=2 * len(defaults) + 2)
    except ValueError:
        raise HTTPException(400) from None
    fields = dict(pairs)
    required = set(defaults) | {"revision", "step"}
    if (len(fields) != len(pairs) or not required <= fields.keys() <= required | {"reset_"+k for k in defaults}
            or fields["step"] not in groups):
        raise HTTPException(400)
    revision = fields["revision"]
    values = {k: default if fields.get("reset_"+k) == "1" else fields[k].replace("\r\n", "\n").strip()
              for k, default in defaults.items()}
    for step, entries in groups.items():
        for k, (label, _, limit) in entries.items():
            value = values[k]
            if len(value) > limit or "\0" in value or (not value and k not in ("luna", "solar", "inkling")):
                return page(groups, values, revision, f"{label} 내용을 확인하세요. 최대 {limit}자입니다.", 400, step, k)
    saved = await asyncio.to_thread(save, store, revision, values, defaults)
    if not saved:
        return page(groups, values, revision, "다른 관리자가 먼저 저장했습니다. 입력 내용을 복사한 뒤 최신 설정을 다시 열어 주세요.", 409, fields["step"])
    return RedirectResponse(URL + "?saved=" + saved + "&step=" + fields["step"], status_code=303)
