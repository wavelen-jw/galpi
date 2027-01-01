"""Operator-led cutover. No scripts, model assistance or public resources required."""
import asyncio
import base64
import hashlib
import json
import logging
import os
import time
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path
from urllib.parse import parse_qsl

from starlette.exceptions import HTTPException
from starlette.responses import HTMLResponse, PlainTextResponse, RedirectResponse

from . import __version__, ops_layout, ops_log, web_access
from .backend.store import uid as revision
from .closed_models import SETTING, state

URL = "/work/ops/closed"
STEPS = ("설치 점검", "로그인과 가입", "내부 AI", "자료원과 도구", "개통 확인")
CHECKS = {
    1: ("서버와 사용자 PC에서 외부 인터넷 차단을 확인했습니다.", "이전 자료 백업과 복원 또는 신규 설치의 초기 백업을 확인했습니다."),
    2: ("일반 회원과 관리자의 로그인 및 권한을 구분해 확인했습니다.",),
    3: (),
    4: ("승인한 자료원만 연결했으며 다른 기관과 권한이 분리됨을 확인했습니다. 사용하지 않는 자료원은 껐습니다.",),
    5: ("한글 문서를 저장하고 다시 열어 본문과 판본을 대조했습니다.",
        "서비스 재시작 후 설정과 기존 자료를 확인했습니다.",
        "AI 사용 범위와 공동편집 등 개통할 기능을 일반 회원 화면에서 확인했습니다."),
}
EVENTS = {"confirm":"점검 확인", "enable":"내부 AI 적용", "disable":"문서 전용으로 전환",
          "pause":"신규 가입 중지", "resume":"가입 정책 복원", "probe":"연결 시험 성공", "failed":"연결 시험 실패"}
STYLE = ops_log.STYLE + """
.console main{max-width:1080px}.head p{margin:0}.head h1{margin:3px 0}
.steps{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:6px;margin:22px 0}
.steps a{display:flex;align-items:center;gap:8px;background:var(--card);font-size:14px;padding:12px 9px;border-radius:10px}
.steps b{flex:none;display:grid;place-items:center;border-radius:50%;width:23px;height:23px;background:var(--tint);color:var(--accent)}
.steps .done b{color:var(--ok)}.steps a[aria-current] b{background:var(--card)}
.console .sheet{padding:clamp(16px,3vw,32px)}.sheet h2{font-size:22px;margin:0 0 6px}
.sheet h3{margin:20px 0 4px;font-size:16px}.sheet p{max-width:62em}
.fact{display:flex;flex-wrap:wrap;gap:7px;align-items:center;justify-content:space-between;padding:13px 0;border-bottom:1px solid var(--line)}
.fact span{color:var(--sub)}.fact form{margin:0}.sheet form{margin-bottom:0}
.actions{display:flex;align-items:center;flex-wrap:wrap;gap:9px}.console a.action,.console button.secondary{color:var(--accent);background:var(--card);padding:7px 12px;border:1px solid var(--line);border-radius:8px;font-weight:550}
.console .notice{padding:12px 16px;background:var(--tint);color:var(--text);border-radius:10px;margin:13px 0}
.console .confirm{display:block;padding-top:18px}.confirm label{display:flex;gap:9px;margin:10px 0;align-items:baseline}
.confirm input{width:16px;height:16px;accent-color:var(--accent);flex:none}
.bottom{display:flex;gap:10px;justify-content:space-between;align-items:center;margin-top:22px}
.console button{font-weight:600}.console .warning{color:var(--bad);border:1px solid currentColor;background:var(--card)}
.console .quiet{color:var(--sub);font-size:13px}.stamp{font-variant-numeric:tabular-nums}
@media(max-width:980px){.steps a{flex-direction:column;text-align:center;font-size:12px;padding:9px 2px}.steps{gap:3px}.head h1{font-size:22px}}
@media print{.console aside,.steps,form,.action{display:none!important}body.console{display:block}}
"""
HASH = base64.b64encode(hashlib.sha256(STYLE.encode()).digest()).decode()
CSP = f"default-src 'none'; style-src 'sha256-{HASH}'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"


def stamp(t):
    return datetime.fromtimestamp(t, timezone(timedelta(hours=9))).strftime("%Y.%m.%d %H:%M")


