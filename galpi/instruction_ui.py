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
        if key in ("select", "target_priority", "compose_auto"):
            return "선택 기준"
        return "자료와 도구"
    if step == "system":
        if key in ("wording", "dialogue"):
            return "일반 대화"
        return "모델별 추가 지침" if key in ("luna", "inkling", "solar") else "공통 지침"
    if key in ("finish", "remaining", "intent_compose"):
        return "기본 설정"
    if step == "edit":
        return "온편집" if key.startswith("intent_") or key == "memo" else "수정 기준"
    return "기타 작성 방식"


def _help(key, group, intro):
    if key == "base":
        return "일반 대화와 스킬 집필, 2차 편집에 공통으로 전달합니다. 각 스킬의 내용과 서식은 해당 탭에서 수정하세요."
    if key == "citation":
        return "일반 자동 대화에서는 인용할 근거가 있을 때 전달합니다. 2차 편집에서는 공통 기본 지침과 함께 전달합니다."
    if key == "wording":
        return "일반 자동 대화와 스킬 선택에 첫 질문부터 적용합니다. 스킬 집필·편집에는 보내지 않습니다. 비우면 적용하지 않습니다."
    if key == "dialogue":
        return "이전 답변이 포함된 일반 대화에서 선택과 정정을 해석하는 공통 기준입니다. 첫 질문과 스킬 집필·편집에는 보내지 않습니다. 비우면 적용하지 않습니다."
    if key == "weekly":
        return "제출본을 취합할 때 첫 쪽의 요약에만 적용합니다. 각 부서가 작성한 원문은 그대로 둡니다."
    if group == "모델별 추가 지침":
        return "일반 자동 대화에서는 기본 문구를 생략하며, 변경한 문구는 적용합니다. 보도자료 집필과 2차 편집에는 보내지 않습니다. 비우면 생략합니다."
    if key in ("finish", "format_public-report", "draft_public-report"):
        return "스킬 없이 공공보고서 서식을 지정한 경우에만 적용합니다. 마켓 보고서는 상단의 보고서 탭에서 수정하세요."
    return intro


SKILL_HINTS = {
    "purpose": "자동 선택 후보에 표시할 용도입니다. 직접 지정할 때는 스킬 선택을 건너뜁니다.",
    "content": "사용자가 고른 모델이 요청과 허용된 자료를 바탕으로 작성할 때 적용합니다.",
    "editing": "Gemma 4 31B에 사용자 요청과 1차 원고를 전달합니다. 이전 대화와 원자료는 다시 보내지 않습니다.",
    "shape": "편집 원칙과 함께 2차 편집에 적용합니다. 온편집의 실제 글꼴·쪽 배치는 변환 설정을 따릅니다.",
}


def _scopes(skills, scope, url):
    names = {"": "공통·도구", **{key: item["title"] for key, item in skills.items()}}
    return "".join(f'<a href="{url + ("?skill=" + k if k else "")}" '
                   f'aria-current="{"page" if k == scope else "false"}">{escape(label)}</a>'
                   for k, label in names.items())


def _shared_preview(shared, common, url):
    rows = []
    for step, fields in shared.items():
        for k, (label, default, _) in fields.items():
            if step == "system" or k in ("select", "revision_guide", "attachment", "request", "search"):
                rows.append(f'<details data-shared="{k}"><summary>{escape(label)}</summary>'
                            f'<pre>{escape(common.get(k, default))}</pre>'
                            f'<a href="{url}?step={step}&amp;item={k}">공통 지침 편집 ↗</a></details>')
    return '<h3>관련 공통 지침 · 요청에 따라 적용</h3>' + "".join(rows)


