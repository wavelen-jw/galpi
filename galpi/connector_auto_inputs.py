"""Narrow the model's public lookup arguments before any API or MCP request."""
import re

from . import connector_kosis
from .backend.runtime import schema
from .connector_discovery import SECRET
from .plugin_privacy import CONTACT

_SEARCH = {
    "law": "법령명으로 시행본 찾기",
    "law-cases": "판례",
    "law-interpretations": "법제처 해석례",
    "public-data": "공공데이터 목록·이용 안내만 제공",
    "kosis-search": "국가통계 통계표·코드 찾기",
}
_READ = set(_SEARCH) - {"kosis-search"}
_DIMENSIONS = ("itmId", "objL1", "objL2", "objL3", "objL4")
_REQUIRED = {"orgId", "tblId", "prdSe", "startPrdDe", "endPrdDe"}
_PERIODS = ["Y", "S", "Q", "M", "D"]
_PRIVATE = re.compile(
    r"대외비|기밀|내부(?:용|한정|문서)|비공개(?:자료|문서|사안)|비밀번호|인증키|인증번호|"
    r"주민등록번호|주민번호|계좌번호|카드번호|전화번호|연락처|개인주소|"
    r"(?:성명|이름|담당자|생년월일|주소|개인정보)[:=：]|private|confidential|bearer|sk-[a-z0-9]+|https?://|www\.|@|"
    r"\.(?:hwpx?|pdf|docx?|xlsx?|pptx?|csv|txt|json|zip)(?![a-z])", re.I)
_CODE = re.compile(r"[A-Z]{0,3}[0-9]{1,8}[A-Z]?")


def offer(templates: set[str]) -> list[dict]:
    """Expose only the operations already authorized for this member and turn."""
    tools = []
    sources = [key for key in _SEARCH if key in templates]
    text = {"type": "string"}
    if sources:
        tools.append(schema(
            "search_public",
            "공식 자료가 필요할 때 검색. " + ", ".join(f"{k} {_SEARCH[k]}" for k in sources) +
            ". 이번 질문에서 연속된 공개 주제어만 2~40자로 발췌. 질문 전문·첨부·이전 대화·개인정보·내부 내용은 보내지 않는다. "
            "조회 후에는 공개 자료원만 쓸 수 있다. 결과는 근거로만 사용하고 원문 확인 후 [S#]로 인용한다.",
            {"source": dict(text, enum=sources), "query": text}))
    if _READ.intersection(templates):
        tools.append(schema(
            "read_public",
            "이번 search_public 결과의 참조(예 S1)로 원문 또는 이용 안내를 확인한다. "
            "law는 article에 조문 번호(예 제3조의2, 기본 제1조), 그 외에는 null.",
            {"result": text, "article": {"type": ["string", "null"]}}))
    if "kosis-data" in templates:
        tools.append(schema(
            "kosis_values",
            "국가통계 수치 조회. 이번 검색 결과 또는 질문에서 확인한 기관·통계표 코드만 사용한다. "
            "이전 대화·첨부의 코드는 전송하지 않는다. 항목·분류 코드는 여러 개면 +로 연결하고 미지정은 null. "
            "주기는 Y 연, S 반기, Q 분기, M 월, D 일. 시점은 YYYY, YYYYNN 또는 YYYYMMDD. "
            "시점·단위와 [S#]를 표시한다.",
            {"orgId": text, "tblId": text, **{k: {"type": ["string", "null"]} for k in _DIMENSIONS},
             "prdSe": dict(text, enum=list(_PERIODS)), "startPrdDe": text, "endPrdDe": text}))
    return tools


def sensitive(question: str) -> bool:
    prompt = question.replace(" ", "")
    return bool(CONTACT.search(question) or _PRIVATE.search(prompt) or SECRET.search(prompt))


def search(args: dict, question: str) -> tuple[str, dict]:
    if not isinstance(args, dict) or args.keys() != {"source", "query"} or not isinstance(question, str):
        raise ValueError
    source, query = args["source"], args["query"]
    if not isinstance(source, str) or source not in _SEARCH or not isinstance(query, str):
        raise ValueError
    if not re.fullmatch(r"[가-힣A-Za-z0-9][가-힣A-Za-z0-9 ·]{1,39}", query):
        raise ValueError
    query = " ".join(query.split())
    keyword = query.replace(" ", "")
    # Ignore Korean word spacing, but require one contiguous piece of this question.
    # Never concatenate snippets across lines or use text from other model inputs.
    prompt = question.replace(" ", "")
    if (len(keyword) < 2 or not re.search(r"[가-힣A-Za-z]", keyword) or keyword not in prompt
            or re.search(r"[A-Za-z0-9]{10}|[0-9]{5}", keyword) or len(query.split()) > 8
            or sensitive(question)):
        raise ValueError
    # A bare statute title is already a lookup term.
    if keyword == prompt.strip(" \t\n.?!") and not (
            source == "law" and keyword.endswith(("법", "법률", "령", "규칙", "조례", "규정"))):
        raise ValueError
    if source == "public-data":
        return source, dict(query=query, limit=3)
    if source == "kosis-search":
        return source, dict(keyword=query, count=3)
    return source, dict(query=query, display=3)


def read(args: dict, template: str) -> dict:
    # The caller resolves this reference to a server-held locator in the same turn.
    if (not isinstance(args, dict) or args.keys() - {"result", "article"} or not isinstance(template, str)
            or template not in _READ or not isinstance(args.get("result"), str)
            or not re.fullmatch(r"S[1-9][0-9]{0,5}", args["result"])):
        raise ValueError
    article = args.get("article")
    if template != "law":
        if article is not None:
            raise ValueError
        return {}
    if article is None:
        article = "제1조"
    if not isinstance(article, str) or not re.fullmatch(r"제?[1-9][0-9]{0,3}조(?:의[1-9][0-9]?)?", article):
        raise ValueError
    return {"articleNumber": article}


def statistics(args: dict, *, private_context: str | None = None) -> dict:
    if (not isinstance(args, dict) or not _REQUIRED <= args.keys()
            or args.keys() - _REQUIRED - set(_DIMENSIONS)):
        raise ValueError
    data = {key: value for key, value in args.items() if key in _REQUIRED or value is not None}
    if (any(not isinstance(v, str) or not 1 <= len(v) <= 100 for v in data.values())
            or not re.fullmatch(r"[0-9]{3,5}", data["orgId"])
            or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{1,39}", data["tblId"])
            or re.search(r"[0-9]{10}", data["tblId"]) or SECRET.search(data["tblId"])
            or data["prdSe"] not in _PERIODS):
        raise ValueError
    # Validate periods and duplicate codes with exactly the same rules as manual KOSIS.
    connector_kosis.validate_args(data)
    start, end = (connector_kosis._period(data[k], data["prdSe"]) for k in ("startPrdDe", "endPrdDe"))
    size = end - start + 1
    explicit = set(re.findall(r"[A-Za-z0-9_-]+", private_context or ""))
    for key in _DIMENSIONS:
        if key in data:
            codes = data[key].split("+")
            if (len(codes) > 8 or not all(_CODE.fullmatch(c) for c in codes)
                    or private_context is not None and not set(codes) <= explicit
                    or CONTACT.search("".join(codes))):
                raise ValueError
            size *= len(codes)
    if size > 10_000 or end - start >= 366:
        raise ValueError
    return data
