"""User-selected WORKS files. Storage authority comes only from the installed profile."""
import base64
from datetime import datetime, timezone
from http.client import HTTPException
from ipaddress import IPv4Address
import re
from urllib.parse import quote, unquote, urlencode, urlsplit

import httpx

from . import works_auth as auth, works_government as gov
from .backend.extraction import MAX_UPLOAD
from .backend.store import digest


def require(ok):
    if not ok:
        raise ValueError("invalid_transfer")


def validate(target):
    require(isinstance(target,dict) and set(target)=={"host","ips","prefix"})
    require(re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+",target["host"]))
    require(re.fullmatch(r"/(?:[a-zA-Z0-9_-]+/)*",target["prefix"]))
    ips=target["ips"]
    require(isinstance(ips,list) and 1<=len(ips)<=3 and len(set(ips))==len(ips))
    require(all(isinstance(ip,str) and any(IPv4Address(ip) in net for net in gov.PRIVATE) for ip in ips))


def checked_url(target,url):
    require(isinstance(url,str) and len(url)<=8192 and url.isascii() and url.isprintable() and " " not in url)
    parsed=urlsplit(url)
    require(parsed.scheme=="https" and parsed.netloc==target["host"] and not parsed.fragment)
    path=parsed.path
    require(path.startswith(target["prefix"]))
    for _ in range(4):
        require("\\" not in path and not {"..","."}.intersection(path.split("/")) and path.isprintable())
        decoded=unquote(path)
        if path==decoded:
            return parsed
        path=decoded
    raise ValueError("invalid_storage_url")


def connect(p,target,*,test=False):
    validate(target)
    for ip in target["ips"]:
        conn=gov.Pinned(target["host"],ip,p.trust)
        try:
            conn.connect()
            if not test:
                return conn
            conn.close()
        except (OSError,HTTPException):
            conn.close()
            if test:
                raise
    if not test:
        raise auth.Interrupted(auth.UNAVAILABLE)


def storage(p,key,url,*,token=None,file=None,size=None):
    target=p.options[key]
    parsed=checked_url(target,url)
    require((key=="storage" and token) or (key=="bigfile" and not token and not file))
    path=parsed.path+("?"+parsed.query if parsed.query else "")
    headers={"Authorization":"Bearer "+token} if token else {}
    body=None
    if file:
        name,raw=file
        data=httpx.Request("POST",url,data={"resourceName":name},
                           files={"FileData":(name,raw,"application/octet-stream")})
        body=data.read()
        headers["Content-Type"]=data.headers["content-type"]
    else:
        require(type(size) is int and 0<size<=MAX_UPLOAD)
    conn=connect(p,target)
    if conn is None:
        raise auth.Interrupted(auth.UNAVAILABLE)
    try:
        conn.request("POST" if file else "GET",path,body,headers)
        res=conn.getresponse()
        if file:
            require(res.status in (200,201,204))
            return b""
        if size is None or res.status!=200:
            raise ValueError("invalid_download")
        raw=res.read(size+1)
        require(len(raw)==size)
        return raw
    except (OSError,HTTPException):
        raise auth.Interrupted(auth.UNAVAILABLE) from None
    finally:
        conn.close()


def timed_files(reply):
    for part in reply.get("attachments",[]):
        if part.get("attachmentId")!=-1 or not part.get("bigFileFid"):
            continue
        fid=part["bigFileFid"]
        if not isinstance(fid,str) or not 0<len(fid)<=4096:
            continue
        try:
            until=datetime.fromisoformat(str(part.get("bigFileExpireTime")).replace("Z","+00:00"))
        except ValueError:
            continue
        if until.tzinfo and until>datetime.now(timezone.utc):
            yield dict(id=digest(fid.encode()),name=part["filename"],size=part["size"],
                       expires=until.isoformat(),timed=True),fid


def big_download(p,token,number,attachment):
    from . import works_features as api
    reply=api.query_json(p,p.mail_url+"/"+api.numeric(number),token=token)
    require(str(reply["mail"]["mailId"])==str(number))
    info,fid=next((info,fid) for info,fid in timed_files(reply) if info["id"]==attachment)
    target=p.options["bigfile"]
    url="https://"+target["host"]+target["prefix"]+"download?"+urlencode({"fid":fid})
    raw=storage(p,"bigfile",url,size=info["size"])
    return dict(filename=info["name"],data=base64.b64encode(raw).decode())


def post_path(p,label,number):
    from . import works_features as api
    return api.base(p)+"/boards/"+api.numeric(p.options["boards"][label])+"/posts/"+api.numeric(number)


def post_download(p,token,label,number,attachment,cursor=""):
    from . import works_features as api
    page=api.board_read(p,token,label,number=number,files=True,cursor=cursor)
    info=next(f for f in page["rows"] if f["id"]==attachment)
    require(isinstance(attachment,str) and re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9_.-]{0,255}",attachment))
    url=post_path(p,label,number)+"/attachments/"+quote(attachment,safe="")
    result=api.query_json(p,url,token=token,location=True)
    raw=storage(p,"storage",result["location"],token=token,size=info["size"])
    return dict(filename=info["name"],data=base64.b64encode(raw).decode())


def decode_file(data):
    name=data["name"]
    require(isinstance(name,str) and 0<len(name)<=200 and name.isprintable() and name.strip()==name
            and name not in (".","..") and not any(c in name for c in '/\\"'))
    require(isinstance(data["data"],str) and len(data["data"])<=12*1024*1024)
    raw=base64.b64decode(data["data"],validate=True)
    require(0<len(raw)<=8*1024*1024)
    return name,raw


def upload(p,op,url,payload,token,check):
    from . import works_features as api
    name,raw=decode_file(payload["file"])
    metadata={"fileName":name}
    endpoint=url
    if op=="bot_file":
        endpoint=api.base(p)+"/bots/"+p.options["bot_id"]+"/attachments"
    else:
        metadata.update(fileSize=len(raw),contentType="application/octet-stream")
    ticket=api.query_json(p,endpoint,token=token,payload=metadata,statuses=(200,201),expect_json=True)
    if op=="bot_file":
        require(isinstance(ticket["fileId"],str) and ticket["fileId"])
    check()
    storage(p,"storage",ticket["uploadUrl"],token=token,file=(name,raw))
    if op=="bot_file":
        check()
        auth.request(p,url,payload=dict(content=dict(type="file",fileId=ticket["fileId"])),
                     token=token,statuses=(200,201,202,204))
