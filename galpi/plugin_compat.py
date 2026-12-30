"""Advisory offline checks for a resolved plugin. Sandbox policy remains authoritative."""
import posixpath
import re
from urllib.parse import unquote

from .plugin_package import _INDEX, _LINKS, _SCRIPT, _mime

_MAX_BYTES = 2 * 1024 * 1024
_MAX_TOKENS = 16384
_MAX_ISSUES = 12
_ADVICE = {
    "external": ("외부 주소의 스크립트·스타일·리소스는 격리 화면에서 차단됩니다.",
                 "라이브러리와 리소스를 ZIP에 포함하고 상대 경로로 연결하세요."),
    "missing": ("참조한 파일이 앱에 없습니다.", "ZIP 안의 파일 위치와 대소문자를 확인하고 참조 경로를 맞추세요."),
    "module": ("패키지 이름만으로는 모듈을 불러오지 못할 수 있습니다.",
               "외부 개발 환경에서 의존성을 함께 빌드한 뒤 배포용 폴더를 ZIP으로 묶으세요."),
    "storage": ("격리 화면에서는 브라우저 저장소와 쿠키를 사용할 수 없습니다.",
                "개인 저장소 권한을 선택하고 모두의 행정AI의 storage.get·storage.set을 사용하세요."),
    "network": ("격리 화면에서 이 방식의 서버 연결은 지원하지 않습니다.",
                "정적 데이터는 ZIP에 포함하세요. 서버 연동은 내부 웹앱에서 허용한 GET·POST 경로로 요청하세요."),
    "worker": ("별도 작업자(Worker) 실행이 차단됩니다.", "작업자 없이 실행되는 브라우저용 빌드를 사용하세요."),
    "form": ("격리 화면은 폼 제출을 차단해 제출 처리 함수가 실행되지 않을 수 있습니다.",
             "폼 제출 대신 type=\"button\" 버튼의 click 이벤트에서 작업을 실행하세요."),
    "frame": ("다른 페이지를 내부 프레임에 띄울 수 없습니다.", "필요한 화면을 앱 안에 직접 구성하세요."),
    "private": ("비밀번호 입력란에 초기값이 포함돼 있습니다.",
                "계정 정보를 파일에서 삭제하고 등록한 내부 서비스의 사용자별 로그인을 사용하세요."),
    "partial": ("소스가 크거나 참조가 많아 일부만 검사했습니다.", "미리보기에서 주요 기능과 리소스를 직접 확인하세요."),
}
_REMOTE_FIX = "같은 서버의 정적 파일 경로로 연결하고 관리자 화면의 허용 경로에 등록하세요."

# Only look at resource-bearing tags. Never parse ordinary links as resources.
_TAG = re.compile(r"<!--.*?(?:-->|\Z)|<(?P<tag>script|style|link|img|video|audio|source|track|iframe|input|form)\b[^<>]{0,8192}>", re.I | re.S)
_END = {tag: re.compile(r"</"+tag+r"\s*>", re.I) for tag in ("script", "style")}
_JS = re.compile(
    r"""(?P<skip>//[^\n]*|/\*.*?(?:\*/|\Z)|"[^"\n]*"?|'[^'\n]*'?|\x60[^\x60]*\x60?)"""
    r"""|(?P<kind>\b(?:import|from)\b|\b(?:import|fetch|new\s+URL|require)\s*\(|\.src\s*=)\s*"""
    r"""(?P<quote>['"\x60])(?P<ref>[^'"\x60\\{}\r\n]{1,2048})(?P=quote)"""
    r"""|(?P<form>\.onsubmit\s*=|\baddEventListener\s*\(\s*['"]submit['"])"""
    r"""|(?P<storage>\b(?:localStorage|sessionStorage|indexedDB|document\s*\.\s*cookie)\b)"""
    r"""|(?P<worker>\b(?:new\s+(?:Shared)?Worker|navigator\.serviceWorker)\b)"""
    r"""|(?P<network>\b(?:new\s+(?:WebSocket|EventSource)|navigator\.sendBeacon)\s*\()"""
    r"""|(?P<xhr>\bnew\s+XMLHttpRequest\s*\()""", re.S)
