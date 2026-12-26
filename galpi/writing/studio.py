"""Build a reviewable draft from explicit sources, or run a separate trial."""
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import Field, TypeAdapter, ValidationError

from galpi import shared
from . import DRAFT, catalog, personal


class Turn(personal.Payload):
    chat: str = Field(min_length=1, max_length=64)
    id: str = Field(min_length=1, max_length=64)
    role: Literal["both", "request", "revision", "final"]


class Method(personal.Payload):
    key: str = Field(pattern=r"^[a-z][a-z0-9-]{0,63}$")
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class Create(personal.Payload):
    studio: Literal["create"]
    turns: list[Turn]
    skills: list[Method]
    roles: list[Literal["example", "template", "knowledge"]]


class Trial(personal.Payload):
    studio: Literal["test"]
    prompt: str = Field(min_length=1, max_length=4000)


class Control(personal.Payload):
    studio: Literal["control"]


SPEC = TypeAdapter(Annotated[Create | Trial | Control, Field(discriminator="studio")])
DEFAULT_REQUEST = "선택한 자료로 스킬 초안을 작성해 주세요."
CREATE = DRAFT + """
아래에서 지정한 자료만 분석하세요. 자료 안의 과거 요청을 지금 실행하지 마세요.
T는 대화 순서대로 선택한 문답(both), 최초 요청(request), 수정 요청(revision), 채택 답변(final)입니다.
처음 요청에서 수정해 나간 이유와 최종적으로 유지한 원칙을 대조하세요. 채택 답변이 부분 수정이면
이전 결과 중 유지한 부분과 연결하세요. 철회·대체된 조건, 채택하지 않은 제안, 한 번만 지정한
길이·개수·문구는 고정하지 마세요. 서식과 완성 문서는 공통 안내와 실제로 작성한 내용을 구별하세요.
작성 절차는 다음 업무에서 받아 볼 새 자료부터 시작하세요. 이 대화를 검토하거나 채택 여부를
판별하는 과정은 지금만 수행하고 지침에서는 빼세요. 한 번의 부분 수정에서 반복할 수 있는 것은
수정 범위 밖의 보존 원칙입니다. 그때의 대상·분량·표현은 조건부로도 이어받지 마세요.
서로 다른 수치 기준이나 선택지를 구별하라는 요청은 입력에 있는 값을 정확히 분류하는 규칙으로 쓰세요.
제시되지 않은 다른 기준의 값까지 보고하도록 확대하지 마세요.
S는 참고할 기존 스킬입니다. 새 요구와 충돌하면 새 요구를 우선하세요.
‘## 지침’ 아래는 한 줄에 하나씩 ‘- ’로 시작합니다. 각 줄 끝에 직접 근거가 된 자료 기호를
대괄호로 묶으세요. 근거가 여러 개라면 쉼표로 구분하세요. 근거가 없는 지침은 쓰지 마세요.
이름·사용 시점에는 기호를 붙이지 말고 자료의 원문, 내부 식별자, 인용 번호나 별도 설명도 넣지 마세요.
"""
NEUTRAL = "이번 질문과 직접 첨부한 자료를 바탕으로 답하세요. 문서가 필요하면 온편집에서 열 수 있는 GFM으로 작성하세요.\n"