def login_mode(site):
    if site.institution:
        return "기관 통합 로그인"
    return {"screen":"화면에서 비밀번호 발급", "smtp":"기관 메일로 비밀번호 발급",
            "smtp-otp":"기관 메일 인증과 아이디 가입"}[os.getenv("GALPI_ACCOUNT_DELIVERY", "screen")]


def install_id(site):
    config = site.connectors.configuration
    # Invalidate confirmations and pending tests after an installation change.
    parts = [__version__,site.config.host,site.config.editor,site.work.state.onedit.release,
             login_mode(site),bool(site.team_link),sorted(config.routes),sorted(config.admin_profiles),
             [(m.id,m.name,m.destination) for m in site.models.profiles]]
    return hashlib.sha256(json.dumps(parts,ensure_ascii=False).encode()).hexdigest()


def current(db, site):
    data = state(db)
    if data.get("install") != install_id(site):
        data.update(done=[],tests={},install=install_id(site))
    return data


def valid(test, actor, key, now):
    return (test and test["actor"] == actor and test["key"] == key
            and 0 <= now - test["time"] < 600)


def active_name(site, data):
    return next((m.name for m in site.models.profiles if data["active"].get(m.id) == m.destination),
                "문서 전용")


def snapshot(site):
    with site.db() as db:
        return current(db, site)


def save(site, actor, name, before, data, action, step, slot):
    now = int(time.time())
    with site.db() as db:
        db.execute("BEGIN IMMEDIATE")
        if web_access.identify(db, name) != actor or not site.ops.admin(actor):
            raise HTTPException(403)
        row = db.execute("SELECT value FROM settings WHERE name=?", (SETTING,)).fetchone()
        if (json.loads(row[0])["revision"] if row else "") != before:
            return False
        data["revision"] = revision()
        data["history"] = [dict(time=now, actor=actor, action=action, step=step, slot=slot),
                           *data["history"][:49]]
        value = json.dumps(data)
        if row:
            return db.execute("UPDATE settings SET value=? WHERE name=? AND value=?",
                              (value, SETTING, row[0])).rowcount == 1
        return db.execute("INSERT INTO settings(name,value) VALUES(?,?) ON CONFLICT(name) DO NOTHING",
                          (SETTING,value)).rowcount == 1


def make_form(data, step, button, action="confirm", slot="", *, checks=(), css=""):
    fields = dict(revision=data["revision"], install=data["install"], step=step, action=action, slot=slot)
    hidden = "".join(f'<input type="hidden" name="{k}" value="{v}">' for k,v in fields.items())
    labels = "".join(f'<label><input type="checkbox" name="check{i}" required value="yes">{s}</label>'
                     for i,s in enumerate(checks))
    submit = f'<button class="{css}" type="submit">{button}</button>'
    if action == "confirm":
        back = f'<a href="?step={step-1}">← 이전 단계</a>' if step > 1 else "<span></span>"
        submit = f'<div class="bottom">{back}{submit}</div>'
    return f'<form action="{URL}" method="post" class="{action}">{hidden}{labels}{submit}</form>'


def fact(title, value):
    return f'<div class="fact"><span>{title}</span><b>{escape(str(value))}</b></div>'


