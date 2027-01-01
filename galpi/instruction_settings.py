"""Site-wide instructions. Only the existing operations administrator may publish changes."""
import asyncio
import json
from typing import Literal
from urllib.parse import parse_qsl

from starlette.exceptions import HTTPException
from starlette.responses import HTMLResponse, RedirectResponse

from .backend.edit_guidance import BASE_INSTRUCTIONS, CITATION, INKLING_ADDITION, SOLAR_ADDITION
from .backend.store import dump, uid
from .writing.profiles import REPORT_DRAFT

SETTINGS_NAME = "galpi.instructions.v1"
URL = "/work/ops/instructions"
WORDING = (
    "명칭이나 문구를 묻거나 옮길 때는 사용자 원문에서 그대로 가져오고, 바꿔 달라는 부분만 고친다. "
    "누가 무엇까지 확정했는지 구분한다. 결정 시점과 시행 시점을 구별하고, 정해지지 않은 후속 절차는 덧붙이지 않는다."
)
DIALOGUE = (
    "각자의 선택은 본인이 바꾸기 전까지 유지한다. "
    "지정한 정정만 반영해 결과를 다시 구하고, 대상에 따라 답이 달라지면 먼저 짧게 묻는다."
)
DEFAULTS = dict(wording=WORDING, dialogue=DIALOGUE, report=REPORT_DRAFT, luna="", solar=SOLAR_ADDITION, inkling=INKLING_ADDITION,
                base=BASE_INSTRUCTIONS, citation=CITATION)
LABELS = dict(luna="루나", solar="솔라", inkling="잉클링",
              base="공통 기본 지침", citation="출처 인용")
LIMITS = dict(luna=1500, solar=1500, inkling=1500, base=3000, citation=500)


def load(store):
    with store.db() as db:
        row = db.execute("SELECT value FROM settings WHERE name=?", (SETTINGS_NAME,)).fetchone()
    if not row:
        return DEFAULTS, ""
    record = json.loads(row[0])
    return DEFAULTS | record["overrides"], record["revision"]


def save(store, revision, values, defaults) -> str | Literal[False] | None:
    overrides = {k: v for k, v in values.items() if v != defaults[k]}
    version = uid()
    with store.db() as db:
        row = db.execute("SELECT value FROM settings WHERE name=?", (SETTINGS_NAME,)).fetchone()
        if revision != (json.loads(row[0])["revision"] if row else ""):
            return False
        if row:
            # Preserve prior import settings not exposed in this editor.
            overrides.update({k: v for k, v in json.loads(row[0])["overrides"].items() if k not in defaults})
        updated = dump(dict(revision=version, overrides=overrides))
        if row:
            changed = db.execute("UPDATE settings SET value=? WHERE name=? AND value=?",
                                 (updated, SETTINGS_NAME, row[0]))
        else:
            changed = db.execute("INSERT INTO settings(name,value) VALUES(?,?) ON CONFLICT(name) DO NOTHING",
                                 (SETTINGS_NAME, updated))
        return version if changed.rowcount == 1 else None


