"""Government WORKS scopes, per-operation probes and bounded API projections."""
import base64
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from html import unescape
import re
from threading import Lock
from urllib.parse import quote, urlsplit

from . import works_auth as auth, works_government as gov
from .backend.store import now
from . import works_extended as ext, works_transfer
from .backend.extraction import MAX_UPLOAD

LABELS = {
    "mapping": "포털 ID 자동 매핑", "directory": "구성원 검색", "organization":"조직 검색",
    "sync":"보낸 요청 선택·회신 자동 취합", "dispatch":"취합 요청·재안내 메일", "inbox": "안 읽은 메일",
    "business_contact":"직급·직책·업무 전화", "mail_search": "본인 메일 검색", "posts": "게시글 조회·검색", "post_files":"게시글 첨부 목록",
    "body": "메일 본문", "download": "첨부파일 다운로드", "send": "문서 첨부 메일",
    "calendar": "내 일정", "executive": "간부 일정", "event": "내 일정 등록",
    "board": "게시판 공지", "bot": "개인·대화방 알림", "remind": "미제출 기관 봇 알림",
}
SCOPES = {"business_contact":"user","mail_search":"mail.read","posts":"board.read","post_files":"board.read","mapping":"user", "directory":"user", "organization":"orgunit.read", "sync":"mail.read", "dispatch":"mail", "board":"board", "bot":"bot bot.message",
          "remind":"bot bot.message", "executive":"calendar.read", "calendar":"calendar.read",
          "event":"calendar", "inbox":"mail.read", "body":"mail.read", "download":"mail.read", "send":"mail"}
PERSONAL = {"mail_search","sync","dispatch","calendar","event","inbox","body","download","send"}
LABELS.update(ext.LABELS)
SCOPES.update(ext.SCOPES)
PERSONAL.update(ext.EVENTS | ext.MAIL | {"big_download"})
KST = timezone(timedelta(hours=9))
ID = re.compile(r"[A-Za-z0-9._-]{1,128}")
_cache: dict = {}
_lock = Lock()


def require(condition):
    if not condition:
        raise ValueError("works_invalid")


def query_json(p,url,**kwargs) -> dict:
    result = auth.request(p,url,**kwargs)
    if not isinstance(result,dict):
        raise ValueError("works_response")
    return result


def valid_email(value):
    return isinstance(value,str) and len(value)<=254 and gov.EMAIL.fullmatch(value)


def validate(row, organizations, org, local):
    opts = row.get("tools", {})
    require(isinstance(opts,dict) and not opts.keys()-{
        "features","domain_id","email_domains","executives","boards","channels","bot_id",
        "probe_event","storage","bigfile","probe_big_message","probe_big_name","probe_post_file",
        "probe_message","probe_attachment","probe_post","service_app","on_ids","readers"})
    names = opts.get("features", [])
    require(isinstance(names,list) and len(names)==len(set(names)) and not set(names)-LABELS.keys())
    ext.validate(opts,names)
    external = opts.get("on_ids", {})
    require(isinstance(external,dict) and (not external or "mapping" in names))
    require(len({s.casefold() for s in external.values()})==len(external))
    for uid, sub in external.items():
        require(organizations.get(uid)==org and isinstance(sub,str) and ID.fullmatch(sub))
    if "business_contact" in names:
        require(opts.get("readers",{}).get("business_contact"))
    if set(names) & {"business_contact","organization","directory","mapping","bot","remind"}:
        require(isinstance(opts.get("email_domains"),list) and opts["email_domains"])
        require(all(re.fullmatch("[a-z0-9.-]+",s) for s in opts["email_domains"]))
    if set(names)&{"organization","directory","business_contact"}:
        require(type(opts.get("domain_id")) is int and opts["domain_id"]>0)
    for key in ("boards","channels","executives"):
        for label, target in opts.get(key,{}).items():
            require(label.strip() and label.isprintable() and len(label)<=80)
            require(valid_email(target) if key=="executives" else ID.fullmatch(target) and target not in (".",".."))
    if "executive" in names:
        require(opts.get("executives"))
    for feature in {"posts","post_files"} & set(names):
        require(opts.get("readers",{}).get(feature))
        require(all(numeric(v) for v in opts.get("boards",{}).values()))
    if {"board","posts","post_files"} & set(names):
        require(opts.get("boards"))
    if set(names) & {"bot","remind"}:
        require(ID.fullmatch(opts["bot_id"]) and opts["bot_id"] not in (".",".."))
    for feature, uids in opts.get("readers",{}).items():
        require(feature in names and isinstance(uids,list) and uids and all(organizations.get(u)==org for u in uids))
    credentials = ()
    if set(names)-PERSONAL:
        app = opts["service_app"]
        credentials = (app["client_id"], local(app["secret_file"]).decode().strip(),
                       app["service_account"],local(app["private_key_file"]))
        require(all(credentials) and valid_email(credentials[2]) and credentials[0]!=row["client_id"])
    return opts, credentials, tuple(external.items())


