"""Operations page for initial market registrations, under the instruction admin ACL."""
import asyncio
from html import escape
from urllib.parse import parse_qs

from fastapi import HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse

from .instruction_ui import STYLE
from .writing.starters import selection


async def handle(req, store, url):
    action = url + "?starters=1"
    if req.method == "POST":
        if req.headers.get("content-type", "").partition(";")[0] != "application/x-www-form-urlencoded":
            raise HTTPException(415)
        body = bytearray()
        async for part in req.stream():
            if len(body)+len(part) > 100000:
                raise HTTPException(413)
            body.extend(part)
        try:
            form = parse_qs(body.decode(), strict_parsing=True, keep_blank_values=True)
            revision, = form.pop("revision", [])
            if set(form) - {"pick"}:
                raise ValueError()
        except ValueError:
            raise HTTPException(400) from None
        await asyncio.to_thread(selection, store, revision, form.get("pick", []))
        return RedirectResponse(action + "&saved=1", status_code=303)
    if req.method != "GET":
        raise HTTPException(405)
    token, picks, options = await asyncio.to_thread(selection, store)
    cards = []
    for key, (pin, title, author) in options.items():
        checked = "checked" if picks.get(key) == pin else ""
        note = " · 새 버전" if key in picks and not checked else ""
        cards.append(f'<label><input type="checkbox" name="pick" value="{escape(key)}" {checked}>'
                     f'<b>{escape(title)}</b>  {escape(author)} · {escape(pin[:10])}{note}</label>')
    message = "저장했습니다." if req.query_params.get("saved") else ""
    return HTMLResponse(f"""<!doctype html><html lang="ko"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1"><title>신규 가입 스킬</title>
    <style>{STYLE}</style><body><main class="signup-skills">
    <a href="{url}">← AI 지침 관리</a><h1>신규 가입 스킬</h1>
    <p>새 회원의 내 도구에 등록할 스킬을 선택하세요. 기존 회원의 설정은 유지됩니다.</p>
    <p>첨부자료와 연결된 자료원이 없는 전체 공개 스킬만 표시합니다.
    AI 지침 관리에서 서비스 공개본을 수정하면 선택한 판본도 함께 갱신됩니다. 다른 작성자의 스킬은 새 판본이 공개되면 다시 선택하세요.</p>
    <form method="post" action="{action}"><input type="hidden" name="revision" value="{token}">
    {''.join(cards) or '등록 가능한 스킬이 없습니다.'}
    <button>선택 저장</button> <span role="status">{message}</span></form></main></body></html>""")
