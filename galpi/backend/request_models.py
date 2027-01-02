"""Request validation shared by Chat Next and the authenticated Galpi API."""
from dataclasses import dataclass
import re
from typing import Annotated, Literal

from pydantic import BaseModel, Field


_BODY = re.compile(r"\n\s*(?=#{1,6} |[□○] |\[(?:원문|참고자료|본문)(?:\]|\s*·)|\x60{3})")
_EDIT = re.compile(r"줄여|줄이|다듬|요약|압축|재작성|수정|고쳐|정리|보완|바꿔")


def intent(text):
    # An edit instruction followed by a pasted report. Headings and body
    # describe the source, including verbs that are not retrieval requests.
    parts = _BODY.split(text, maxsplit=1)
    if len(parts) == 2 and _EDIT.search(parts[0]):
        return parts[0].strip(), True
    return text, False


# An explicit source limit on the live request only. Never inspect documents
# or earlier messages to set a future turn's scope.
_ATTACHMENTS_ONLY = re.compile(
    r"(?:붙임|첨부)(?:(?:한|된|하신)\s+[가-힣]{1,16}?|(?:한|된|하신)?\s*(?:파일|자료|문서|내용|물)?)\s*만(?:을|으로)?\s*"
    r"(?!(?:이?\s*아니|이?\s*아닌|으로는|으로도|\w+지\s*(?:말|마|않)))"
    r"(?:사용|활용|참고|참조|근거|확인|보고|읽|기준|바탕|검토|분석|비교|요약|답|작성|[.!?]|$)"
    r"|(?:업무\s*공간|자료함)\s*(?:의\s*)?(?:자료|파일|문서)?(?:은|는|을|를)?\s*"
    r"(?:사용|참조|활용|참고|검색)하지\s*(?:마|말|않)"
    r"|\buse only (?:the )?(?:current )?(?:attachments|attached files)\b", re.I
)

# A connector may have a multi-word title. Honor the same explicit one-turn
# restriction for a named selection, including a question pasted with a table.
_CONNECTOR_ONLY = re.compile(
    r"첨부(?:한|된|하신)?\s*(?:[가-힣A-Za-z0-9·_-]{1,24}\s+){0,4}"
    r"(?:통계|집계표?|자료|결과|표)만(?:을|으로)?\s*"
    r"(?!(?:이?\s*아니|이?\s*아닌|으로는|으로도|\w+지\s*(?:말|마|않)))"
    r"(?:사용|이용|활용|참고|참조|근거|확인|보고|읽|기준|바탕|검토|분석|비교|요약|답|작성|[.!?]|$)"
)

_CURRENT_INPUT = re.compile(
    r"(?:(?:이번|이|현재)\s*(?:메시지|질문|요청|입력|프롬프트)(?:에(?:서)?|의)?\s*"
    r"(?:(?:적은|쓴|제시한|제공한|담긴|있는)\s*)?(?:내용|자료|정보|사실)?|"
    r"(?:이번|현재|(?<![가-힣])이|가상|아래|다음)\s*(?:자료|정보|사실|내용))\s*만(?:을|으로)?"
    r"(?!\s*(?:이?\s*아니|이?\s*아닌|으로는|으로도|\w+지\s*(?:말|마|않)))"
    r"(?=\s*(?:사용|활용|참고|참조|바탕|근거|확인|보고|읽|기준|검토|분석|비교|요약|작성|답|[.!?,]|$)|으로(?!는|도))"
)

_NO_HISTORY = re.compile(
    r"(?:이전|과거)\s*대화[^.!?\n]{0,45}(?:검색하거나\s*)?(?:검색|참고|사용|참조)하지\s*(?:마|말)"
)


_THIS_CHAT = re.compile(
    r"(?:이번|이|현재)\s*(?:대화|채팅)(?:방)?(?:에서|에|로)?만"
    r"(?!\s*(?:이?\s*아니|이?\s*아닌|국한하지|한정하지|쓰지|사용하지|적용하지))"
    r"|\bonly (?:in|for) this (?:chat|conversation)\b", re.I
)


# A reference to an earlier upload on this branch is different from a new
# attachment. Keep list-shaped prohibitions out of the positive recall rules.
_EXCLUDE_RECALL = re.compile(
    r"(?:(?:다른|타|이전|과거|별도(?:의)?)\s*(?:대화|채팅|세션|저장\s*자료)|"
    r"(?:저장(?:된|한)?\s*자료|저장(?:된|한)?\s*기억))"
    r"[^.!?。;\n]{0,88}?(?:금지(?!하지\s*(?:말|마|않))|"
    r"(?:검색|조회|참고|참조|사용|활용|전달)하지\s*(?:마|말|않)|쓰지\s*(?:마|말)|"
    r"제외(?:해|하|할|[.!?]|$))")
_BRANCH_UPLOAD = re.compile(
    r"(?:(?:이번|이|현재)\s*(?:대화|채팅)(?:방)?(?:에서|에)?|앞서|이전에?|먼저|아까)"
    r"\s*(?:직접\s*)?(?:첨부|올린|올렸|업로드)|첨부했(?:었)?던|올렸던|"
    r"(?:이번|이|현재)\s*(?:대화|채팅)(?:방)?의\s*(?:한|두|세|네|[0-9]+)?\s*(?:파일|자료|문서)")
_FILES_ONLY = re.compile(
    r"(?:첨부|올린|올렸던|업로드|(?:대화|채팅)(?:방)?의\s*(?=(?:한|두|세|네|[0-9]+)?\s*(?:파일|자료|문서)))[^.!?。;\n]{0,110}?"
    r"만(?:을|으로)?\s*(?!(?:이?\s*아니|이?\s*아닌|으로는|으로도|\w+지\s*(?:말|마|않)))"
    r"(?:사용|활용|참고|참조|근거|보고|읽|기준|바탕|검토|분석|비교|요약|답|작성|[.!?]|$)")