def _routes(skills, live, url):
    def row(label, nodes, target):
        path = icon("arrow").join(f'<span>{escape(node)}</span>' for node in nodes)
        return (f'<a href="{url}?{target}"><b>{escape(label)}</b><div>{path}</div>'
                f'<small>지침 보기 {icon("arrow")}</small></a>')

    rows = [row("일반 대화", ["의도분석", "바로 답변"], "step=system&amp;item=wording"),
            row("자료·도구 활용", ["의도분석", "허용된 도구 실행", "같은 모델로 답변"], "step=first&amp;item=request")]
    for key, item in skills.items():
        mode = live.get(key)
        nodes = ["1차 집필", "Gemma 4 편집", "최종 문서"] if mode == "two" else ["집필·서식 동시 적용", "최종 문서"]
        rows.append(row(item["title"], nodes if mode else ["공개본 확인 필요"], "skill=" + key))
    rows.extend([row("부분 수정", ["기존 문서", "지정 범위 수정"], "step=edit&amp;item=revision_guide"),
                 row("온편집", ["선택 영역·작업본", "답변 또는 수정안"], "step=edit&amp;item=intent_edit")])
    return f'''<dialog id="routes" aria-labelledby="routes-title">
    <div class="dialog-head"><h2 id="routes-title">전체 답변 처리 흐름</h2><button data-dismiss>닫기</button></div>
    <p>저장된 설정 기준입니다. 각 행을 누르면 해당 지침을 관리할 수 있습니다.</p>
    <div class="entry-point"><a href="{url}?step=system">{icon("system")}공통·모델별 지침</a>
    <p>자동 모드에서는 의도분석으로 답변하거나 스킬을 고릅니다.<br>스킬을 직접 지정하면 선택 절차를 건너뜁니다.</p></div>
    <div class="paths">{"".join(rows)}</div>
    <p>집필은 사용자가 고른 모델이 담당합니다. 2차 편집은 공통 지침과 요청 원문, 최초 원고, 편집 원칙과 서식만 사용합니다.</p>
    <p>개인 스킬은 스킬 만들기에서 관리합니다. 자료 접근 권한과 도구 실행 조건은 지침을 수정해도 바뀌지 않습니다.</p>
    </dialog>'''