def general(p):
    client,secret,account,key = p.application
    return replace(p,client_id=client,client_secret=secret,service=account,signing=key,member="")


def base(p):
    return "https://" + urlsplit(p.mail_url).netloc + "/v1.0"


def member(p,email):
    return replace(p,member=email,mail_url=base(p)+"/users/"+quote(email,safe="")+"/mail")


def token(p, feature, *, fresh=False):
    app = p if feature in PERSONAL else general(p)
    require(feature not in PERSONAL or app.member)
    scope = SCOPES[feature]
    if feature in PERSONAL:
        return gov.issue(app,scope)["access"]
    key = (app.stamp,app.client_id,app.member,scope)
    with _lock:
        value = _cache.get(key)
        if not fresh and value and value["expires"]>now()+60:
            return value["access"]
    value = gov.issue(app,scope)
    with _lock:
        if len(_cache)>=512:
            _cache.clear()
        _cache[key]=value
    return value["access"]


def permitted_email(p,email):
    return valid_email(email) and email.split("@")[1].lower() in p.options["email_domains"]


def mapped(p, users):
    ids = {sub:uid for uid,sub in p.on_ids if uid in users}
    results = {}
    access = token(p,"mapping",fresh=True)
    for index in range(0,len(ids),100):
        batch=list(ids)[index:index+100]
        reply=query_json(p,base(p)+"/users/external-key-to-email",token=access,
                           payload={"keyType":"onid","keyValues":batch})
        for row in reply["results"]:
            sub,email=row["externalKey"],row["email"]
            require(sub in batch and ids[sub] not in results and permitted_email(p,email))
            results[ids[sub]]=email
    require(len(results)==len(ids))
    addresses = [email.lower() for email in [*results.values(),*dict(p.members).values()]]
    require(len(set(addresses))==len(addresses))
    return results


def people(p,access,query,cursor="",organization=False,*,business=False):
    require(isinstance(query,str) and 0<len(query.strip())<=100)
    params=dict(query=query,domainId=p.options["domain_id"],count=100)
    if cursor:
        params["cursor"]=cursor
    if organization:
        reply=query_json(p,base(p)+"/orgunits/search",token=access,params=params)
        require(isinstance(reply["orgUnits"],list))
        rows=[dict(name=u["orgUnitName"],email=u.get("email") if permitted_email(p,u.get("email")) else "")
              for u in reply["orgUnits"] if u.get("domainId",params["domainId"])==params["domainId"]]
        return dict(rows=rows,cursor=reply.get("responseMetaData",{}).get("nextCursor",""))
    reply=query_json(p,base(p)+"/users/search",token=access,params=params)
    rows=[]
    require(isinstance(reply["users"],list))
    for u in reply["users"]:
        email=u.get("email")
        if not permitted_email(p,email) or u.get("domainId",params["domainId"])!=params["domainId"]:
            continue
        name=u.get("userName") or {}
        orgs=[org for org in u.get("organizations",[]) if org.get("domainId")==params["domainId"]]
        if u.get("organizations") and not orgs:
            continue
        units=[unit for org in orgs for unit in org.get("orgUnits",[])]
        row=dict(email=email,name=(name.get("lastName","")+name.get("firstName","")) or email,
                 unit=" · ".join(unit["orgUnitName"] for unit in units if unit.get("orgUnitName")))
        if business:
            row.update(telephone=u.get("telephone") or "",
                       level=" · ".join(org["levelName"] for org in orgs if org.get("levelName")),
                       position=" · ".join(unit["positionName"] for unit in units if unit.get("positionName")))
        rows.append(row)
    return dict(rows=rows,cursor=reply.get("responseMetaData",{}).get("nextCursor",""))


