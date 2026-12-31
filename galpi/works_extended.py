"""Optional operations requiring a selected original or a separate storage host."""
from urllib.parse import quote
from . import works_transfer as transfer, works_auth as auth

LABELS = {
    "big_download":"기한부 메일 첨부 다운로드", "reply":"원문 기반 답장", "forward":"원문 전달",
    "event_update":"내 일정 수정", "event_delete":"내 일정 삭제",
    "post_download":"게시글 파일 다운로드", "post_upload":"게시글 파일 추가", "bot_file":"봇 파일 발송",
}
SCOPES = {"big_download":"mail.read","reply":"mail","forward":"mail",
          "event_update":"calendar","event_delete":"calendar","post_download":"board.read",
          "post_upload":"board","bot_file":"bot bot.message"}
NEEDS = {"big_download":("body",),"reply":("body","send"),"forward":("body","send"),
         "event_update":("calendar",),"event_delete":("calendar",),"post_download":("post_files",),
         "post_upload":("posts","board"),"bot_file":("bot",)}
FILES = {"post_upload","bot_file"}
EVENTS = {"event_update","event_delete"}
MAIL = {"reply","forward"}
READ = {"post_download","big_download"}
WRITE = EVENTS | FILES | MAIL


def validate(options,names):
    from . import works_features as api
    for op in set(names) & LABELS.keys():
        api.require(set(NEEDS[op])<=set(names))
        if op in FILES|EVENTS|{"post_download"}:
            api.require(options.get("readers",{}).get(op))
        if op in FILES|READ:
            target=options["bigfile" if op=="big_download" else "storage"]
            transfer.validate(target)
            api.require(op=="big_download" or target["prefix"]!="/")


def simple(item,member):
    from . import works_features as api
    return (isinstance(item.get("eventId"),str) and api.ID.fullmatch(item["eventId"])
            and item["eventId"] not in (".","..")
            and (item.get("organizer") or {}).get("email","").casefold()==member.casefold()
            and not any(item.get(k) for k in ("attendees","recurrence","recurringEventId","recurrenceId",
                                              "attachments","videoMeeting","alarms","reminders","resources","map","mapUrl"))
            and item.get("visibility")=="PRIVATE"
            and all(item.get(k,{}).get("dateTime") and item[k].get("timeZone")=="Asia/Seoul"
                    for k in ("start","end")))


def event(p,token,key):
    from . import works_features as api
    api.require(isinstance(key,str) and api.ID.fullmatch(key) and key not in (".",".."))
    url=p.mail_url.removesuffix("/mail")+"/calendar/events/"+quote(key,safe="")
    reply=api.query_json(p,url,token=token)
    rows=reply["eventComponents"]
    api.require(len(rows)==1 and rows[0]["eventId"]==key and simple(rows[0],p.member))
    return url,rows[0]


def target(p,op,data):
    from . import works_features as api
    from .works_actions import bot,field
    if op=="post_upload":
        return transfer.post_path(p,field(data,"board",80),data["id"])+"/attachments"
    channel=field(data,"channel",80,True)
    to=field(data,"to",254,True)
    api.require(bool(to)!=bool(channel))
    return bot(p,{},to,channel)[0]


def plan(p,op,data,token,*,draft=False):
    from . import works_features as api
    from .works_actions import message,field
    if op in MAIL:
        original=api.detail(p,token,data["id"])
        sender=original["sender"]
        api.require(sender)
        prefix="Re: " if op=="reply" else "Fwd: "
        to=sender if op=="reply" else field(data,"to",4000)
        if op=="reply":
            api.require(not data.get("to") or data["to"]==sender)
        body=field(data,"body",20000,op=="forward")
        quoted="\n\n----- 원본 메일 -----\n보낸 사람 "+sender+"\n제목 "+original["title"]+"\n\n"+original["body"]
        url,payload=message(p,"send",dict(data,to=to,title=prefix+original["title"],body=body+quoted))
        preview=dict(title=payload["subject"],body=payload["body"],to=payload["to"])
        return url,payload,preview
    if op in EVENTS:
        url,current=event(p,token,data["id"])
        preview=dict(_source=current,title=current["summary"],start=current["start"]["dateTime"],
                     end=current["end"]["dateTime"],location=current.get("location",""),
                     body=current.get("description",""))
        if op=="event_delete":
            return url,None,preview
        _,payload=message(p,"event",data)
        component=payload["eventComponents"][0]
        component["eventId"]=data["id"]
        for key in ("transparency","categoryId","sequence","priority"):
            if key in current:
                component[key]=current[key]
        return url,payload,preview
    url=target(p,op,data)
    preview={}
    if op=="post_upload":
        post=api.board_read(p,token,data["board"],number=data["id"])
        preview=dict(_source=post,board=data["board"],title=post["title"],id=str(data["id"]))
    if not draft:
        transfer.decode_file(data["file"])
    return url,dict(file=data.get("file")),preview


def probe(p,op,token):
    from . import works_features as api
    opts=p.options
    if op in FILES:
        transfer.connect(p,opts["storage"],test=True)
        transfer.decode_file(dict(name="test.txt",data="YWJj"))
    if op=="big_download":
        key=opts["probe_big_message"]
        raw=api.query_json(p,p.mail_url+"/"+api.numeric(key),token=token)
        timed=next(f for f,_ in transfer.timed_files(raw) if f["name"]==opts["probe_big_name"])
        transfer.big_download(p,token,key,timed["id"])
    elif op in MAIL:
        plan(p,op,dict(id=opts["probe_message"],body="시험",to=p.member if op=="forward" else ""),token)
    elif op in EVENTS:
        plan(p,op,dict(id=opts["probe_event"],title="시험",start="2027-01-01T09:00",
                       end="2027-01-01T10:00"),token)
    elif op=="bot_file":
        bots=api.query_json(p,api.base(p)+"/bots",token=token)["bots"]
        api.require(any(str(b["botId"])==opts["bot_id"] for b in bots))
        target(p,op,dict(to="check@"+opts["email_domains"][0]))
    else:
        for label in opts["boards"]:
            number=opts["probe_post"][label]
            if op=="post_upload":
                plan(p,op,dict(board=label,id=number),token,draft=True)
            else:
                transfer.post_download(p,token,label,number,opts["probe_post_file"][label])


def execute(p,op,url,payload,access,check):
    if op in FILES:
        transfer.upload(p,op,url,payload,access,check)
    elif op=="event_delete":
        auth.request(p,url,method="DELETE",params={"sendNotification":"false"},token=access,statuses=(204,))
    else:
        auth.request(p,url,method="PUT",payload=payload,token=access,statuses=(200,204))
