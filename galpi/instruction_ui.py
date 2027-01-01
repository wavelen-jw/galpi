"""Self-contained operations editor. Only these two static assets can run on the page."""
from base64 import b64encode
from hashlib import sha256
from html import escape
from pathlib import Path
from .branding import BADGE_STYLE, WORDMARK


def _asset(ext):
    return Path(__file__).with_suffix(ext).read_text(encoding="utf8")


def _hash(text):
    return b64encode(sha256(text.encode()).digest()).decode()


STYLE, SCRIPT = _asset(".css") + BADGE_STYLE, _asset(".js")
CSP = (f"default-src 'none'; style-src 'sha256-{_hash(STYLE)}'; script-src 'sha256-{_hash(SCRIPT)}'; "
       "base-uri 'none'; form-action 'self'; frame-ancestors 'none'")

ICONS = {
    "system": "M4 6h7m4 0h5M4 12h2m4 0h10M4 18h10m4 0h2M15 6a2 2 0 1 1-4 0 2 2 0 1 1 4 0M10 12a2 2 0 1 1-4 0 2 2 0 1 1 4 0M18 18a2 2 0 1 1-4 0 2 2 0 1 1 4 0",
    "first": "M9 4H5a2 2 0 0 0-2 2v10a2 2 0 0 0 2 2h1v3l4-3h8a2 2 0 0 0 2-2v-4M16 2c.4 3.6 1.4 4.6 5 5-3.6.4-4.6 1.4-5 5-.4-3.6-1.4-4.6-5-5 3.6-.4 4.6-1.4 5-5ZM7 13h5",
    "draft": "M12 4H5a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2h13a2 2 0 0 0 2-2v-7M9 15l1-4L18 3a2.1 2.1 0 0 1 3 3l-8 8zM16 5l3 3",
    "layout": "M5 3h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2ZM3 9h18M10 9v12",
    "edit": "M4 8h10a6 6 0 0 1 0 12H9M9 3 4 8l5 5",
    "search": "M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0Zm-2 5 6 6",
    "arrow": "m9 6 6 6-6 6",
    "save": "M5 3h12l4 4v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2ZM8 3v6h8V3M8 21v-7h8v7",
    "info": "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM12 11v5M12 8h.01",
    "expand": "M4 10V4h6M14 4h6v6M20 14v6h-6M10 20H4v-6",
    "compare": "M3 4h18v16H3zM12 4v16M6 9h3m6 0h3M6 13h3m6 0h3",
    "list": "M8 6h13M8 12h13M8 18h13M3 6h.1M3 12h.1M3 18h.1",
}
HINTS = dict(system="기본 · 모델별", first="응답 · 스킬 선택", draft="내용 구성",
             layout="문서 완성", edit="기존 문서 편집")


def icon(name):
    return f'<svg aria-hidden="true" viewBox="0 0 24 24"><path d="{ICONS[name]}"/></svg>'


def _category(step, key):
    if step == "first":
        if key.startswith("purpose_"):
            return "스킬별 선택 설명"
        if key in ("select", "target_priority", "compose_auto"):
            return "선택 기준"
        return "자료와 도구"
    if step == "system":
        return "모델별 추가 지침" if key in ("luna", "inkling", "solar") else "공통 지침"
    if key in ("finish", "remaining", "intent_compose"):
        return "기본 설정"
    if key in ("draft_public-report", "format_public-report", "pair", "reference", "intent_form"):
        return "기타 작성 방식"
    if step == "edit":
        return "온편집" if key.startswith("intent_") or key == "memo" else "수정 기준"
    return "작성 스킬"


def _help(key, label, group, intro):
    if key == "wording":
        return "자동 일반 대화와 스킬 선택에 첫 질문부터 적용합니다. 스킬 집필·편집에는 보내지 않습니다. 비우면 적용하지 않습니다."
    if key == "dialogue":
        return "이전 답변이 포함된 일반 대화에서 선택과 정정을 해석하는 공통 기준입니다. 첫 질문과 스킬 집필·편집에는 보내지 않습니다. 비우면 적용하지 않습니다."
    if key in ("draft_press-release", "format_press-release"):
        return "기본 보도자료는 선택한 모델이 집필 지침과 출력 서식을 한 번에 적용합니다. 개인 스킬의 지침은 스킬 만들기에서 따로 편집합니다."
    if key == "weekly":
        return "제출본을 취합할 때 첫 쪽의 요약에만 적용합니다. 각 부서가 작성한 원문은 그대로 둡니다."
    if group == "작성 스킬":
        if key.startswith("format_"):
            return "이 스킬의 1차 원고에 적용할 문단 구성, 표와 표현 방식을 정합니다. 다른 스킬의 서식은 유지됩니다."
        route = "자동으로 선택되거나 직접 지정되면" if "자동 / 직접" in label else "직접 지정되면"
        return f"이 스킬이 {route} 1차 원고에 적용합니다. 문단과 표의 서식은 2차 서식 적용에서 관리합니다."
    if group == "스킬별 선택 설명":
        return "자동 선택 시 모델이 이 스킬의 용도를 판단하는 데 쓰는 설명입니다."
    if group == "모델별 추가 지침":
        return "기본 추가 지침은 스킬 집필에 적용하고 일반 대화에서는 생략합니다. 직접 수정하면 일반 대화에도 적용합니다. 2차 편집에는 보내지 않습니다. 비우면 추가 지침을 보내지 않습니다."
    return intro