STEPS = {
    "system": ("전체 공통", "일반 자동 대화는 공통 지침을 사용합니다. 모델별 기본 문구는 스킬 집필 시 적용하고, 관리자가 변경한 문구는 일반 대화에도 적용합니다. 보도자료 집필은 공통 지침을 사용합니다. 2차 편집은 공통 지침만 사용합니다. 간소화된 호출은 인용 근거가 있을 때만 출처 지침을 보냅니다."),
    "first": ("의도분석", "자동 모드에서 일반 답변을 하거나 작성 스킬을 선택합니다. 도구가 필요하면 허용된 범위에서 요청 후 이어서 답합니다."),
    "draft": ("1차 집필", "스킬별 작성 방식은 해당 스킬 탭에서 설정합니다. 서로 다른 스킬을 함께 쓰면 집필과 서식을 한 번에 적용합니다. 파일 합치기는 첫 쪽 요약만 한 번 작성합니다."),
    "layout": ("2차 편집", "Gemma 4 31B가 사용자 요청 원문과 1차 원고에 편집 공통 지침과 선택한 서식을 적용합니다. 이전 대화와 원자료는 다시 보내지 않습니다. 저장된 스킬의 편집 지침은 해당 버전을 따릅니다."),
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
    add("system", "wording", "일반 대화의 표현과 결정 상태", DEFAULTS["wording"], 500)
    add("system", "dialogue", "일반 대화 이어가기", DEFAULTS["dialogue"], 500)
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
    add("layout", "finish", "스킬 미지정 편집 원칙", p.FINISH, 3000)
    for item in catalog(operations_only=True):
        key, title = item["key"], item["title"]
        if item.get("operation") == "compile-hwpx":
            add("draft", "weekly", title + " · 첫 쪽 요약", _weekly_guide(item), 6000)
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


async def handle(req, store, actor):
    from . import instruction_skills
    from .instruction_ui import render
    from .writing import directory

    if req.query_params.get("starters") == "1":
        from . import signup_skills
        return await signup_skills.handle(req, store, URL)
    skills = await asyncio.to_thread(lambda: {i["key"]: i for i in directory.entries()})
    scope = req.query_params.get("skill", "")
    skill = skills.get(scope)
    if len(req.query_params.getlist("skill")) > 1:
        raise HTTPException(400)
    if scope and not skill:
        raise HTTPException(404)
    shared = await asyncio.to_thread(registry)
    groups = instruction_skills.schema(skill) if skill else shared
    item = req.query_params.get("item", "")
    url = URL + ("?skill=" + scope if skill else "")
    common, current = await asyncio.to_thread(load, store)
    live = await asyncio.to_thread(instruction_skills.live_modes, store, skills)

    def page(groups, values, revision, message="", status=200, active="first", focus="", locked=False):
        connected = bool(getattr(store, "document_editor", None))
        html = render(groups, STEPS, values, revision, message, status, active, focus, URL,
                      skills, skill, shared, common, locked, connected, live)
        return HTMLResponse(html, status_code=status)

    if req.method == "GET":
        values, revision = common, current
        if skill:
            publication = await asyncio.to_thread(instruction_skills.publication, store, skill, actor)
            if not isinstance(publication, tuple):
                return page(groups, {}, "", "수정 가능한 공개본이 없어 배포 기준 지침만 표시합니다. "
                            "마켓의 공개 상태와 심사 여부를 확인하세요.", active="draft", locked=True)
            values, revision = publication
        step = req.query_params.get("step")
        active = step if step in groups else ("draft" if skill else "system")
        if item:
            active = next((k for k, fields in groups.items() if item in fields), active)
        return page(groups, values, revision, "저장했습니다." if revision and req.query_params.get("saved") == revision else "",
                    active=active, focus=item)
    if req.method != "POST":
        raise HTTPException(405)
    if req.headers.get("content-type", "").partition(";")[0] != "application/x-www-form-urlencoded":
        raise HTTPException(415)
    defaults = {k: v for fields in groups.values() for k, (_, v, _) in fields.items()}
    if skill:
        defaults["delivery"] = "single" if skill["singlePass"] else "two"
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
            if len(value) > limit or "\0" in value or (not value and k not in ("luna", "solar", "inkling", "wording", "dialogue")):
                return page(groups, values, revision, f"{label} 내용을 확인하세요. 최대 {limit}자입니다.", 400, step, k)
    if skill:
        if values["delivery"] not in ("single", "two"):
            raise HTTPException(400)
        try:
            saved = await asyncio.to_thread(instruction_skills.publication, store, skill, actor, revision, values)
        except HTTPException as exc:
            if exc.detail == "missing_editor":
                return page(groups, values, revision, "Gemma 4 편집 모델 연결 후 2차 편집을 선택하세요.",
                            400, fields["step"], item)
            if exc.status_code not in (409, 422):
                raise
            return page(groups, values, revision, "집필·편집·서식 전체가 제목을 포함해 4,000자 이내인지, "
                        "단계 제목을 중복 입력했는지 확인하세요.", 400, fields["step"], item)
    else:
        saved = await asyncio.to_thread(save, store, revision, values, defaults)
    if not isinstance(saved, str) or not saved:
        return page(groups, values, revision, "다른 관리자가 먼저 저장했습니다. 입력 내용을 복사한 뒤 최신 설정을 다시 열어 주세요.", 409, fields["step"], item)
    step = fields["step"]
    selection = "&item=" + item if item in groups[step] or (skill and item == "shape") else ""
    return RedirectResponse(url + ("&" if skill else "?") + "saved=" + saved + "&step=" + step + selection, status_code=303)
