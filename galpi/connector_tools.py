"""Member-facing tool contracts. Never pass login, consent or execution grants to a model."""
from fastapi import HTTPException

from . import works_actions, works_auth, works_features, works_government
from .backend.store import digest, dump, now
from . import connector_logins, market_access
from .connectors import Problem, UNAVAILABLE
from .works_analysis import DOWNLOADS

# Only these fields may originate in an agent. The trusted caller supplies the
# account/session, consent, intended model, workspace and exact tool revision.
FIELDS = {
    "reply":"id body level?", "forward":"id to body? level?", "big_download":"id attachment",
    "event_update":"id title start end location? body?", "event_delete":"id",
    "post_download":"board id attachment cursor?", "post_upload":"board id", "bot_file":"to? channel?",
    "business_contact":"query cursor?", "directory": "query cursor?", "organization": "query cursor?",
    "inbox": "cursor?", "mail_search": "query folder? cursor?",
    "body": "id", "download": "id attachment",
    "calendar": "day", "executive": "day executive",
    "posts": "board query? cursor? id?", "post_files": "board id cursor?",
    "send": "to title body level?", "event": "title start end location? body?",
    "board": "board title body", "bot": "to? channel? body",
}


def schema(fields=(), names="", choices=None) -> dict:
    properties = {}
    required = []
    for field in fields:
        kind = field["type"]
        spec = dict(field.get("structure") or {"type":kind})
        if kind == "date":
            spec.update(type="string", format="date")
        if field.get("choices"):
            spec["enum"] = field["choices"]
        if "default" in field:
            spec["default"] = field["default"]
        elif field["required"]:
            required.append(field["name"])
        spec["description"] = field.get("label",field["name"])
        properties[field["name"]] = spec
    for key in names.split():
        name = key.rstrip("?")
        if not key.endswith("?"):
            required.append(name)
        spec = dict(type="string")
        if choices and name in choices:
            spec["enum"] = choices[name]
        properties[name] = spec
    return dict(type="object",properties=properties,required=required,additionalProperties=False)


def sources(items):
    for item in items:
        if item.get("personal") and item.get("credentialExpires",0) <= now():
            continue
        prefix = "source_" + digest(item["id"].encode())[:16] + "_"
        common = dict(source=item["id"], label=item["name"], revision=item["revision"],
                      mode="preview" if item.get("clovanote") else "read")
        names = "" if "inputs" in item or item["fixed"] else "query"
        if item.get("clovanote"):
            names = "query? cursor?"
        yield dict(common,name=prefix+"search",operation="search",
                   inputSchema=schema(item.get("inputs",()),names))
        if item["can_read"]:
            yield dict(common,name=prefix+"read",operation="read",
                       inputSchema=schema(item.get("read_inputs",()),"token"))
        if item.get("clovanote") and item["can_read"]:
            yield dict(common,name=prefix+"attendees",operation="attendees",inputSchema=schema(names="token"))
        if item.get("statistics"):
            yield dict(common,name=prefix+"aggregate",operation="aggregate",
                       inputSchema=schema(item["statistics"]["inputs"],"group?",{"group":["series","period"]}))


def works(store, uid):
    if not works_government.enabled():
        return
    try:
        profile = works_government.resolve(store,uid)
        if not isinstance(profile,works_government.Government) or not profile.options:
            return
        status = works_auth.status(store,uid,store.works_origin)
    except works_auth.Interrupted:
        return
    opts = profile.options
    choices = dict(folder=["inbox","sent","all"],level=sorted(works_actions.SECURITY),
                   board=list(opts.get("boards",{})), executive=list(opts.get("executives",{})),
                   channel=list(opts.get("channels",{})))
    for op in profile.features:
        if op not in FIELDS:
            continue
        mail = op in works_actions.MAIL_OPS
        if mail and (not status["connected"] or op in {"send","reply","forward"} and not status["canSend"]):
            continue
        mode = "draft" if op in works_actions.WRITE else "file" if op in {"download","post_download","big_download"} else "read"
        generation = str(status["generation"]) if mail else ""
        if op in DOWNLOADS:
            origin={"download":"works_body의 files 중 timed가 없는 일반 파일",
                    "big_download":"works_body의 files 중 timed가 true인 기한부 파일",
                    "post_download":"works_post_files의 rows에 있는 게시글 파일"}[op]
            spec=schema(names=FIELDS[op]+" numeric_column? group_by?",choices=choices)
            spec["properties"]["numeric_column"]["description"]="CSV·XLSX의 합계와 평균을 계산할 실제 열 이름"
            spec["properties"]["group_by"]["description"]="CSV·XLSX 그룹별 집계에 쓸 실제 열 이름"
            spec["properties"]["attachment"]["description"]=origin+"의 id 문자열. 파일명이나 순번을 쓰지 않는다."
            spec["properties"]["id"]["description"]="원본 게시글 ID" if op=="post_download" else "원본 메일 ID"
            yield dict(source="works",name="works_analyze_"+op,operation=op,analyze=True,
                       label=works_features.LABELS[op]+" 후 내용 분석",mode="read",
                       revision=digest((profile.stamp+"|"+generation).encode()),
                       inputSchema=spec)
        yield dict(source="works",name="works_"+op,operation=op,
                   label={"directory":"이름으로 구성원 부서·이메일 조회",
                          "business_contact":"직급·직책·업무 전화가 명시적으로 필요할 때만 조회. 이메일은 works_directory 사용"}.get(op,works_features.LABELS[op]),
                   revision=digest((profile.stamp+"|"+generation).encode()), mode=mode,
                   inputSchema=schema(names=FIELDS[op],choices=choices))


