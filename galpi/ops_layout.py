"""Server-rendered navigation for the operations console. No client script."""
from html import escape

from .branding import WORDMARK

VIEWS = {
    "home": ("운영 요약", "M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z"),
    "errors": ("오류 분석", "M12 3 2 21h20Z M12 10v4 M12 17v.1"),
    "trace": ("작업 조회", "M18 10a7.5 7.5 0 1 1-15 0 7.5 7.5 0 1 1 15 0 M16 16l5 5"),
    "chat": ("채팅 성능", "M3 4h18v13H9l-6 4z M7 9h10 M7 13h6"),
    "live": ("문서·공동편집", "M5 3h10l4 4v14H5z M14 3v5h5 M9 12h6 M9 16h4"),
    "files": ("파일·기억 정리", "M2 6V4h8l3 3h9v13H2z M2 10h20"),
    "auth": ("로그인·가입", "M16 7a4 4 0 1 1-8 0 4 4 0 1 1 8 0 M4 21a8 7 0 0 1 16 0"),
    "usage": ("사용량·비용", "M3 3v18h18 M8 16v-5 M13 16V5 M18 16V8"),
}
FILTERS = {"all": ("전체", 400, 599), "5xx": ("서버 오류", 500, 599),
           "403": ("접근 거절", 403, 403), "401": ("인증", 401, 401),
           "409": ("충돌", 409, 409), "499": ("취소", 499, 499)}


def icon(view):
    return (f'<svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" '
            f'stroke="currentColor" stroke-width="1.7" stroke-linejoin="round" stroke-linecap="round">'
            f'<path d="{VIEWS[view][1]}"/></svg>')


def link(view, hours):
    return "/work/ops/usage" if view == "usage" else f"/work/ops?view={view}&amp;hours={hours}"


def sidebar(current, hours=24):
    items = []
    for key, (label, _) in VIEWS.items():
        if key in ("home", "chat"):
            items.append("<small>" + ("모니터링" if key == "home" else "서비스 분석") + "</small>")
        active = ' aria-current="page"' if key == current else ""
        items.append(f'<a href="{link(key,hours)}"{active}>{icon(key)}{label}</a>')
    from .closed_env import enabled
    closed = ('<a href="/work/ops/closed"' + (' aria-current="page"' if current == "closed" else '')
              + '>폐쇄망 설정 마법사</a>') if enabled() else ""
    menu = f"""<nav aria-label="관리자 메뉴">{''.join(items)}
    <small>설정</small>{closed}
    <a href="/work/ops/connectors">커넥터 <span>↗</span></a>
    <a href="/work/ops/connectors#market">업무도구 마켓 <span>↗</span></a>
    <a href="/work/ops/instructions">AI 지침 관리 <span>↗</span></a></nav>"""
    return f"""<aside><a class="brand" href="/work/ops"><b>{WORDMARK}</b> 관리자</a>
    <div class="wide-menu">{menu}</div>
    <details class="mobile-menu"><summary>관리자 메뉴</summary>{menu}</details>
    <a class="back" href="/">← 서비스로 돌아가기</a></aside>"""


def search(hours, trace="", invalid=False):
    alert = ('<p role="alert" class="bad">작업번호는 숫자와 영문 A~F로 5~24자리를 입력하세요.</p>'
             if invalid else "")
    return f"""<form class="lookup" action="/work/ops" role="search">
    <input type="hidden" name="hours" value="{hours}"><input type="hidden" name="view" value="trace">
    <label for="number">{icon("trace")} 작업번호</label>
    <input id="number" aria-label="작업번호" name="trace" value="{escape(trace)}"
           placeholder="앞 5자리 이상 또는 전체 24자리" autocomplete="off" spellcheck="false">
    <button>조회</button>{f'<a href="{link("trace",hours)}">초기화</a>' if trace or invalid else ''}</form>{alert}"""