def step_html(site, actor, data, step):
    form = lambda *a, **kw: make_form(data, step, *a, **kw)
    name = escape(active_name(site,data))
    if step == 1:
        block = """<h2>설치 상태를 확인하세요</h2><p>이 화면은 인터넷과 AI 없이 작동합니다. 아래는 현재 서버가 읽은 값입니다.
        방화벽과 백업은 설치 담당자가 별도로 확인해 주세요.</p>"""
        block += fact("온AI 베타", __version__) + fact("업무 데이터", "PostgreSQL 조회 성공")
        block += fact("외부 AI 키와 공개 자료원", "폐쇄망 시작 검사 통과")
        editor = site.ops.build.partition("/onedit-")[2].split("/")[0]
        block += fact("온편집", editor or "판본 확인 필요") + fact("공동편집", "서버 설정 있음" if site.team_link else "미설정")
        block += '<p class="notice">문서 편집은 실제 브라우저에서 마지막 단계에 점검합니다. 서버 설정만으로 네트워크 차단 여부를 판정하지 않습니다.</p>'
    elif step == 2:
        block = '<h2>누가 가입할 수 있나요?</h2><p>현재 로그인 방식을 확인하고, 전환 기간 중 신규 가입을 받을지 정하세요.</p>'
        block += fact("인증 방식", login_mode(site))
        if site.institution:
            block += '<p class="notice">기관 인증 서버와 사전에 연결된 계정만 사용합니다. 계정 매핑 변경은 설치 담당자에게 요청하세요.</p>'
        else:
            signup = data["signup"]
            block += fact("신규 가입", "기존 가입 조건 적용" if signup else "일시 중지")
            block += form("신규 가입 일시 중지" if signup else "기존 가입 조건으로 재개",
                          "pause" if signup else "resume", css="secondary")
            block += '<p class="quiet">변경 즉시 이 서버 전체에 적용됩니다. 기존 로그인과 복구, 회원별 권한은 유지됩니다.</p>'
            if site.accounts.otp:
                block += '<p>회원 관리 권한이 있는 계정은 프로필의 회원 관리에서 가입코드, 허용 도메인과 회원별 모델 권한을 관리합니다.</p>'
            else:
                block += '<p>가입코드는 설치 담당자가 별도 전달합니다. 메일 인증 없이 회원 관리 권한을 부여하지 않습니다.</p>'
    elif step == 3:
        block = f"""<h2>AI 없이도 개통할 수 있습니다</h2><p>문서 전용에서는 문서함과 한글 편집, 기존 대화 열람을 사용할 수 있습니다.</p>
        <div class="fact"><span>현재 운영 방식</span><b>{name}</b></div>"""
        if data["active"]:
            block += form("AI 사용 중지 · 문서 전용으로 전환", "disable", css="warning")
        if len(site.models.profiles) == 1:
            block += '<p class="notice">등록된 내부 모델이 없습니다. 문서 전용으로 계속하거나 설치 담당자에게 내부 모델 연결 등록을 요청하세요.</p>'
        else:
            block += """<h3>승인된 내부 모델</h3><p>연결 시험은 고정된 시험 문장만 보내 응답 완료와 모델 이름을 검사합니다.
            시험 후 10분 안에 적용하세요. 적용하면 서버 전체의 기본 모델이 교체됩니다. 기존 회원별 제한은 유지됩니다.</p>"""
            for m in site.models.profiles:
                if m.id == "offline":
                    continue
                tested = valid(data["tests"].get(m.id),actor,m.destination,int(time.time()))
                label = "사용 중" if data["active"].get(m.id)==m.destination else "대기"
                controls = form("연결 시험", "probe", m.id, css="secondary")
                if tested:
                    controls += "<em>시험 통과</em>" + form("이 모델 적용", "enable", m.id)
                block += f'<div class="fact"><div><b>{escape(m.name)}</b><small>후보 {m.id[-1]} · {label}</small></div><div class="actions">{controls}</div></div>'
            block += """<p class="quiet">변경한 뒤 사용자는 화면을 새로고침해 주세요. 새 요청부터 적용되며 진행 중인 요청은 별도로 확인하세요.
            외부 검색과 외부 모델의 2차 편집은 사용하지 않습니다.</p>"""
    elif step == 4:
        cfg = site.connectors.configuration
        block = '<h2>필요한 자료원만 연결하세요</h2><p>설치자가 허용한 경로 안에서 기관별 인증서와 연결을 관리합니다. 변경 후 연결 시험을 거쳐 명시적으로 적용하세요.</p>'
        block += fact("설치자가 승인한 연결 후보", f"{len(cfg.admin_profiles)}개") + fact("공개 자료원 자동 연결", "꺼짐")
        block += """<p>연결할 자료원이 없다면 그대로 진행하세요. 연결 시험과 감사 기록은 커넥터 관리 권한이 있는 계정으로 확인합니다.</p>
        <div class="actions"><a class="action" target="_blank" rel="noopener" href="/work/ops/connectors">커넥터와 인증서 ↗</a>
        <a class="action" target="_blank" rel="noopener" href="/work/ops/connectors#market">업무도구 마켓 ↗</a>
        <a class="action" target="_blank" rel="noopener" href="/work/ops/instructions">AI 지침 관리 ↗</a></div>"""
    else:
        completed = 5 in data["done"]
        block = '<h2>개통 점검을 마쳤습니다</h2>' if completed else '<h2>일반 회원 화면에서 마지막으로 확인하세요</h2>'
        block += fact("로그인", login_mode(site)) + fact("운영 방식",active_name(site,data))
        block += fact("신규 가입", "기관에서 관리" if site.institution else "기존 가입 조건 적용" if data["signup"] else "중지")
        block += '<p class="notice">점검 완료는 관리자 확인 기록입니다. 운영 주소 전환과 방화벽 변경은 설치 담당자가 진행합니다.</p>'
        if completed:
            return block + '<div class="actions"><a class="action" href="?download=report">점검 결과 내려받기</a><a href="/">서비스 열기 →</a></div>'
    if step > len(data["done"]) + 1:
        return block + f'<p><a href="?step={len(data["done"])+1}">앞 단계부터 확인해 주세요 →</a></p>'
    button = "저장하고 다음 단계 →"
    if step == 3:
        button = "문서 전용으로 계속 →" if not data["active"] else "현재 모델로 계속 →"
    elif step == 5:
        button = "개통 점검 완료"
    return block + form(button, checks=CHECKS[step])