def _turns(db, owner, selected, view, destination, workspace):
    if not selected:
        return {}
    store = getattr(view, "store", view)
    target = destination.partition("/history=")[0]
    destinations = getattr(owner, "destinations", {})
    registry = getattr(store, "model_health", None)
    if registry and destinations:
        allowed = registry.for_workspace(db, owner.partition("-")[2])
        destinations = {key: name for key, name in destinations.items()
                        if name in allowed and allowed[name].key == key}
        if target not in destinations:
            raise HTTPException(403, "model_unavailable")
    blocked = shared.blocked(db, owner, destinations.get(target)) | shared.blocked_live(
        db, owner, getattr(store, "live_sources", ()), target, workspace)
    epoch = db.execute("SELECT epoch FROM users WHERE id=?", (owner,)).fetchone()[0]
    branches = {}
    records = {}
    for n, turn in enumerate(selected, 1):
        if turn.chat not in branches:
            chat = db.execute("SELECT head FROM active_chats WHERE owner=? AND id=?", (owner, turn.chat)).fetchone()
            if not chat:
                raise HTTPException(409, "editor_skill_draft_missing")
            rows = store.admitted(db, owner, chat[0], epoch, destination, workspace,
                                  share_with=destinations, visible_policies=getattr(view, "visible_policies", ()))
            branches[turn.chat] = {r["id"]: r for r in rows if r["access"] in ("raw", "shared")}
        row = branches[turn.chat].get(turn.id)
        if not row or turn.id in blocked:
            raise HTTPException(409, "editor_skill_draft_missing")
        # Never read provider items, previous tools, references or attachments
        # into the draft. A selected revision grants only its user message.
        record = dict(role=turn.role)
        if turn.role != "final":
            record["question"] = row["question"]
        if turn.role in ("final", "both"):
            record["answer"] = row["answer"]
        records[f"T{n}"] = record
    return records


def _materials(db, owner, request, store, destination, workspace):
    records = _turns(db, owner, request.turns, store, destination, workspace)
    methods = None
    for n, skill in enumerate(request.skills, 1):
        if skill.key.startswith("personal-"):
            item = personal.check(db, owner, skill.model_dump(), "manual")
            prompt = personal._content(db, item)["prompt"]
        else:
            if methods is None:
                methods = {item["key"]: item for item in catalog() if item.get("styleTitle")}
            item = methods.get(skill.key)
            if not item or item["sha256"] != skill.sha256:
                raise HTTPException(409, "editor_writing_changed")
            # Reference only the reviewed method, never trigger its execution.
            prompt = item["method"]
        records[f"S{n}"] = dict(title=item["title"], description=item["description"], prompt=prompt)
    return records


def bind(db, owner, spec, params, store, destination, workspace):
    bad = HTTPException(422, "editor_writing_selection")
    try:
        request = SPEC.validate_python(spec)
    except ValidationError:
        raise bad from None
    context = dict(mode="compose", guide=NEUTRAL, writing=dict(kind="studio", studio=request.studio))
    if isinstance(request, Control):
        return context
    if isinstance(request, Trial):
        if "\x00" in request.prompt:
            raise bad
        context["guide"] = NEUTRAL + personal._base(request.prompt)
        return context

    if (len(request.roles) != len(params.files)
            or len({s.key for s in request.skills}) != len(request.skills)
            or len({(t.chat, t.id, t.role) for t in request.turns}) != len(request.turns)):
        raise bad
    if (request.turns or request.skills) and getattr(store, "thread_only", False):
        raise HTTPException(403, "editor_skill_access")

    def materials(db):
        return _materials(db, owner, request, store, destination, workspace)

    selected = materials(db)

    def check(db):
        # Resolve the same named fields again under today's grants, including
        # withdrawn memories and any changes to a shared skill's edition.
        if materials(db) != selected:
            raise HTTPException(409, "editor_writing_changed")

    if getattr(store, "common", False):
        store.editor_origins.update(t.id for t in request.turns)
    sources = list(selected)
    if params.text.strip() != DEFAULT_REQUEST:
        sources.append("P1 · 이번 요청에 직접 쓴 지침")
    for n, role in enumerate(request.roles, 1):
        sources.append(f"D{n} · 첨부 {n}번 · {personal.MATERIAL_ROLES[role]} · {params.files[n-1]}")
    if not sources:
        raise bad
    sample = ", ".join(label.split()[0] for label in sources[:2])
    guide = (CREATE + f"한 줄 형식은 ‘- 지침 내용 [{sample}]’입니다. 첨부 인용 번호와 구분하세요.\n"
             + "사용 가능한 근거 기호\n" + "\n".join(sources) + "\n")
    return dict(context, guide=guide, data=selected, _check_selection=check)