def calendar(p,access,day,executive=""):
    email=p.options["executives"][executive] if executive else p.member
    start=datetime.combine(date.fromisoformat(day),datetime.min.time(),KST)
    reply=query_json(p,base(p)+"/users/"+quote(email,safe="")+"/calendar/events",token=access,
        params=dict(fromDateTime=start.isoformat(),untilDateTime=(start+timedelta(days=1)-timedelta(seconds=1)).isoformat()))
    rows=[]
    require(isinstance(reply["events"],list))
    for event in reply["events"]:
        for item in event["eventComponents"]:
            def when(field):
                return item.get(field,{}).get("dateTime") or item.get(field,{}).get("date","")
            hidden=executive and item.get("visibility") in ("PRIVATE","CONFIDENTIAL")
            extra={}
            if not executive and ext.EVENTS.intersection(p.features) and ext.simple(item,p.member):
                extra=dict(eventId=item["eventId"],description=item.get("description",""))
            rows.append(dict(**extra,title="비공개 일정" if hidden else item.get("summary","일정"),
                             start=when("start"),end=when("end"),location="" if hidden else item.get("location","")))
    return dict(rows=rows)


def inbox(p, access, cursor=""):
    params=dict(isUnread="true",count=50)
    if cursor:
        params["cursor"]=cursor
    reply=query_json(p,p.mail_url+"/mailfolders/0/children",params=params,token=access)
    return mail_rows(reply)


def search_mail(p, access, query, cursor="", folder="inbox"):
    params=dict(folderId={"inbox":0,"sent":1,"all":-1}[folder],query=query,previewMode="attachment",count=50)
    if cursor:
        params["cursor"]=cursor
    return mail_rows(query_json(p,p.mail_url+"/search",params=params,token=access))


def mail_rows(reply):
    require(isinstance(reply["mails"],list) and len(reply["mails"])<=50)
    return dict(rows=[dict(id=numeric(m["mailId"]),title=re.sub(r"</?mark>","",m["subject"],flags=re.I),sender=m["from"]["email"],
                           start=m["receivedTime"]) for m in reply["mails"]],
                cursor=reply.get("responseMetaData",{}).get("nextCursor",""))


def numeric(value):
    require(re.fullmatch("[1-9][0-9]{0,18}",str(value)))
    return str(value)


def board_read(p,access,label,*,number="",query="",cursor="",files=False) -> dict:
    board=numeric(p.options["boards"][label])
    url=base(p)+"/boards/"+board+"/posts"
    params={"cursor":cursor} if cursor else {}
    if number or files:
        path=url+"/"+numeric(number)
        if files:
            reply=query_json(p,path+"/attachments",params=params,token=access)
            require(isinstance(reply["attachments"],list))
            rows=[dict(id=f["attachmentId"],name=f["fileName"],size=f["fileSize"]) for f in reply["attachments"]]
        else:
            post=query_json(p,path,token=access)
            require(str(post["boardId"])==board and str(post["postId"])==str(number))
            return dict(title=post["title"],body=unescape(re.sub("<[^>]*>"," ",post["body"])).strip(),
                        fileCount=post.get("fileCount",0))
    else:
        reply=query_json(p,url,params=params,token=access)
        rows=[]
        require(isinstance(reply["posts"],list))
        for row in reply["posts"]:
            require(str(row["boardId"])==board)
            if query.casefold() in row["title"].casefold():
                rows.append(dict(id=numeric(row["postId"]),title=row["title"],
                                 start=row.get("createdTime",""),fileCount=row.get("fileCount",0)))
    return dict(rows=rows,cursor=(reply.get("responseMetaData") or {}).get("nextCursor",""))


def detail(p,access,number) -> dict:
    reply=query_json(p,p.mail_url+"/"+numeric(number),token=access)
    m=reply["mail"]
    require(str(m["mailId"])==str(number) and isinstance(m["body"],str))
    files:list[dict]=[dict(id=str(f["attachmentId"]),name=f["filename"],size=f["size"])
           for f in reply.get("attachments",[]) if int(f["attachmentId"])>0 and not f.get("bigFileFid")]
    if "big_download" in p.features:
        files.extend(info for info,_ in works_transfer.timed_files(reply))
    sender=m.get("from",{}).get("email","")
    return dict(title=m["subject"],sender=sender if valid_email(sender) else "", body=unescape(re.sub("<[^>]*>", " ", m["body"])),files=files)


