"""Read-only tools for the Ministry of Government Legislation's public OPEN LAW MCP."""

from datetime import date
import re
from urllib.parse import quote, unquote

ENDPOINT = "https://www.law.go.kr/lawmcp"
_BASE = "https://www.law.go.kr/"
_LINKS = {
    "openlaw": "법령/",
    "openlaw-cases": "LSW/precInfoP.do?precSeq=",
    "openlaw-interpretations": "LSW/expcInfoP.do?expcSeq=",
}
_TOOLS = {
    "law": ("법령", "search_law_name", "get_article", "mst", "법령명으로 검색하고 선택한 시행본의 조문을 한 조씩 조회합니다."),
    "law-cases": ("판례", "search_precedent", "get_precedent", "prec_id", "사건명 또는 본문을 검색해 원문 조회가 가능한 판례를 확인합니다."),
    "law-interpretations": ("법령해석례", "search_law_interpretation", "get_law_interpretation", "interpretation_id",
                            "법제처의 안건명 또는 본문을 검색하고 질의요지·회답·이유를 확인합니다."),
}


def _arg(name, label, kind="string", required=False, **opts):
    return {"name": name, "label": label, "type": kind, "in": "argument", "required": required, **opts}


def templates():
    result = {}
    for key, (name, search, read, identifier, description) in _TOOLS.items():
        find = [_arg("query", "검색어 (200자 이내)", required=True),
                _arg("display", "결과 수", "integer", default=5, choices=list(range(1, 21)))]
        detail = [_arg(identifier, "선택한 자료의 일련번호", required=True)]
        if key == "law":
            detail.append(_arg("articleNumber", "조문 번호 (예시 제3조의2)", required=True, default="제1조"))
        else:
            find.append(_arg("full_text", "본문 검색", "boolean", default=False))
        fields = dict(id="id", title="title", body="body", url="url", version="version")
        result[key] = dict(name="국가법령정보 · " + name, description=description, operations={
            "search": dict(method="MCP", tool=search, profile="open"+key+"-search",
                           inputs=find, fields=dict(fields, list="items")),
            "read": dict(method="MCP", tool=read, profile="open"+key+"-read",
                         inputs=detail, id_input=identifier, fields=fields),
        })
    return result


def citation(profile, raw):
    if not isinstance(raw, str) or len(raw) > 2048:
        return ""
    family, _, role = profile.rpartition("-")
    if family not in _LINKS or role not in ("read", "search"):
        return ""
    prefix = _BASE + _LINKS[family]
    if not raw.startswith(prefix):
        return ""
    tail = raw[len(prefix):]
    if family != "openlaw":
        return raw if re.fullmatch("[0-9]{1,40}", tail) else ""
    title, _, section = unquote(tail).partition("/")
    if (not title or not title.isprintable() or title in (".", "..") or re.search(r"[\\?#%]", title)
            or (section and not re.fullmatch("제[0-9]+조(?:의[0-9]+)?", section))):
        return ""
    return prefix + quote(title, safe="") + ("/" + quote(section, safe="") if section else "")


def reference_detail(record):
    """A law search hit does not prove that an article was read."""
    url = record.get("url")
    if not isinstance(url, str) or not url.startswith(_BASE):
        return {}
    if verified := citation("openlaw-read", url):
        section = unquote(verified[len(_BASE + _LINKS["openlaw"]):]).partition("/")[2]
        if section and record["title"].endswith(" " + section):
            return {"legalKind": "article", "article": section}
        if not section:
            return {"legalKind": "index"}
    return {}


def _text(row, field):
    value = row.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ValueError("remote_format")
    return value.strip()


def _id(value):
    if not isinstance(value, str) or not re.fullmatch("[0-9]{1,40}", value):
        raise ValueError("remote_format")
    return value


def _date(value):
    if not isinstance(value, str) or not re.fullmatch("[0-9]{8}", value):
        raise ValueError("remote_format")
    return date.fromisoformat(value).isoformat()


def arguments(profile, args):
    """Only the selected row supplies edition, effective date and detail identifiers."""
    family, _, role = profile.rpartition("-")
    if family not in _LINKS or role not in ("search", "read"):
        raise ValueError("remote_format")
    if role == "search":
        if len(args["query"]) > 200:
            raise ValueError("remote_format")
        return args
    if profile == "openlaw-read":
        mst, effective, title = args["mst"].split(":", 2)
        _date(effective)
        match = re.fullmatch(r"(?:제\s*)?([1-9][0-9]{0,3})\s*조(?:\s*의\s*([1-9][0-9]?))?", args["articleNumber"])
        if not title or not match:
            raise ValueError("remote_format")
        params = dict(mst=_id(mst), ef_yd=effective, no=int(match[1]))
        if match[2]:
            params["branch"] = match[2]
        return params
    name = "prec_id" if profile == "openlaw-cases-read" else "interpretation_id"
    return {name: _id(args[name])}


