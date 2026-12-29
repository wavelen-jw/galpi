"""Narrow the model's public lookup arguments before any API or MCP request."""
import re

from . import connector_kosis
from .backend.runtime import schema
from .connector_discovery import SECRET
from .plugin_privacy import CONTACT

_SEARCH = {
    "law": "법령명 검색 후 조문 원문은 read_public, 신구법 비교·조문 탐색·관련 자료는 consult_law",
    "law-cases": "사건명 또는 법령명 제N조로 판례 검색",
    "law-interpretations": "안건명 또는 법령명 제N조로 법제처 해석례 검색",
    "public-data": "파일·API·표준데이터 검색. 공개 현황 파일은 첨부가 없어도 직접 찾아 분석할 수 있다. "
                   "사용자가 지정한 개인 파일을 공개 자료로 대체하지 않는다. 지역·범위 수식어를 뺀 핵심 명사로 검색",
    "kosis-search": "국가통계 표 찾기. 지역·시점 없이 지표명만 검색",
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
    tables = {"kosis-search", "kosis-data"} <= templates
    text = {"type": "string"}
    if sources:
        tools.append(schema(
            "search_public",
            "공식 자료가 필요할 때 검색. " + ", ".join(f"{k} {_SEARCH[k]}" for k in sources) +
            ". query는 이번 질문에 연속해서 나오는 짧은 공개 주제어 하나(2~40자). 단어를 조합하거나 덧붙이지 않는다. "
            "질문 전문·첨부·이전 대화·개인정보·내부 내용은 보내지 않는다. 조회 후에는 공개 자료원만 쓸 수 있다. "
            + ("공식 통계 수치는 kosis-search로 표를 찾고 read_public으로 항목·지역 코드를 확인한 뒤 kosis_values로 조회한다. " if tables else "")
            + "복합 질문은 필요한 자료원만 각각 검색한다. 독립적인 조회는 함께 요청할 수 있다. "
            "자료의 기준일·지역 범위·단위를 구분하고 각 근거를 [S#]로 인용한다.",
            {"source": dict(text, enum=sources), "query": text}))
    if _READ.intersection(templates) or tables:
        detail = "원문, 이용 안내 또는 통계표의 항목·분류 코드" if tables else "원문 또는 이용 안내"
        tools.append(schema(
            "read_public",
            f"이번 검색에서 can_read=true인 번호(예 S1)로 {detail}를 확인한다. "
            "law는 article에 조문 번호(예 제3조의2, 기본 제1조), 그 외에는 null.",
            {"result": text, "article": {"type": ["string", "null"]}}))
    if "kosis-data" in templates:
        tools.append(schema(
            "kosis_values",
            "국가통계 수치 조회. 이번 검색 결과 또는 질문에서 확인한 기관·통계표 코드만 사용한다. "
            "read_public에서 확인했거나 이번 질문에 명시된 코드만 쓴다. 항목과 지역 등 필요한 분류를 지정하고 여러 개면 +로 연결한다. 나머지는 null. "
            "주기는 Y 연, S 반기, Q 분기, M 월, D 일. 시점은 YYYY, YYYYNN 또는 YYYYMMDD. "
            "여러 지역·시점의 증감과 비교는 한 표에서 해당 범위를 함께 조회한다. 시점·단위와 [S#]를 표시한다.",
            {"orgId": text, "tblId": text, **{k: {"type": ["string", "null"]} for k in _DIMENSIONS},
             "prdSe": dict(text, enum=list(_PERIODS)), "startPrdDe": text, "endPrdDe": text}))
    if "public-data" in templates:
        tools.append(schema(
            "analyze_public_file",
            "can_analyze인 공공데이터 결과 번호로 포털 파일 또는 표준데이터 전체를 내려받아 분석한다. "
            "처음에 열 이름을 모르면 result 외 모두 null로 파일의 실제 열과 건수를 확인한 뒤 같은 번호로 다시 호출한다. "
            "filter_column과 filter_value는 열 이름과 정확히 일치시킬 값, group_by는 그룹별 건수를 구할 열, "
            "주소 기준 시도별 비교는 지원되는 파일의 group_by에 '시도(주소·지역명)'을 쓴다. "
            "numeric_column은 합계·평균·최소·최대를 구할 열이다. 필요 없는 조건은 null. 파일 내용은 파일 분석 결과 [S#]를 인용한다.",
            {"result": text, **{k: {"type": ["string", "null"]} for k in _FILE_OPTIONS}}))
    if "law" in templates:
        operations = ["articles", "compare"]
        if "law-cases" in templates:
            operations.append("cases")
        if "law-interpretations" in templates:
            operations.append("interpretations")
        tools.append(schema(
            "consult_law",
            "이번 법령 검색 결과 번호로 추가 조회. articles는 조문 제목·번호 탐색(query에 질문의 짧은 검색어), "
            "compare는 신구법 비교(두 기준일 YYYYMMDD, to_date만 주면 그 시점과 직전, 둘 다 null이면 검색 시행본과 직전). "
            + ("cases는 참조 판례, " if "cases" in operations else "")
            + ("interpretations는 관련 법령해석례, " if "interpretations" in operations else "")
            + "articles 외에는 article에 제N조를 지정할 수 있다. 불필요한 값은 null. 검색 후 read_public으로 원문 확인.",
            {"result": text, "operation": dict(text, enum=operations),
             **{k: {"type": ["string", "null"]} for k in ("article", "from_date", "to_date", "query")}}))
    if "public-data" in templates:
        tools.append(schema(
            "compare_public",
            "이번 파일 분석 결과(S번호) 두 건의 같은 그룹별 차이를 계산하거나 파일과 통계 수치를 시도별로 대응한다. "
            "left는 파일 분석, right는 다른 파일 분석 또는 kosis_values 수치 결과 번호. "
            "measure는 파일 행 수(rows) 또는 수치 열 합계(sum). 인구 대비 비교는 파일을 시도(주소·지역명)로 집계하고 "
            "인구 통계 하나를 분모로 scale에 기준 인원(예 10000)을 지정한다. 두 파일은 scale=null. 양쪽 출처를 모두 인용한다.",
            {"left": text, "right": text, "measure": dict(text, enum=["rows", "sum"]),
             "scale": {"type": ["integer", "null"]}}))
    return tools


_FILE_OPTIONS = ("filter_column", "filter_value", "group_by", "numeric_column")


def law_request(args, question, locator):
    from . import connector_law_links
    if (not isinstance(args, dict) or sensitive(question)
            or args.keys() - {"result", "operation", "article", "from_date", "to_date", "query"}):
        raise ValueError
    opts = {k: v for k, v in args.items() if k != "result"}
    if opts.get("query") is not None:
        _, values = search(dict(source="law", query=opts["query"]), question)
        opts["query"] = values["query"]
    if "operation" not in opts:
        raise ValueError
    return connector_law_links.plan(locator=locator, **opts)


def file_options(args: dict) -> dict:
    if (not isinstance(args, dict) or not isinstance(args.get("result"), str)
            or not re.fullmatch(r"S[1-9][0-9]{0,5}", args["result"])):
        raise ValueError
    return analysis_options({k: v for k, v in args.items() if k != "result"})


def analysis_options(args: dict) -> dict:
    if not isinstance(args, dict) or args.keys() - set(_FILE_OPTIONS):
        raise ValueError
    options = {k: args.get(k) for k in _FILE_OPTIONS}
    if (any(v is not None and (not isinstance(v, str) or not 1 <= len(v) <= 80
                               or v != v.strip() or not v.isprintable() or sensitive(v))
            for v in options.values())
            or bool(options["filter_column"]) != bool(options["filter_value"])):
        raise ValueError
    return options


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
        # The portal searches dataset titles literally. Preserve a contiguous
        # user term and drop catalog type / nationwide labels when possible.
        topic = re.sub(r"\s*(?:표준\s*데이터|파일\s*데이터|공공\s*데이터|파일)$", "", query).strip()
        topic = re.sub(r"^전국\s*", "", topic)
        if len(topic.replace(" ", "")) >= 2 and re.search(r"[가-힣A-Za-z]", topic):
            query = topic
        return source, dict(query=query, limit=20)
    if source == "kosis-search":
        return source, dict(keyword=query, count=3)
    return source, dict(query=query, display=3)


def read(args: dict, template: str, *, table_codes=False) -> dict:
    # The caller resolves this reference to a server-held locator in the same turn.
    if (not isinstance(args, dict) or args.keys() - {"result", "article"} or not isinstance(template, str)
            or (template not in _READ and not (table_codes and template == "kosis-search"))
            or not isinstance(args.get("result"), str)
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


# Long numeric identifiers (e.g. towns) are only valid as verified classifications.
_CLASS_CODE = re.compile(r"[1-9][0-9]{9}")


def statistics(args: dict, *, private_context: str | None = None, verified=None) -> dict:
    if (not isinstance(args, dict) or not _REQUIRED <= args.keys()
            or args.keys() - _REQUIRED - set(_DIMENSIONS)):
        raise ValueError
    data = {key: value for key, value in args.items() if key in _REQUIRED or value is not None}
    if (any(not isinstance(v, str) or not 1 <= len(v) <= (220 if k in _DIMENSIONS else 100) for k, v in data.items())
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
            allowed = (verified or {}).get(key, {})
            if (len(codes) > 20 or (len(codes) > 8 or len(data[key]) > 100) and not set(codes) <= allowed.keys()
                    or not all(_CODE.fullmatch(c) or
                    (key != "itmId" and c in allowed and _CLASS_CODE.fullmatch(c)) for c in codes)
                    or private_context is not None and not set(codes) <= explicit.union(allowed)
                    or CONTACT.search("".join(codes))):
                raise ValueError
            size *= len(codes)
    if size > 10_000 or end - start >= 366:
        raise ValueError
    return data
