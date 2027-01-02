"""Single-use, server-provisioned test access. No caller-selected identity."""
import re
import secrets
import time

from starlette.exceptions import HTTPException
from starlette.responses import HTMLResponse, Response

from . import account_routes, web_access

PATH = "/work/test-entry"
DAY = 86400


def issue(db):
    """Operator only. Keep only the digest and absolute expiry on the server."""
    code = secrets.token_urlsafe(32)
    end = int(time.time()) + DAY
    db.execute("INSERT INTO settings(name,value) VALUES(?,?)",
               (web_access.key("test-entry", code), str(end)))
    return code, end


def redeem(accounts, data, current):
    if not isinstance(data, dict) or set(data) != {"code"} or not isinstance(data["code"], str):
        raise HTTPException(400)
    code = data["code"]
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", code):
        raise HTTPException(403)
    with accounts.db() as db:
        db.execute("BEGIN IMMEDIATE")
        if current and web_access.identify(db, current):
            raise HTTPException(409)
        key = web_access.key("test-entry", code)
        row = db.execute("SELECT value FROM settings WHERE name=?", (key,)).fetchone()
        now = int(time.time())
        if not row or not row[0].isdecimal() or not now < int(row[0]) <= now + DAY:
            raise HTTPException(403)
        if db.execute("DELETE FROM settings WHERE name=? AND value=?", (key, row[0])).rowcount != 1:
            raise HTTPException(403)
        # A new workspace only. No login identifier, password, recovery or signup device.
        uid = secrets.token_hex(16)
        # Number only new test accounts. Never expose any part of a grant or user ID.
        ordinal = db.execute("""INSERT INTO settings(name,value) VALUES('work.trial-number','1')
            ON CONFLICT(name) DO UPDATE SET value=CAST(CAST(settings.value AS INTEGER)+1 AS TEXT)
            RETURNING value""").fetchone()[0]
        db.execute("""INSERT INTO galpi_accounts(email,workspace,display_name,verifier,
                      created,first_login,signup_browser) VALUES(?,?,?,'!',?,?,'test-entry')""",
                   ("test:" + uid, uid, f"테스트 사용자 {ordinal}", now, now))
        for prefix, value in (("work.local-id.", "1"), ("work.improvement.", "0")):
            db.execute("INSERT INTO settings(name,value) VALUES(?,?)", (prefix + uid, value))
        token, device = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        age = int(row[0]) - now
        accounts._issue(db, "", token, device, uid, now, age)
    return token, device, age


async def handle(site, req, current):
    import asyncio
    if req.method == "GET":
        if req.url.path.endswith(".js"):
            return Response(SCRIPT, media_type="text/javascript")
        icon = next((path for path in site.versioned_assets
                     if path.startswith("/work/assets/favicon-") and path.endswith(".svg")), "")
        link = f'<link rel="icon" href="{icon}">' if icon else ""
        return HTMLResponse(f"""<!doctype html><html lang="ko"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
{link}<title>온AI 베타 · 테스트 전용</title><meta name="robots" content="noindex,nofollow">
<main><h1>온AI 베타</h1><p role="status">테스트 계정을 확인하고 있습니다.</p><a href="/">온AI 홈으로 이동</a></main>
<script src="/work/test-entry.js"></script></html>""")
    if req.url.path != PATH:
        raise HTTPException(405)
    data = await account_routes.read_payload(req)
    session = await asyncio.to_thread(redeem, site.accounts, data, current)
    response = Response(status_code=204)
    site.member_cookies(response, *session)
    return response


SCRIPT = """
(() => {
  const status = document.querySelector('[role=status]');
  let busy = false;
  async function enter(){
    const code = location.hash.slice(1);
    history.replaceState(null, '', location.pathname);
    if(busy)return;
    if(!/^[A-Za-z0-9_-]{43}$/.test(code)){
      status.textContent = '올바른 테스트 접속 링크를 열어 주세요.';
      return;
    }
    busy = true;
    status.textContent = '테스트 계정을 확인하고 있습니다.';
    try {
      const res = await fetch(location.pathname, {method:'POST', headers:{'Content-Type':'application/json'},
        body:JSON.stringify({code})});
      if(res.status === 204)return location.replace('/');
      status.textContent = res.status === 409
        ? '이미 로그인되어 있습니다. 다른 계정은 새 시크릿 창에서 원래 링크로 접속하세요.'
        : res.status === 403 ? '만료되었거나 이미 사용한 링크입니다. 처음 사용한 브라우저에서 온AI 홈을 열어 주세요.'
        : '접속을 확인할 수 없습니다. 잠시 후 원래 링크를 다시 열어 주세요.';
    } catch { status.textContent = '연결할 수 없습니다. 잠시 후 다시 시도해 주세요.'; }
    finally { busy = false; }
  }
  window.addEventListener('hashchange', enter);
  enter();
})();
"""
