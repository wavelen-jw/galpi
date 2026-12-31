"""Fragment invitations only. Never route an unauthenticated request through the account API."""
import asyncio
import re
import secrets
from fastapi import HTTPException
from starlette.responses import JSONResponse
from . import form_agent, form_editor, form_links, web_access
from .team_access import require
from .backend.extraction import MAX_UPLOAD

async def route(site,req,login,action):
    require(req.method=="POST" and req.headers.get("origin")==site.config.host,403)
    store=site.work.state.store
    size=req.headers.get("content-length","")
    require(size.isdecimal() and 0<int(size)<=MAX_UPLOAD+16384,413)
    with store.db() as db:
        user=web_access.identify(db,login) if login else ""
    if action.startswith("trial/"):
        from .form_trial import handle
        return await handle(site,req,action[6:])
    try:
        if action=="claim":
            name="__Host-galpi-participant"
            cookie=req.cookies.get(name,"")
            if not re.fullmatch("[a-f0-9]{64}",cookie):
                cookie=secrets.token_hex(32)
            result=await asyncio.to_thread(form_links.claim,store,user,await req.json(),cookie,login=login)
            response=JSONResponse(result,status_code=409 if result.get("duplicate") else 200,
                                  headers={"Cache-Control":"no-store"})
            response.set_cookie(name,cookie,secure=True,httponly=True,samesite="strict",max_age=86400)
            return response
        require(not user,409)
        if action=="submit":
            async with req.form(max_files=1,max_fields=1) as form:
                link=form_agent.Delivery.model_validate_json(str(form["link"]))
                link._filename=form["file"].filename or ""
                raw=await form["file"].read(MAX_UPLOAD+1)
            result=await asyncio.to_thread(form_agent.exchange,store,"",link,raw)
        elif action in ("status","receive"):
            link=(form_agent.Probe if action=="status" else form_agent.Link).model_validate(await req.json())
            result=await asyncio.to_thread(form_agent.exchange,store,"",link)
        elif action in ("editor/start","editor/approve","editor/close"):
            result=await asyncio.to_thread(form_editor.command,site.work.state.onedit,"","",action[7:],await req.json())
        elif action.startswith("write/"):
            from .form_trial import draft
            result=await draft(site,req,await req.json(),action[6:])
        else:
            raise HTTPException(404)
        return JSONResponse(result)
    except (KeyError,TypeError,ValueError,AttributeError,RecursionError):
        raise HTTPException(422) from None