def render(groups, steps, values, revision, message, status, active, focus, url):
    tabs, entries, links = [], [], []
    for step, fields in groups.items():
        title, intro = steps[step]
        tabs.append(f'''<label><input type="radio" name="step" value="{step}" {"checked" if step == active else ""}>
        <i>{icon(step)}</i><span>{title}<small>{HINTS[step]}</small></span></label>''')
        # Keep related items together even if the catalog order changes.
        ordered = sorted(fields, key=lambda k: k.startswith("intent_") or k == "memo") if step == "edit" else fields
        for k in ordered:
            label, default, limit = fields[k]
            value = values.get(k, default)
            group = _category(step, k)
            key_labels = {"web":"웹 검색","sources":"업무 자료 검색","memory":"기억 활용","writing_method":"작성 방식","search":"자료 찾기","request_tools":"추가 기능 선택"}
            base, sep, suffix = label.partition(" · ")
            label = key_labels.get(base, base) + sep + key_labels.get(suffix, suffix)
            short = label.removeprefix("자동 선택 설명 · ").replace("추가 도구 안내 · ", "도구 · ")
            short = short.split(" · ")[0] if not short.startswith("도구 · ") else short
            heading, _, detail = label.partition(" · ")
            if k.startswith("purpose_"):
                heading, detail = detail, ""
            links.append(f'''<button type="button" data-key="{k}" data-step="{step}" data-group="{group}"
                data-stage="{title}" title="{escape(label)}">{escape(short)}{icon("arrow")}</button>''')
            entries.append(f'''<article data-step="{step}" data-focus="{int(k == focus)}">
            <div class="crumb">{title}{icon("arrow")}{group}</div>
            <div class="heading"><h2>{escape(heading)}</h2><span class="detail">{escape(detail)}</span><span class="badge"></span></div>
            <p class="help">{_help(k, label, group, intro)}</p>
            <div class="bar"><b>{icon("draft")}지침 편집</b>
            <button class="compare" type="button" aria-pressed="false">{icon("compare")}기본값 비교</button>
            <button class="expand" type="button" title="크게 편집" aria-label="크게 편집">{icon("expand")}</button></div>
            <div class="texts"><textarea aria-label="{escape(label)}" id="{k}" name="{k}" maxlength="{limit}"
                placeholder="추가 지침 없음" spellcheck="false">{escape(value)}</textarea>
            <section hidden><b>기본값</b><pre>{escape(default)}</pre></section></div>
            <div class="meta"><input hidden type="checkbox" name="reset_{k}" value="1"><button class="restore-default" type="button">기본값으로 되돌리기</button>
            <span><output></output> / {limit:,}자</span></div></article>''')

    notice = f'<p role="alert" class="{"bad" if status != 200 else "notice"}">{escape(message)}</p>' if message else ""
    return f'''<!doctype html><html lang="ko"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1"><title>AI 지침 관리 · 온AI 베타</title>
    <style>{STYLE}</style><body><header><nav>
    <svg class="brand" aria-hidden="true" viewBox="0 0 32 32"><path fill="currentColor" stroke="none" d="M1 5q7-2 14 2v22q-7-4-14-2zM31 5q-7-2-14 2v22q7-4 14-2z"/>
    <path stroke="white" d="M5 11q3-.4 6 1m-6 4q3-.4 6 1m10-5q3-1.4 6-1m-6 6q3-1.4 6-1"/></svg>
    <strong>{WORDMARK}</strong><span>관리자</span><a href="{url}?starters=1">신규 가입 스킬</a><a href="/work/ops">운영 현황 {icon("arrow")}</a></nav></header>
    <main><form method="post" action="{url}" autocomplete="off">
    <input type="hidden" name="revision" value="{escape(revision)}">
    <div class="title"><h1>AI 지침 관리</h1><span id="count" aria-live="polite" data-error="{int(status != 200)}"></span>
    <div class="actions"><a href="{url}">변경 취소</a><button type="submit">{icon("save")}변경 사항 저장</button></div></div>
    {notice}
    <div class="flow" role="radiogroup" aria-label="작성 단계">{tabs[0]}<div class="chain">
    {tabs[1]}{icon("arrow")}{tabs[2]}{icon("arrow")}{tabs[3]}</div>{tabs[4]}</div>
    <p class="route">{icon("info")}<span>일반 질문은 바로 답변합니다. 스킬별 지침은 스킬 만들기에서 관리합니다. 2차 편집이 설정된 스킬만 집필 후 Gemma 4 31B를 사용합니다.</span></p>
    <div class="workspace"><aside hidden><button id="toggle" type="button" aria-expanded="false">{icon("list")}<span></span>{icon("arrow")}</button>
    <div class="browser"><label class="search">{icon("search")}<input type="search" placeholder="전체 지침 검색" aria-label="전체 지침 검색"></label>
    <div class="list">{"".join(links)}<p hidden>일치하는 지침이 없습니다.</p></div></div></aside>
    <div class="editor">{"".join(entries)}</div></div>
    <dialog aria-label="지침 크게 편집"><button class="close" type="button">닫기</button></dialog>
    <footer>저장한 지침은 모든 사용자의 다음 요청부터 적용됩니다. 외부 모델에 전달되므로 개인정보와 비밀값을 입력하지 마세요.</footer>
    </form><dialog id="restore-confirm" aria-labelledby="restore-title">
    <form method="dialog"><h2 id="restore-title">이 지침을 기본값으로 되돌릴까요?</h2>
    <p>변경 사항을 저장하면 적용됩니다.</p>
    <div class="confirm-actions"><button value="cancel" autofocus>취소</button><button value="restore">기본값으로 되돌리기</button></div></form>
    </dialog></main><script type="module">{SCRIPT}</script></body></html>'''