def page(site, actor, data, step, message="", status=200):
    steps = "".join(f'<a href="?step={n}"' + (' aria-current="step"' if n==step else '')
                    + (' class="done"' if n in data["done"] else '') + f'><b>{"✓" if n in data["done"] else n}</b>{title}</a>'
                    for n,title in enumerate(STEPS,1))
    history = "".join(f'<div class="fact"><span>{stamp(r["time"])} · {r["step"]}단계</span>'
                      f'<b>{EVENTS[r["action"]]} {escape(r["slot"])}</b></div>' for r in data["history"][:10])
    alert = f'<div class="notice" role="alert">{escape(message)}</div>' if message else ''
    html = f"""<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <title>폐쇄망 설정 마법사 · 온AI 베타</title><style>{STYLE}</style><body class="console">{ops_layout.sidebar("closed")}
    <main><header class="head"><div><p>관리자 설정</p><h1>폐쇄망 설정 마법사</h1></div>
    <div><a href="?download=manual">이전 절차서 내려받기 ↓</a><small>설치·복원·장애 대응</small></div></header>
    <div class="pair"><b>{len(data["done"])} / 5단계 완료</b><span>현재 운영 방식 · {escape(active_name(site,data))}</span></div>
    <progress value="{len(data["done"])}" max="5" aria-label="설정 진행률"></progress>
    <nav class="steps" aria-label="설정 단계">{steps}</nav>{alert}
    <article class="sheet">{step_html(site,actor,data,step)}</article>
    <details><summary>설정 기록과 문제 해결</summary>
    <p>설정이 보이지 않으면 관리자 권한을 확인하세요. 연결 시험에 실패하면 내부 게이트웨이와 모델 이름을 확인하고 다시 시험하세요.
    문서를 열지 못하면 편집기 주소, 인증서, 글꼴을 설치 담당자와 확인하세요.</p>{history or "아직 저장된 설정이 없습니다."}</details>
    <footer>각 단계의 설정은 서버에 저장됩니다. 창을 닫아도 확인하지 않은 단계부터 이어서 진행합니다.</footer></main></body></html>"""
    return HTMLResponse(html,status_code=status)


def download(site, data, which):
    if which == "manual":
        body = (Path(__file__).resolve().parents[1]/"docs"/"CLOSED-MIGRATION.md").read_text(encoding="utf-8")
        filename = "galpi-closed-migration.md"
    elif which == "report":
        lines = ["온AI 베타 폐쇄망 개통 점검 기록", f"출력 시각  {stamp(time.time())} KST", f"온AI 베타  {__version__}",
                 "인증  "+login_mode(site), "운영 방식  "+active_name(site,data),
                 "신규 가입  "+("기관에서 관리" if site.institution else "기존 가입 조건" if data["signup"] else "중지"),
                 "", "관리자 확인 항목"]
        for n, title in enumerate(STEPS,1):
            mark = "[확인]" if n in data["done"] else "[미확인]"
            lines += [f"{mark} {title}"] + ["    "+s for s in CHECKS[n]]
        lines += ["", "최근 설정 기록 (최대 50건)"]
        lines.extend(f'{stamp(r["time"])}  {EVENTS[r["action"]]}  {r["slot"]}  {r["step"]}단계'
                     for r in data["history"])
        body = "\n".join(lines)
        filename = "galpi-closed-check.txt"
    else:
        raise HTTPException(400)
    return PlainTextResponse(body,headers={"Content-Disposition":f'attachment; filename="{filename}"'})