_FILE_COUNT = re.compile(
    r"(?:첨부|올린|올렸던|업로드|(?:대화|채팅)(?:방)?의)[^.!?。;\n]{0,88}?"
    r"(?:(?<![가-힣0-9])(?P<before>한|두|세|네|[0-9]{1,3})\s*(?:개(?:의)?\s*)?(?:파일|문서|자료)"
    r"|(?:파일|문서|자료)\s*(?P<after>한|두|세|네|[0-9]{1,3})\s*(?:개|건))")
_COUNT = {"한": 1, "두": 2, "세": 3, "네": 4}


@dataclass(frozen=True)
class InputLimit:
    mode: Literal["current", "conversation", "files"]
    count: int | None = None
    corrections: bool = False
    correction_field: str | None = None


def input_limit(request) -> InputLimit | None:
    """Narrow one request. Never grant recall from a match in an earlier turn."""
    if getattr(request, "current_only", False):
        return InputLimit("current")
    q, _ = intent(getattr(request, "text", ""))
    connector = getattr(request, "connector", None) or getattr(request, "connectors", None)
    writing = (getattr(request, "onedit", None) or {}).get("writing")
    if connector and not writing and not getattr(request, "target", None) and _CONNECTOR_ONLY.search(q):
        return InputLimit("current")
    if _CURRENT_INPUT.search(q):
        return InputLimit("current")
    files_only = _FILES_ONLY.search(q)
    if files_only and re.search(r"(?:이번|이|현재)\s*(?:메시지|입력|질문)에\s*(?:직접\s*)?첨부", q):
        return InputLimit("current")
    excluded = _EXCLUDE_RECALL.search(q)
    if _BRANCH_UPLOAD.search(q) and (files_only or excluded):
        match = _FILE_COUNT.search(q)
        count = None
        if match:
            number = match["before"] or match["after"]
            count = int(number) if number.isdecimal() else _COUNT[number]
        # Preserve a literal field restriction ("정정한 …만") if supplied.
        correction = re.search(r"정정|바로잡|수정한|고쳐\s*준", q)
        field = re.search(r"(?:정정한|수정한|바로잡은)\s+([가-힣A-Za-z]{2,16})만", q)
        name = field[1] if field and field[1] not in ("내용", "부분", "사항", "내용들") else None
        return InputLimit("files", count, bool(correction), name)
    if files_only and _FILE_COUNT.search(files_only[0]):
        return InputLimit("current")
    if _ATTACHMENTS_ONLY.search(q) or _NO_HISTORY.search(q):
        return InputLimit("current")
    if excluded or _THIS_CHAT.search(q) or getattr(request, "conversation_only", False):
        return InputLimit("conversation")
    return None


def restricted_input(request):
    limit = input_limit(request)
    return limit is not None and limit.mode in ("current", "files")


def conversation_only(request):
    limit = input_limit(request)
    return limit is not None and limit.mode == "conversation"


class Send(BaseModel):
    text: str = Field(min_length=1, max_length=200000)
    parent: str | None = None
    files: list[str] = Field(default_factory=list)
    approve: bool = False
    history: bool = False
    web: bool = False
    correction: bool = False
    workspace: str | None = Field(default=None, max_length=200)
    target: str | None = Field(default=None, max_length=40)
    onedit: dict | None = None


ConnectorToken = Annotated[str, Field(pattern="^[a-f0-9]{32}$")]
MAX_CONNECTOR_PICKS = 20


class DirectSend(Send):
    shared_space: str | None = Field(default=None, pattern="^W[a-f0-9]{16}$")
    # The authenticated Galpi composer submits the actual selected attachments.
    # Keep the old API contract for other clients and for the public preview.
    text: str = Field(min_length=1)
    use_attached: bool = Field(default=False, strict=True)
    # The authenticated site's registry validates the id before any side effects.
    model: str | None = Field(default=None, strict=True)
    auto_tools: bool = Field(default=False, strict=True)
    # A restriction on public lookups, never a grant or external transfer consent.
    auto_sources: list[Literal["law", "data", "kosis"]] | None = Field(default=None, max_length=3)
    # One-turn availability hint. Never changes the web-only or access policy.
    web_first: bool = Field(default=False, strict=True)
    current_only: bool = Field(default=False, strict=True)
    conversation_only: bool = Field(default=False, strict=True)
    # Opt in per message. Legacy callers and the unauthenticated preview have no menu.
    writing_mode: Literal["auto", "off"] | None = None
    # Reuse a visible request in the same chat without creating a new chat.
    resume_of: str | None = Field(default=None, min_length=1, max_length=40)
    retry_of: str | None = Field(default=None, max_length=40)
    connector: ConnectorToken | None = None
    connectors: list[ConnectorToken] = Field(default_factory=list, max_length=MAX_CONNECTOR_PICKS)


class Fork(BaseModel):
    before: str
    explicit: bool = Field(default=False, strict=True)


class Toggle(BaseModel):
    enabled: bool


class ArchiveCode(BaseModel):
    code: str = Field(min_length=1, max_length=128)


class Memory(BaseModel):
    body: str = Field(min_length=1, max_length=4000)
    scope: str = Field(max_length=200)
    kind: Literal["preference", "fact", "method", "experience", "role", "background",
                  "progress", "work_method"] = "preference"
    confirmed: bool
    active: bool = True