def dispatch(registry, login, uid, request, cancelled):
    base = dict(model=request["model"],workspace=request.get("workspace",""))
    listing = request["action"] == "tools.list"
    allowed = {"action","model","workspace"}
    if not listing:
        allowed.update(("tool","revision","arguments","consent"))
        if request.get("consent") is not True:
            raise Problem("이 작업에 대한 본인 동의가 필요합니다.",403)
    if request.keys()-allowed:
        raise Problem("도구 요청 형식을 확인하세요.")
    with registry.store.db() as db:
        scope = registry._scope(db,login,uid,base["model"],base["workspace"])
        if market_access.recovering(db):
            raise Problem(UNAVAILABLE,503)
    only_works = not listing and str(request.get("tool","")).startswith("works_")
    items = [] if only_works else registry.user(login,uid,dict(base,action="list"))["items"]
    tools: list[dict] = [*sources(items),*works(registry.store,uid)]
    claims = {}
    raw_versions = {}
    with registry.store.db() as db:
        for item in items:
            if item.get("personal") and item.get("credentialExpires",0)>now():
                claims[item["id"]] = connector_logins.claim(registry._source(db,item,uid,base["model"]))
    for entry in tools:
        raw_versions[entry["name"]] = entry["revision"]
        entry["revision"] = digest(dump([login,uid,base,scope.epoch,scope.destination,entry["name"],
                                         entry["revision"],claims.get(entry["source"])]).encode())
    if listing:
        return dict(version=1,tools=tools)
    tool = next((t for t in tools if t["name"]==request.get("tool")),None)
    if not tool:
        raise Problem(UNAVAILABLE,403)
    if tool["revision"]!=request.get("revision"):
        raise Problem("권한이나 설정이 변경되었습니다. 도구 목록을 다시 확인하세요.",409)
    args = request.get("arguments")
    contract = tool["inputSchema"]
    props = contract["properties"]
    if (not isinstance(args,dict) or args.keys()-props.keys() or set(contract["required"])-args.keys()
            or any(("enum" in props[k] and v not in props[k]["enum"])
                   or (props[k]["type"]=="string" and not isinstance(v,str)) for k,v in args.items())):
        raise Problem("도구 입력값을 확인하세요.")
    op = tool["operation"]
    def check():
        if cancelled and cancelled.is_set():
            raise Problem("조회가 취소되었습니다.",409)
        with registry.store.db() as db:
            if registry._scope(db,login,uid,base["model"],base["workspace"])!=scope:
                raise Problem(UNAVAILABLE,403)
    check()
    if tool["name"].startswith("works_"):
        result = invoke_works(registry.store,login,uid,dict(tool,revision=raw_versions[tool["name"]]),args)
    else:
        item = next(i for i in items if i["id"]==tool["source"])
        payload = dict(base,action=op,id=item["id"],revision=item["revision"])
        values = dict(args)
        if op=="aggregate":
            payload.update(group=values.pop("group","series"),values=values)
        elif op in ("read","attendees"):
            payload.update(action="read",token=values.pop("token"),values=values)
        elif "inputs" in item:
            payload["values"]=values
        else:
            payload.update(query=values.get("query",""),cursor=values.get("cursor",""))
        result = registry.user(login,uid,payload,cancelled=cancelled,roster=op=="attendees",expected_claim=claims.get(item["id"]))
    check()
    return dict(version=1,tool=tool["name"],source=tool["source"],revision=tool["revision"],
                mode=tool["mode"],result=result)


def invoke_works(store,login,uid,tool,args):
    op = tool["operation"]
    try:
        p = works_government.resolve(store,uid)
        if not isinstance(p,works_government.Government) or op not in p.features:
            raise Problem(UNAVAILABLE,403)
        mail = op in works_actions.MAIL_OPS
        generation = works_auth.Session(store,uid).generation if mail else ""
        if digest((p.stamp+"|"+generation).encode()) != tool["revision"]:
            raise Problem(UNAVAILABLE,409)
        if op in works_actions.WRITE:
            # No proof or delivery capability is issued through the tool interface.
            if op in works_actions.ext.WRITE:
                session=works_auth.Session(store,uid) if mail else None
                if session and session.generation!=generation:
                    raise Problem(UNAVAILABLE,409)
                token=session.access() if session else works_features.token(p,op)
                works_actions.ext.plan(p,op,args,token,draft=True)
            else:
                session=None
                works_actions.message(p,op,args)
            with store.db() as db:
                works_actions.check(store,uid,login,p,db,session)
            return dict(status="confirmation_required",feature=op,data=args)
        return works_actions.act(store,uid,login,dict(feature=op,data=args,
                                 consent=True,generation=generation,analyze=tool.get("analyze",False)),expected=p)
    except HTTPException as exc:
        raise Problem(UNAVAILABLE,exc.status_code) from None
    except works_auth.Limited:
        raise Problem("호출 한도를 확인하세요.",429) from None
    except works_auth.WorksError:
        raise Problem(UNAVAILABLE,503) from None
    except (KeyError,TypeError,ValueError,AttributeError,OverflowError,StopIteration):
        raise Problem("도구 입력 또는 제공자 응답을 확인하세요.",422) from None