def attachment(p,access,number,file_id):
    summary=detail(p,access,number)
    file=next(f for f in summary["files"] if f["id"]==numeric(file_id))
    require(0<file["size"]<=MAX_UPLOAD)
    result=query_json(p,p.mail_url+"/"+numeric(number)+"/attachments/"+numeric(file_id), token=access)
    require(result["filename"]==file["name"])
    raw=base64.b64decode(result["data"],validate=True)
    require(len(raw)==file["size"])
    return dict(filename=file["name"],data=result["data"])


def check_write_shape(account, name, today):
    from .works_actions import message
    fields: dict = dict(title="연결 시험", body="전송하지 않는 예시입니다.")
    if name=="event":
        fields.update(start=today+"T09:00",end=today+"T09:30")
    elif name=="board":
        fields.update(board=next(iter(account.options["boards"])))
    elif name in ("bot","remind"):
        fields.update(to="check@"+account.options["email_domains"][0])
        name="bot"
    elif name in ("send","dispatch"):
        fields.update(to=account.member,file=dict(name="sample.txt",data="YWJj"))
        name="send"
    else:
        return
    message(account,name,fields)


def probes(p, draft, uid, consent):
    features=draft["features"]
    options=p.options
    addresses=dict(p.members)
    results=[]
    auto={}
    tokens={}
    for name in sorted(features,key=lambda k:k!="mapping"):
        try:
            if name=="mapping":
                auto=mapped(p,draft["users"])
                addresses.update(auto)
                results.append(dict(name=name,ok=True,message=f"본인 계정 {len(auto)}건 매핑"))
                continue
            require(uid in options.get("readers",{}).get(name,[uid]))
            account=p
            if name in PERSONAL:
                require(consent and uid in addresses and uid in draft["users"])
                account=member(p,addresses[uid])
            key = (account.member, SCOPES[name])
            if key not in tokens:
                tokens[key] = token(account,name,fresh=True)
            access = tokens[key]
            today=datetime.now(KST).date().isoformat()
            if name in ext.LABELS:
                ext.probe(account,name,access)
            elif name in ("directory","organization","business_contact"):
                people(p,access,"가",organization=name=="organization",business=name=="business_contact")
            elif name=="sync":
                folders=query_json(account,account.mail_url+"/mailfolders",token=access)["mailFolders"]
                require({0,1}<={r["folderId"] for r in folders if r["folderType"]=="S"})
                attachment(account,access,options["probe_message"],options["probe_attachment"])
            elif name=="mail_search":
                search_mail(account,access,"시험")
            elif name in ("posts","post_files"):
                for label in options["boards"]:
                    if name=="posts":
                        board_read(p,access,label)
                    board_read(p,access,label,number=options["probe_post"][label],files=name=="post_files")
            elif name=="inbox":
                inbox(account,access)
            elif name=="body":
                detail(account,access,options["probe_message"])
            elif name=="download":
                attachment(account,access,options["probe_message"],options["probe_attachment"])
            elif name=="calendar":
                calendar(account,access,today)
            elif name=="executive":
                for label in options["executives"]:
                    calendar(p,access,today,label)
            elif name=="board":
                for board in options["boards"].values():
                    response=query_json(p,base(p)+"/boards/"+board+"/permission",token=access)
                    require(response.get("visibility") in ("RESTRICTED","PRIVATE","PUBLIC"))
            elif name in ("bot","remind"):
                reply=query_json(p,base(p)+"/bots",token=access)
                require(any(str(b["botId"])==options["bot_id"] for b in reply["bots"]))
            check_write_shape(account,name,today)
            note="권한·형식 확인 · 실행 안 함" if name in ext.WRITE or name in ("dispatch","send","event","board","bot","remind") else "조회 응답 확인"
            results.append(dict(name=name,ok=True,message=note))
        except Exception:
            results.append(dict(name=name,ok=False,message="권한·경로·시험 자료 확인 필요"))
    return results,auto