_CSS = re.compile(r"""/\*.*?(?:\*/|\Z)|(?:\burl\(\s*|@import\s+(?=['"]))['"]?(?P<ref>[^\s'"()]{1,2048})""", re.I | re.S)
_REDACT = re.compile(r"secret|private|token|passw|api[-_.]?key|credential|auth|[0-9a-f]{16}", re.I)


def _tokens(text, mime):
    """Yield offsets and reference types, keeping a single forward scan per block."""
    if mime == "text/html":
        start = 0
        while match := _TAG.search(text, start):
            start = match.end()
            yield match.start(), None, ""
            if not match["tag"]:
                continue
            tag = match["tag"].lower()
            if tag == "iframe":
                yield match.start(), "frame", ""
                continue
            if tag == "form" and re.search(r"\s(?:action|onsubmit)(?=[\s=>])", match[0], re.I):
                yield match.start(), "form", ""
            if tag == "input" and re.search(r"""\btype\s*=\s*['"]?password\b""", match[0], re.I):
                if re.search(r"""\bvalue\s*=\s*['"]?[^'"\s>]""", match[0], re.I):
                    yield match.start(), "private", ""
            for ref in _LINKS.finditer(text, match.start(), start):
                if not text[ref.start()-1].isspace():
                    continue
                attr = ref["before"].lower()
                if attr.startswith(("src", "poster")) or (tag == "link" and attr.startswith("href")):
                    yield ref.start(), "path", ref["ref"]
            if tag not in _END:
                continue
            close = _END[tag].search(text, start)
            end = close.start() if close else len(text)
            yield from _code(text, start, end, tag == "style")
            start = close.end() if close else len(text)
    else:
        yield from _code(text, 0, len(text), mime == "text/css")


def _code(text, start, end, css):
    for match in (_CSS if css else _JS).finditer(text, start, end):
        if css:
            if match["ref"]:
                yield match.start(), "path", match["ref"]
            else:
                yield match.start(), None, ""
        elif match["ref"]:
            kind = match["kind"].split("(")[0].strip()
            yield match.start(), kind, match["ref"]
        else:
            yield match.start(), None if match.lastgroup == "skip" else match.lastgroup, ""


def _reference(files, file, kind, ref, remote):
    if kind in ("fetch", "xhr") and remote:
        return None, ""
    if not ref:
        return ("network" if kind == "xhr" else kind), ""
    if ref.lower().startswith(("data:", "blob:", "#")):
        return None, ""
    clean = ref.partition("?")[0].partition("#")[0]
    if ref.startswith("//") or re.match(r"^[a-z][a-z0-9+.-]*:", ref, re.I):
        if kind == "fetch":
            return "network", ""
        # Never return hosts, credentials or opaque URL segments.
        path = clean.partition("//")[2].partition("/")[2]
        filename = posixpath.basename(path)
        return "external", filename if re.fullmatch(r"[a-zA-Z][a-zA-Z.-]{0,32}\.(?:m?js|css)", filename) else ""
    if kind in ("import", "from", "require") and not clean.startswith((".", "/")):
        return "module", clean
    if not clean:
        return None, ""
    path = posixpath.normpath(posixpath.join(posixpath.dirname(file), unquote(clean))).removeprefix("/")
    if path in files:
        return None, ""
    if kind == "fetch" and not _mime(path):
        return "network", ""
    return "missing", posixpath.basename(path)


REVIEW_TEXT = (".html", ".htm", ".css", ".js", ".mjs", ".json", ".txt", ".csv", ".svg", ".map", ".md", ".webmanifest")
# Advisory findings never contain matched values. Do not fetch remote dependencies.
_CHECKS = (
    ("인증정보", re.compile(r"""(?i)(?:api[_-]?key|access[_-]?token|password|비밀번호|secret)["']?\s*[:=]\s*["'][^"'\s]{4,}|bearer\s+[a-z0-9_.-]{10,}|-----BEGIN [A-Z ]*PRIVATE KEY""")),
    ("개인 식별번호", re.compile(r"(?<!\d)\d{6}[- ]?[1-8]\d{6}(?!\d)")),
    ("계좌·카드번호", re.compile(r"(?:계좌(?:번호)?|카드번호)[ :：=]{0,12}\d[\d -]{7,24}")),
    ("연락처", re.compile(r"(?<!\d)01[016789][- ]?\d{3,4}[- ]?\d{4}(?!\d)|[\w.+-]{1,64}@[\w.-]{1,120}\.[A-Za-z]{2,}")),
)