STYLE = """
body.console{margin:0;max-width:none;padding:0;display:grid;grid-template-columns:214px minmax(0,1fr);font-family:system-ui,sans-serif;letter-spacing:-.02em;--accent:#3659c6;--bg:#f5f7fb;--line:#dfe5ee;--text:#16243b;--sub:#58677e;--tint:#edf2ff}
.console aside{position:sticky;top:0;height:100dvh;overflow:auto;padding:23px 16px;background:var(--card);border-right:1px solid var(--line)}
.console aside nav{display:block;margin:0}.console aside a{display:flex;align-items:center;gap:11px;padding:10px 13px;border:0;color:var(--sub);font-weight:550;background:none;border-radius:8px}
.console aside a span{margin-left:auto}.console aside .brand{color:var(--text);font-size:16px;padding-top:0;gap:9px}.console aside .brand b{white-space:nowrap;font-size:20px;color:var(--accent);letter-spacing:-1px}
.console aside small{margin:24px 13px 7px;font-size:12px;font-weight:600}.console aside .back{margin-top:22px;border-top:1px solid var(--line);border-radius:0;font-size:13px;padding-top:20px}
.console main{width:100%;max-width:1370px;min-width:0;margin:0 auto;padding:30px clamp(18px,3vw,48px) 40px}
.console header{margin-bottom:20px}.console h1{margin:0;color:var(--text)}.console h2{font-size:17px}
.console header nav,.filters{display:flex;gap:5px;justify-content:flex-start}.console header a,.filters a{padding:6px 12px;font-size:13px;border-radius:7px}
.console a[aria-current],.console button{background:var(--accent);color:white;border-color:transparent}
.console aside a[aria-current],.console a:hover{background:var(--tint);color:var(--accent);text-decoration:none}.console button:hover{filter:brightness(.9)}
.console .lookup{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:10px 14px;margin:0 0 20px;gap:10px}
.lookup input::placeholder{color:var(--sub)}.mobile-menu{display:none}
.lookup label,.tile span,.pair{display:flex;align-items:center;gap:8px}.lookup label{font-weight:650}.lookup input{flex:1;min-width:90px;border:0;border-radius:4px}.lookup button{padding:7px 23px}
.console .stats{align-items:stretch}.tile, .console article,.console details,.console .stats div{background:var(--card);border:1px solid var(--line);border-radius:13px;box-shadow:0 2px 4px #22376004}
.tile{color:var(--sub);padding:17px 18px}.tile strong{font-size:29px;margin-top:5px;font-variant-numeric:tabular-nums}.tile svg,.lookup svg{color:var(--accent)}
.tile span:after{content:"›";margin-left:auto}.tile .bad,.console .bad{color:var(--bad)}
.pair{justify-content:space-between;flex-wrap:wrap}.pair a{font-size:13px}
.console article,.console details{margin-top:18px;padding:20px}.console p{font-size:13px}.console small{font-size:12px}
.console section{max-height:62vh}.console th{font-weight:550;z-index:1}.console tr:last-child td{border:0}.console tbody tr:hover{background:var(--bg)}
.console td:last-child{min-width:95px}.console td small{max-width:32em;overflow-wrap:anywhere}.console td a{font-variant-numeric:tabular-nums}
.console .split{display:grid;grid-template-columns:1fr 1fr;gap:16px}
.console .line{display:grid;grid-template-columns:1fr auto;gap:4px 14px;align-items:center;padding:12px 0;border-bottom:1px solid var(--line);overflow-wrap:anywhere}
.line:last-child{border:0}.line small{color:var(--sub)}.line b{font-weight:600;color:var(--text)}.line em{grid-column:2;grid-row:1/3;font-size:13px}
.console progress{width:100%;height:7px;grid-column:1/-1;appearance:none;border:0;border-radius:6px;overflow:hidden;background:var(--bg);margin:6px 0}
progress::-webkit-progress-bar{background:var(--bg)}progress::-webkit-progress-value{background:#698af1;border-radius:6px}progress::-moz-progress-bar{background:#698af1}
.console footer{margin:24px 0;color:var(--sub);font-size:12px;overflow-wrap:anywhere}.console :focus-visible{outline:3px solid var(--accent);outline-offset:1px}
@media(prefers-color-scheme:dark){body.console{--text:#eff4ff;--sub:#b9c6d9;--bg:#131b28;--card:#1b2638;--accent:#a2baff;--tint:#233755;--line:#31405a}.console button,.console header a[aria-current],.console .filters a[aria-current]{color:#13203b}}
@media(max-width:1040px){body.console{grid-template-columns:185px minmax(0,1fr)}.console .stats{grid-template-columns:1fr 1fr}.console .split{grid-template-columns:1fr;gap:0}}
@media(max-width:800px){body.console{display:block}.console aside{position:static;height:auto;padding:10px 12px;border:0;display:grid;grid-template-columns:1fr auto;gap:6px}.console aside .brand,.console aside .back{padding:0;margin:0;border:0}.wide-menu{display:none}.console .mobile-menu{display:block;grid-column:1/-1;grid-row:2;padding:7px 12px;margin:0}.mobile-menu summary{color:var(--accent)}.console aside nav{display:grid;grid-template-columns:1fr 1fr;gap:2px}.console aside small{grid-column:1/-1;margin:10px 6px 2px}.console aside nav a{padding:7px 6px;gap:6px}.console main{padding:16px 12px}.console article,.console details,.tile{padding:13px}.console header nav{margin:0}.console h1{font-size:21px}.console .lookup{gap:5px;padding:8px}.lookup label{width:100%}.lookup button{padding:7px 12px}.lookup input{font-size:13px;padding:7px}.console .stats{gap:8px}.console header a{padding:6px 9px}}
"""