def render(groups, steps, values, revision, message, status, active, focus, url, skills, skill, shared, common, locked, connected, live):
    tabs, entries, links = {}, [], []
    scope = skill["key"] if skill else ""
    action = url + ("?skill=" + scope if skill else "")
    delivery = values.get("delivery", "single" if skill and skill["singlePass"] else "two")
    single = delivery == "single"
    title_text = escape(skill["title"]) if skill else "공통·도구"
    impact = ("이 공개본을 등록한 회원에게 적용됩니다. 신규 가입 스킬로 지정된 경우 새 회원에게도 적용됩니다. 개인 사본과 등록 해제·자동 선택 설정은 유지됩니다."
              if skill else "저장한 공통 설정은 모든 사용자의 다음 요청부터 적용됩니다. 공개 스킬의 본문은 바뀌지 않습니다.")
    captions = dict(HINTS)
    structure = ""
    if skill:
        mode_names = {"single": "1차 집필로 완성", "two": "집필 후 2차 편집"}
        options = "".join(f'<option value="{k}" {"selected" if k == delivery else ""}>{label}</option>'
                          for k, label in mode_names.items())
        structure = (f'<label class="structure">작성 방식<select name="delivery" {"disabled" if locked else ""}>'
                     + options + '</select></label>')
        if not connected:
            structure += '<small class="missing">편집 모델 미연결</small>'
        captions.update(first="자동 선택 설명", draft="선택 모델 · 완성" if single else "선택 모델 · 초안", layout="Gemma 4 31B")
    for step, fields in groups.items():
        title, intro = steps[step]
        tabs[step] = f'''<label data-node="{step}"><input type="radio" name="step" value="{step}" {"checked" if step == active else ""}>
        <i>{icon(step)}</i><span>{title}<small>{captions[step]}</small></span></label>'''
        # Keep related items together even if the catalog order changes.
        ordered = sorted(fields, key=lambda k: k.startswith("intent_") or k == "memo") if step == "edit" else fields
        for k in ordered:
            label, default, limit = fields[k]
            value = values.get(k, default)
            group = title_text if skill else _category(step, k)
            help_text = SKILL_HINTS[k] if skill else _help(k, group, intro)
            if single and k == "shape":
                help_text = "서식도 집필 모델에 함께 전달합니다. 별도 편집 모델은 호출하지 않습니다."
            if k == "content" and scope == "speaking-notes":
                help_text += " 발언 시간이 명확하고 글자 수 지정이 없으면 분당 250~275자를 안내합니다."
            key_labels = {"web":"웹 검색","sources":"업무 자료 검색","memory":"기억 활용","writing_method":"작성 방식","search":"자료 찾기","request_tools":"추가 기능 선택"}
            base, sep, suffix = label.partition(" · ")
            label = key_labels.get(base, base) + sep + key_labels.get(suffix, suffix)
            short = label.removeprefix("자동 선택 설명 · ").replace("추가 도구 안내 · ", "도구 · ")
            short = short.split(" · ")[0] if not short.startswith("도구 · ") else short
            if k.startswith(("format_", "draft_")):
                short = "공공보고서 서식" if step == "layout" else "공공보고서 집필"
            heading, _, detail = label.partition(" · ")
            links.append(f'''<button type="button" data-key="{k}" data-step="{step}" data-group="{group}"
                data-stage="{title}" title="{escape(label)}">{escape(short)}{icon("arrow")}</button>''')
            entries.append(f'''<article data-step="{step}" data-focus="{int(k == focus)}">
            <div class="crumb">{title}{icon("arrow")}{group}</div>
            <div class="heading"><h2>{escape(heading)}</h2><span class="detail">{escape(detail)}</span><span class="badge"></span></div>
            <p class="help">{escape(help_text)}</p>
            <div class="bar"><b>{icon("draft")}지침 편집</b>
            <button class="compare" type="button" aria-pressed="false">{icon("compare")}기본값 비교</button>
            <button class="expand" type="button" title="크게 편집" aria-label="크게 편집">{icon("expand")}</button></div>
            <div class="texts"><textarea aria-label="{escape(label)}" id="{k}" name="{k}" maxlength="{limit}"
                {"readonly" if locked else ""} placeholder="추가 지침 없음" spellcheck="false">{escape(value)}</textarea>
            <section hidden><b>기본값</b><pre>{escape(default)}</pre></section></div>
            <div class="meta"><input hidden type="checkbox" name="reset_{k}" value="1"><button class="restore-default" type="button">기본값으로 되돌리기</button>
            <span><output></output> / {limit:,}자</span></div></article>''')

    path = icon("arrow").join(tabs[key] for key in ("first", "draft", "layout") if key in tabs)
    if skill:
        path = (f'<a href="{url}?step=system">{icon("system")}공통 지침</a>' + icon("arrow") + path
                + icon("arrow") + '<b class="result">최종 문서</b>')
    route = ("일반 질문은 의도분석에서 바로 답합니다. 도구가 필요하면 같은 모델이 이어서 답합니다. "
             "2차 편집은 해당 방식으로 설정된 문서에만 적용합니다.") if not skill else ""
    extra = _shared_preview(shared, common, url) if skill else ""
    version = f'<span class="version">기준 {skill["version"]}판</span>' if skill else ""
    if skill and not locked:
        version += '<span class="live">공개본</span>'
    mode = ('<div class="mode" role="group" aria-label="선택 방식 미리보기"><small>미리보기</small>'
            '<button type="button" data-mode="auto" aria-pressed="true" title="자동 선택 흐름 미리보기">자동 선택</button>'
            '<button type="button" data-mode="direct" aria-pressed="false" title="직접 지정 흐름 미리보기">직접 지정</button></div>') if skill else ""
    notice = f'<p role="alert" class="{"bad" if status != 200 else "notice"}">{escape(message)}</p>' if message else ""
    return f'''<!doctype html><html lang="ko"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1"><title>AI 지침 관리 · 온AI 베타</title>
    <style>{STYLE}</style><body><header><nav>
    <svg class="brand" aria-hidden="true" viewBox="0 0 32 32"><path fill="currentColor" stroke="none" d="M1 5q7-2 14 2v22q-7-4-14-2zM31 5q-7-2-14 2v22q7-4 14-2z"/>
    <path stroke="white" d="M5 11q3-.4 6 1m-6 4q3-.4 6 1m10-5q3-1.4 6-1m-6 6q3-1.4 6-1"/></svg>
    <strong>{WORDMARK}</strong><span>관리자</span><a href="{url}?starters=1">신규 가입 스킬</a><a href="/work/ops">운영 현황 {icon("arrow")}</a></nav></header>
    <main><form method="post" action="{action}" autocomplete="off" data-scope="{scope}" data-locked="{int(locked)}">
    <input type="hidden" name="revision" value="{escape(revision)}">
    <div class="title"><h1>AI 지침 관리</h1><button id="paths" type="button">{icon("layout")}전체 흐름</button><span id="count" aria-live="polite" data-error="{int(status != 200)}"></span>
    <div class="actions"><a href="{action}">변경 취소</a><button type="submit" disabled>{icon("save")}변경 사항 저장</button></div></div>
    {notice}
    <div class="scopes">{_scopes(skills, scope, url)}
    <button type="button" id="review">{icon("list")}지침 모아보기</button></div>
    <div class="map"><div class="map-head"><b>{title_text} 처리 흐름</b>{version}{mode}{structure}</div>
    <div class="flow" role="radiogroup" aria-label="작성 단계">{tabs.get("system","")}<div class="chain">{path}</div>{tabs.get("edit","")}</div>
    <p class="route">{icon("info")}<span>{route}</span>
    {f'<a href="{url}?step=edit&amp;item=revision_guide">부분 수정 지침 ↗</a>' if skill else ""}</p></div>
    <div class="workspace"><aside hidden><button id="toggle" type="button" aria-expanded="false">{icon("list")}<span></span>{icon("arrow")}</button>
    <div class="browser"><label class="search">{icon("search")}<input type="search" placeholder="제목·지침 본문 검색" aria-label="제목·지침 본문 검색"></label>
    <div class="list">{"".join(links)}<p hidden>일치하는 지침이 없습니다.</p></div></div></aside>
    <div class="editor">{"".join(entries)}</div></div>
    <dialog aria-label="지침 크게 편집"><button class="close" type="button">닫기</button></dialog>
    <footer>{impact} 개인정보와 비밀값을 입력하지 마세요.</footer>
    </form><dialog id="restore-confirm" aria-labelledby="restore-title">
    <form method="dialog"><h2 id="restore-title">이 지침을 기본값으로 되돌릴까요?</h2>
    <p>변경 사항을 저장하면 적용됩니다.</p>
    <div class="confirm-actions"><button value="cancel" autofocus>취소</button><button value="restore">기본값으로 되돌리기</button></div></form>
    </dialog>
    {_routes(skills, live, url)}
    <dialog id="overview" aria-labelledby="overview-title">
    <div class="dialog-head"><h2 id="overview-title">{title_text} 지침 모아보기</h2>
    <button type="button" data-dismiss>닫기</button></div>
    <p>현재 입력 기준입니다. 단계별 지침을 펼쳐 보거나 편집할 항목으로 이동하세요.</p>
    <div id="all-text"></div>{extra}
    </dialog>
    <dialog id="publish" aria-labelledby="publish-title">
    <h2 id="publish-title">{title_text} 변경 사항 확인</h2><p>{impact}</p>
    <div id="changes"></div>
    <div class="confirm-actions"><button data-dismiss autofocus>계속 편집</button>
    <button id="commit">{"공개본 저장" if skill else "설정 저장"}</button></div></dialog></main><script type="module">{SCRIPT}</script></body></html>'''