async def payload(req):
    if req.headers.get("content-type","").partition(";")[0] != "application/x-www-form-urlencoded":
        raise HTTPException(415)
    body = bytearray()
    async for part in req.stream():
        if len(body)+len(part) > 1536:
            raise HTTPException(413)
        body.extend(part)
    try:
        pairs = parse_qsl(body.decode(), strict_parsing=True, keep_blank_values=True, max_num_fields=10)
        fields = dict(pairs)
        step = int(fields["step"])
        action = fields["action"]
        expected = {"revision","install","action","step","slot"}
        if action == "confirm":
            for i,_ in enumerate(CHECKS[step]):
                if fields[f"check{i}"] != "yes":
                    raise ValueError
                expected.add(f"check{i}")
        if (len(fields) != len(pairs) or fields.keys() != expected
                or step not in CHECKS or action not in EVENTS or action == "failed"):
            raise ValueError
    except (ValueError,KeyError):
        raise HTTPException(400) from None
    return step,action,fields


async def handle(req, site, actor, name):
    if not site.models.closed:
        raise HTTPException(404)
    data = await asyncio.to_thread(snapshot, site)
    if req.method == "GET":
        if "download" in req.query_params:
            return await asyncio.to_thread(download, site, data, req.query_params["download"])
        raw = req.query_params.get("step",str(min(5,len(data["done"])+1)))
        if raw not in ("1","2","3","4","5"):
            raise HTTPException(400)
        return page(site, actor, data, int(raw))
    if req.method != "POST":
        raise HTTPException(405)
    step, action, fields = await payload(req)
    before,slot = fields["revision"],fields["slot"]
    async def stale():
        active = await asyncio.to_thread(snapshot,site)
        return page(site,actor,active,step,"설정이 변경됐습니다. 최신 값을 확인한 뒤 다시 진행하세요.",409)
    if before != data["revision"] or fields["install"] != data["install"]:
        return await stale()
    if slot and action not in ("probe","enable"):
        raise HTTPException(400)
    target = step
    if action == "confirm":
        if step > len(data["done"])+1:
            raise HTTPException(409)
        if step not in data["done"]:
            data["done"].append(step)
        target = min(step+1,5)
    elif action in ("pause","resume") and step == 2 and not site.institution:
        data["signup"] = action == "resume"
    elif step == 3 and action == "disable":
        data.update(active={},tests={})
    elif step == 3 and action in ("probe","enable") and slot != "offline" and slot in site.models.allowed:
        provider = site.models.allowed[slot]
        if action == "probe":
            data["tests"].pop(slot,None)
            try:
                await provider.probe()
            except Exception as exc:
                # Never return a provider message (may include an address or secret).
                logging.getLogger(__name__).warning("closed_probe_failed %s %s", slot, type(exc).__name__)
                action = "failed"
            else:
                data["tests"][slot] = dict(time=int(time.time()),actor=actor,key=provider.key)
        elif valid(data["tests"].get(slot),actor,provider.key,int(time.time())):
            data.update(active={slot:provider.key},tests={})
        else:
            return page(site,actor,data,step,"직접 연결 시험을 통과한 뒤 10분 안에 적용하세요.",409)
    else:
        raise HTTPException(400)
    if action in ("pause","resume","disable","enable"):
        data["done"] = [s for s in data["done"] if s < step]
    if not await asyncio.to_thread(save,site,actor,name,before,data,action,step,slot):
        return await stale()
    if action == "failed":
        return page(site,actor,data,step,"연결 시험에 실패했습니다. 기존 운영 방식은 유지됩니다. 내부 게이트웨이와 모델 이름, 응답 형식을 확인하세요.",422)
    return RedirectResponse(f"{URL}?step={target}",status_code=303)
