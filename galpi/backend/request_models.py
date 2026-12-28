"""Request validation shared by Chat Next and the authenticated Galpi API."""
import re
from typing import Annotated, Literal

from pydantic import BaseModel, Field


# An explicit source limit on the live request only. Never inspect documents
# or earlier messages to set a future turn's scope.
_ATTACHMENTS_ONLY = re.compile(
    r"첨부(?:(?:한|된|하신)\s+[가-힣]{1,16}?|(?:한|된|하신)?\s*(?:파일|자료|문서|내용|물)?)\s*만(?:을|으로)?\s*"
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
    r"(?:(?:이번|이|현재)\s*(?:메시지|질문|요청|입력|프롬프트)(?:에(?:서)?)?\s*"
    r"(?:(?:적은|쓴|제시한|제공한|담긴|있는)\s*)?(?:내용|자료|정보|사실)?|"
    r"(?:가상|아래|다음)\s*(?:자료|정보|사실|내용))\s*만(?:을|으로)?"
    r"(?!\s*(?:이?\s*아니|이?\s*아닌|으로는|으로도|\w+지\s*(?:말|마|않)))"
    r"(?=\s*(?:사용|활용|참고|참조|바탕|근거|작성|답|[.!?,]|$)|으로(?!는|도))"
    r"|(?:이전|과거)\s*대화[^.!?\n]{0,45}(?:검색하거나\s*)?(?:검색|참고|사용|참조)하지\s*(?:마|말)"
)


_THIS_CHAT = re.compile(
    r"(?:이번|이|현재)\s*(?:대화|채팅)(?:방)?(?:에서|에|로)만"
    r"(?!\s*(?:이?\s*아니|이?\s*아닌|국한하지|한정하지|쓰지|사용하지|적용하지))"
    r"|\bonly (?:in|for) this (?:chat|conversation)\b", re.I
)


def conversation_only(request):
    return bool(_THIS_CHAT.search(getattr(request, "text", "")))


def restricted_input(request):
    connector = getattr(request, "connector", None) or getattr(request, "connectors", None)
    writing = (getattr(request, "onedit", None) or {}).get("writing")
    return bool(getattr(request, "current_only", False)
                or (connector and not writing and not getattr(request, "target", None)
                    and _CONNECTOR_ONLY.search(getattr(request, "text", "")))
                or _ATTACHMENTS_ONLY.search(getattr(request, "text", ""))
                or _CURRENT_INPUT.search(getattr(request, "text", "")))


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
    # The authenticated Galpi composer submits the actual selected attachments.
    # Keep the old API contract for other clients and for the public preview.
    text: str = Field(min_length=1)
    use_attached: bool = Field(default=False, strict=True)
    # The authenticated site's registry validates the id before any side effects.
    model: str | None = Field(default=None, strict=True)
    auto_tools: bool = Field(default=False, strict=True)
    current_only: bool = Field(default=False, strict=True)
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