def _paragraphs(row, keys=("항", "호", "목", "세목")):
    if not keys:
        return
    parts = row.get(keys[0], [])
    if not isinstance(parts, list):
        raise ValueError("remote_format")
    for part in parts:
        if not isinstance(part, dict) or not isinstance(part.get("내용"), str):
            raise ValueError("remote_format")
        if part["내용"].strip():
            yield part["내용"].strip()
        yield from _paragraphs(part, keys[1:])


def _law(row, args, read):
    title = _text(row, "법령명")
    if read:
        request = arguments("openlaw-read", args)
        mst, effective = request["mst"], request["ef_yd"]
        article = f"제{request['no']}조" + (f"의{request['branch']}" if "branch" in request else "")
        # get_article does not echo the MST. The returned title, law-level date,
        # article and branch must match the chosen row and requested article.
        if (args["mst"] != f"{mst}:{effective}:{title}" or row.get("법령_시행일자") != effective
                or row.get("조문") != article or row.get("조문번호") != str(request["no"])
                or row.get("가지번호", "") != request.get("branch", "")
                or row.get("MST", mst) != mst):
            raise ValueError("remote_format")
        content = [_text(row, "본문"), *_paragraphs(row)]
        display = title + " " + article
    else:
        mst, effective = _id(row.get("MST")), _text(row, "ef_yd")
        if row.get("시행일자") != effective:
            raise ValueError("remote_format")
        content = ["검색 목록 · 조문은 별도로 조회하세요.", *_metadata(row, ("법령구분", "소관부처", "제개정"))]
        display = title
        article = ""
    url = _BASE + _LINKS["openlaw"] + title + ("/" + article if article else "")
    return dict(id=f"{mst}:{effective}:{title}", title=display, version=f"MST {mst}", url=url,
                body="\n".join(["법령 시행일 " + _date(effective), *content]))


def _metadata(row, keys):
    return [k + " " + row[k].strip() for k in keys if isinstance(row.get(k), str) and row[k].strip()]


def _decision(family, row, args, read):
    if family == "openlaw-cases":
        key, title, when = "prec_id", "사건명", "선고일자"
        meta = ("사건번호", "법원명", "사건종류", "판결유형")
        body = ("참조조문", "판시사항", "판결요지", "판례내용")
    else:
        key, title, when = "interpretation_id", "안건명", "해석일자"
        meta = ("안건번호", "질의기관", "해석기관")
        body = ("질의요지", "회답", "이유")
        if read and row.get("해석기관") != "법제처":
            raise ValueError("remote_format")
    locator = _id(row.get(key))
    lines = [when + " " + _date(row.get(when)), *_metadata(row, meta)]
    if read:
        if args[key] != locator:
            raise ValueError("remote_format")
        _text(row, "판례내용" if key == "prec_id" else "회답")
        if any("offset" in name.lower() and row[name] for name in row):
            lines.append("본문의 일부만 제공됐습니다.")
        lines.extend(_metadata(row, body))
    else:
        lines.insert(0, "검색 목록 · 원문은 별도로 조회하세요.")
    return dict(id=locator, title=_text(row, title), version=locator,
                url=_BASE + _LINKS[family] + locator, body="\n".join(lines))


def normalize(profile, data, args):
    family, _, role = profile.rpartition("-")
    if family not in _LINKS or role not in ("search", "read") or not isinstance(data, dict):
        raise ValueError("remote_format")
    read = role == "read"

    def record(row):
        result = _law(row, args, read) if family == "openlaw" else _decision(family, row, args, read)
        url = citation(profile, result["url"])
        if not url or (read and "출처" in row and citation(profile, row["출처"]) != url):
            raise ValueError("remote_format")
        result["url"] = url
        return result

    if read:
        return record(data)
    rows = data.get("결과")
    if (data.get("query") != args["query"] or not isinstance(rows, list) or len(rows) > args.get("display", 5)
            or not all(isinstance(row, dict) for row in rows)
            or (family == "openlaw-interpretations" and data.get("기관") != "법제처")):
        raise ValueError("remote_format")
    if family == "openlaw-cases":
        rows = [row for row in rows if row.get("본문조회") != "불가"]
    return dict(items=[record(row) for row in rows])