def signals(text):
    for label, pattern in _CHECKS:
        if match := pattern.search(text):
            yield label, text.count("\n", 0, match.start()) + 1


def _sharing_hints(files):
    budget = _MAX_BYTES
    hints = []
    for path, body in sorted(files.items(), key=lambda it:it[0]!=_INDEX):
        if not path.lower().endswith(REVIEW_TEXT):
            continue
        if len(body) > budget:
            hints.append(dict(code="partial",file="앱 파일",line=1,reason="민감정보 검사 범위 초과",
                              fix="공유 전 전체 파일을 직접 확인하세요."))
        if budget <= 0:
            break
        raw = body[:budget]
        budget -= len(raw)
        for label, line in signals(raw.decode("utf-8", errors="replace")):
            hints.append(dict(code="sensitive", file=path if not _REDACT.search(path) else "앱 파일",
                              line=line, reason=label + " 포함 가능성",
                              fix="실제 정보는 공유 전에 지우고 예시 값으로 교체하세요. 인증정보는 서버에서 관리하세요."))
            if len(hints)>=_MAX_ISSUES:
                return hints
    return hints


_WORK_METHOD = re.compile(rb"\bgalpiWork\s*\??\.\s*(save|onRestore)\s*(?:\?\.)?\(")


def restore_scope(files: dict[str, bytes]) -> str:
    """Advisory only. Confirm a working round trip at runtime in the isolated frame."""
    budget = _MAX_BYTES
    methods = set()
    for path, data in files.items():
        if not path.lower().endswith((".js",".mjs",".htm",".html")):
            continue
        methods.update(m[1] for m in _WORK_METHOD.finditer(data,0,budget))
        if len(methods) == 2:
            return "results"
        budget -= len(data)
        if budget < 0:
            return "unknown"
    return "inputs" if not methods else "unknown"


def inspect_files(files: dict[str, bytes], *, remote=False, sharing=False) -> list[dict]:
    """Never fetch, execute, or include URLs or source snippets in findings."""
    findings: list[dict] = _sharing_hints(files) if sharing else []
    if len(findings) >= _MAX_ISSUES:
        return findings
    seen = set()
    budget, remaining = _MAX_BYTES, _MAX_TOKENS
    source = [k for k in files if _mime(k) in _SCRIPT]
    for name in sorted(source, key=lambda k:(k != _INDEX, len(files[k]), k)):
        raw = files[name]
        text = raw[:budget].decode("utf-8", errors="replace")
        budget -= len(raw)
        display = name if re.fullmatch(r"[\w./ -]{1,128}", name) and not _REDACT.search(name) else "앱 파일"
        for offset, kind, ref in _tokens(text, _mime(name)):
            remaining -= 1
            if remaining < 0:
                break
            if not kind:
                continue
            code, hint = _reference(files, name, kind, ref, remote)
            if not code:
                continue
            if _REDACT.search(hint) or not re.fullmatch(r"(?:@[a-z_-]+/)?[\w.-]{1,48}", hint):
                hint = ""
            key = (code, name, hint)
            if key in seen:
                continue
            seen.add(key)
            reason, fix = _ADVICE[code]
            if remote and code in ("external", "missing"):
                fix = _REMOTE_FIX
            findings.append(dict(code=code, file=display, line=text.count("\n",0,offset)+1,
                                 reason=reason+(" · "+hint if hint else ""), fix=fix))
            if len(findings) >= _MAX_ISSUES:
                return findings
        if budget < 0 or remaining < 0:
            reason, fix = _ADVICE["partial"]
            findings.append(dict(code="partial",file=display,line=1,reason=reason,fix=fix))
            break
    return findings
