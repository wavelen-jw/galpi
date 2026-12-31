"""Local HTTPS fixture for NAVER WORKS member OAuth, Mail reads and captured outbound requests.

Only synthetic messages enter this process. No upstream requests, forwarding,
request logs or real credentials. A second account may reuse every message ID.
"""

import base64
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import ssl
import subprocess
import tempfile
import threading
from urllib.parse import parse_qsl, urlencode, urlsplit

if __package__:
    from .qa_tools import qa_tool
else:
    from qa_tools import qa_tool

_AUTH = "/oauth2/v2.0/"
_MAIL = "/v1.0/users/me/mail/"
_FOLDERS = ("받은 편지함", "보낸 편지함")


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # the authorize request contains state

    def respond(self, status, body=b"", **headers):
        raw = isinstance(body, bytes)
        data = body if raw else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Type", "application/octet-stream" if raw else "application/json")
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        lab = self.server.lab
        if self.path == _MAIL.rstrip("/"):
            token = self.headers.get("Authorization", "").removeprefix("Bearer ")
            if token not in lab.access or token in lab.expired:
                return self.respond(401)
            if "mail" not in lab.scopes.get(token, "").split():
                return self.respond(403)
            if self.headers.get_content_type() != "application/json":
                return self.respond(415)
            msg = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if set(msg) != {"to","subject","body","contentType","isSaveSentMail"} or msg["contentType"] != "text":
                return self.respond(400)
            if msg["to"] in lab.throttle:
                lab.throttle.remove(msg["to"])
                return self.respond(429, **{"Retry-After":"1"})
            if msg["to"] in lab.reject:
                return self.respond(400)
            lab.sent.append(msg)
            if msg["to"] in lab.drop:
                return self.respond(500)
            return self.respond(202)
        if self.headers.get_content_type() != "application/x-www-form-urlencoded":
            return self.respond(415)
        form = dict(parse_qsl(self.rfile.read(int(self.headers["Content-Length"])).decode()))
        if form.get("client_id") != lab.client or form.get("client_secret") != lab.secret:
            return self.respond(401, {"error": "invalid_client"})
        if self.path == _AUTH + "revoke":
            lab.calls["revoke"] += 1
            lab.access.pop(lab.refresh.pop(form["token"], form["token"]), None)
            return self.respond(200)
        if self.path != _AUTH + "token":
            return self.respond(404)
        grant = form.get("grant_type")
        if grant == "authorization_code" and form.get("redirect_uri", lab.redirect) == lab.redirect:
            account = lab.codes.pop(form["code"], None)
        elif grant == "refresh_token":
            old = lab.refresh.pop(form["refresh_token"], None)
            account = lab.access.pop(old, None)
            lab.expired.discard(old)
        else:
            account = None
        if not account:
            lab.calls["invalid_grant"] += 1
            return self.respond(400, {"error": "invalid_grant"})
        lab.calls[grant] += 1
        access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        lab.access[access] = account
        lab.scopes[access] = lab.scopes[form["code"] if grant == "authorization_code" else old]
        answer = dict(access_token=access, token_type="Bearer", expires_in="3600", scope=lab.scopes[access])
        if grant == "refresh_token" and not lab.rotate:
            lab.refresh[form["refresh_token"]] = access
        else:
            lab.refresh[refresh] = access
            answer["refresh_token"] = refresh
        return self.respond(200, answer)

    def do_GET(self):
        lab = self.server.lab
        url = urlsplit(self.path)
        args = dict(parse_qsl(url.query))
        if url.path == _AUTH + "authorize":
            if (args.get("client_id") != lab.client or args.get("scope") not in ("mail.read", "mail", "mail.read contact.read", "mail contact.read", "mail.read contact.read directory.read", "mail contact.read directory.read")
                    or args.get("redirect_uri") != lab.redirect or args.get("response_type") != "code"
                    or not args.get("state") or "client_secret" in args):
                return self.respond(400)
            code = secrets.token_urlsafe(28)
            lab.calls["authorize"] += 1
            lab.codes[code] = lab.account
            lab.scopes[code] = args["scope"]
            return self.respond(302, Location=lab.redirect + "?" + urlencode(dict(code=code, state=args["state"])))
        if url.path == "/download":
            if self.headers.get("Authorization"):
                lab.calls["leaked_authorization"] += 1
                return self.respond(403)
            if args.get("fid") not in lab.files:
                return self.respond(404)
            key, data = lab.files[args["fid"]]
            lab.calls["limited"] += 1
            lab.downloads.append((key, -1))
            return self.respond(200, data)
        scheme, _, token = self.headers.get("Authorization", "").partition(" ")
        account = lab.access.get(token)
        if scheme != "Bearer" or not account or token in lab.expired:
            lab.calls["unauthorized"] += 1
            return self.respond(401, {"code": "UNAUTHORIZED", "description": "Token expired"})
        if url.path in ("/v1.0/users", "/v1.0/groups", "/v1.0/groups/group01/members"):
            if "directory.read" not in lab.scopes[token].split():
                return self.respond(403)
            if url.path == "/v1.0/users":
                return self.respond(200, dict(users=[dict(userId="user01", email="manager@example.test",
                    userName=dict(lastName="김", firstName="담당"),
                    organizations=[dict(orgUnits=[dict(orgUnitId="dept01", orgUnitName="가상행정과")])])]))
            if url.path == "/v1.0/groups":
                return self.respond(200, dict(groups=[dict(groupId="group01",groupName="가상실무단")]))
            return self.respond(200, dict(members=[dict(type="USER",id="user01")]))
        if url.path in ("/v1.0/users/me/contacts", "/v1.0/users/me/contact-tags"):
            if "contact.read" not in lab.scopes[token].split():
                return self.respond(403)
            key = "contacts" if url.path.endswith("contacts") else "contactTags"
            data = lab.contacts[account] if key == "contacts" else lab.tags[account]
            if "contactTagId" in args:
                data = [r for r in data if args["contactTagId"] in r["contactTagIds"]]
            index = int(args.get("cursor", "0"))
            lab.calls[key] += 1
            if index and lab.directory_fault == "fail":
                return self.respond(500)
            end = index + lab.page_size
            cursor = str(end) if end < len(data) else None
            if index and lab.directory_fault == "loop":
                cursor = str(index)
            return self.respond(200, {key:data[index:end], "responseMetaData":{"nextCursor":cursor}})
        if not url.path.startswith(_MAIL):
            return self.respond(404)
        path = url.path.removeprefix(_MAIL)
        messages = lab.mail[account].copy()
        if path == "mailfolders":
            lab.calls["folders"] += 1
            return self.respond(200, {"mailFolders": [
                dict(folderId=i, folderType="S", folderName=name, parentFolderId=-1, folderDepth=0,
                     unreadMailCount=0, mailCount=sum(m["folderId"] == i for m in messages.values()), usage=0)
                for i, name in enumerate(_FOLDERS)
            ]})
        folder = re.fullmatch(r"mailfolders/([01])/children", path)
        if folder or path == "search":
            return self.listing(lab, messages, args, int(folder[1]) if folder else None)
        if match := re.fullmatch(r"(\d+)/attachments/(\d+)", path):
            key, aid = map(int, match.groups())
            if key not in messages or messages[key]["file"]["attachmentId"] != aid:
                return self.respond(404)
            lab.calls["attachment"] += 1
            lab.downloads.append((key, aid))
            if key in lab.limited:
                lab.limited.remove(key)
                lab.calls["429"] += 1
                return self.respond(429, dict(code="TOO_MANY_REQUESTS", description="API rate limit exceeded"),
                                    **{"rateLimit-remaining": "0", "rateLimit-reset": str(lab.rate_delay)})
            if key in lab.broken:
                lab.calls["broken"] += 1
                return self.respond(404)
            item = messages[key]
            return self.respond(200, dict(filename=item["file"]["filename"],
                                          data=base64.b64encode(item["data"]).decode()))
        if not path.isdecimal() or int(path) not in messages:
            return self.respond(404)
        lab.calls["detail"] += 1
        item = messages[int(path)]
        mail = {k: v for k, v in _summary(item).items() if k not in ("attachCount", "isImportant")}
        mail.update(status=4 + 256 * item["folderId"] + (4096 if item["file"]["attachmentId"] == -1 else 0),
                    body=item["body"], cc=[], bcc=[], charset="UTF-8")
        threads = []
        if args.get("hasThreads") == "true":
            count = int(args.get("threadCount", "5"))
            if not 0 <= count <= 400:
                return self.respond(400)
            threads = [_summary(m) for m in reversed(messages.values())
                       if m["thread"] == item["thread"] and m != item][:count]
            lab.threads.append(len(threads))
        self.respond(200, dict(mail=mail, attachments=[item["file"]], threads=threads))

    def listing(self, lab, messages, args, folder):
        search = folder is None
        if search:
            folder = int(args.get("folderId", "-1"))
            query = args.get("query", "").strip()
            count = int(args.get("count", "100"))
            if not query or not 1 <= count <= 500:
                return self.respond(400)
            lab.calls["search"] += 1
        else:
            count = int(args.get("count", "30"))
            if not 5 <= count <= 200:
                return self.respond(400)
            if args.get("searchFilterType") == "attach":
                lab.calls["attachment_list"] += 1
        rows = sorted((m for m in messages.values() if folder in (-1, m["folderId"])),
                      key=lambda m: m["receivedTime"], reverse=True)
        if search:
            rows = [m for m in rows if query in m["subject"] or query in m["file"]["filename"]]
        elif args.get("isUnread", "false") != "false":
            rows = []
        if not rows:
            return self.respond(200, dict(mails=[])) if search else self.respond(204)
        cursor = args.get("cursor")
        start = lab.cursors[cursor] if cursor else 0
        stop = start + min(count, lab.page_size)
        mails = []
        for m in rows[start:stop]:
            summary = _summary(m)
            if search:
                summary = {k: v for k, v in summary.items() if k not in ("to", "isImportant", "attachCount")}
                summary["attachList"] = [{k: m["file"][k] for k in ("attachmentId", "filename")}]
            mails.append(summary)
        meta = {}
        if stop < len(rows):
            token = secrets.token_urlsafe(12) + "+/=="
            lab.cursors[token] = stop
            meta["nextCursor"] = token
        body = dict(mails=mails, responseMetaData=meta)
        if not search:
            body.update(folderName=_FOLDERS[folder], totalCount=len(rows), listCount=len(mails), unreadCount=0)
            lab.pages.append((folder, bool(cursor), [m["mailId"] for m in mails]))
            if folder == 0 and not cursor and lab.before_page:
                hook, lab.before_page = lab.before_page, None
                hook()
        self.respond(200, body)


def _summary(item):
    return {k: v for k, v in item.items() if k not in ("file", "data", "thread", "body")}


class WorksLab:
    """Start the local fixture, then call configure with the Galpi HTTPS origin."""

    env = "GALPI_COLLECTION_WORKS_FILE"

    def __init__(self):
        self.account = "manager@example.org"
        self.client = secrets.token_urlsafe(18)
        self.secret = secrets.token_urlsafe(32)
        self.codes, self.access, self.refresh = {}, {}, {}
        self.expired, self.limited, self.broken = set(), set(), set()
        self.mail = defaultdict(dict)
        self.files, self.cursors = {}, {}
        self.contacts, self.tags = defaultdict(list), defaultdict(list)
        self.directory_fault = ""
        self.throttle = set()
        self.sent, self.scopes, self.reject, self.drop = [], {}, set(), set()
        self.calls = Counter()
        self.downloads, self.pages, self.threads = [], [], []
        self.before_page = None
        self.rate_delay = 1
        self.rotate = True
        self.page_size = 12
        self.server = None

    def __enter__(self):
        self.previous = os.environ.pop(self.env, None)
        self.temp = tempfile.TemporaryDirectory(prefix="galpi-collection-works-")
        try:
            root = Path(self.temp.name)
            self.path = root / "works.json"
            self.ca = str(root / "lab.pem")
            key = root / "key.pem"
            subprocess.run([
                qa_tool("openssl"), "req", "-newkey", "rsa:2048", "-nodes", "-x509", "-days", "1",
                "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1,DNS:localhost",
                "-keyout", str(key), "-out", self.ca,
            ], check=True, capture_output=True)
            self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            self.context.load_cert_chain(self.ca, key)
            self.start()
            return self
        except Exception:
            self.__exit__()
            raise

    def __exit__(self, *_):
        self.stop()
        self.temp.cleanup()
        if self.previous is None:
            os.environ.pop(self.env, None)
        else:
            os.environ[self.env] = self.previous

    def start(self, port=0):
        self.server = ThreadingHTTPServer(("127.0.0.1", port), _Handler)
        self.server.lab = self
        self.server.socket = self.context.wrap_socket(self.server.socket, server_side=True)
        self.base = f"https://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True)
        self.thread.start()

    def stop(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.thread.join()
            self.server = None

    def restart(self):
        port = self.server.server_port
        self.stop()
        self.start(port)

    def configure(self, host):
        self.redirect = host + "/work/collections/works/callback"
        self.settings = dict(client_id=self.client, client_secret=self.secret,
                             key=base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
                             authorize_url=self.base + _AUTH + "authorize", token_url=self.base + _AUTH + "token",
                             mail_url=self.base + _MAIL.rstrip("/"), bigfile_url=self.base + "/download",
                             ca=self.ca, environment="lab", redirect_uri=self.redirect)
        self.path.touch(mode=0o600)
        self.path.write_text(json.dumps(self.settings))
        os.environ[self.env] = str(self.path)
        return self.path

    def add(self, mail_id, when, subject, data, *, author=None, recipients=(), thread=None, limited=False):
        manager = dict(name="김하늘", email=self.account)
        name = (author[0] + "_" if author else "") + "교육실적.hwpx"
        attachment = dict(attachmentId=-1 if limited else 1, filename=name, size=len(data),
                          contentType="application/hwp+zip", contentDisposition="attachment")
        if limited:
            fid = secrets.token_urlsafe(16) + "/+==&rl=123"
            until = datetime.now(timezone.utc) + timedelta(days=-1 if limited == "expired" else 1)
            attachment.update(bigFileExpireTime=until.isoformat(timespec="seconds"), bigFileFid=fid)
            self.files[fid] = mail_id, data
        stamp = when.isoformat(timespec="seconds")
        self.mail[self.account][mail_id] = dict(
            mailId=mail_id, folderId=0 if author else 1, status="Read", subject=subject,
            sentTime=stamp, receivedTime=stamp, size=len(data) + 1024, attachCount=1,
            isImportant=False, useForwarding=True, securityLevel="General",
            **{"from": dict(name=author[0], email=author[1]) if author else manager},
            to=[manager] if author else [dict(name=n, email=a) for n, a in recipients],
            body="제출합니다." if author else "<p>첨부 서식을 작성해 주세요.</p><p>제출 기한 2027-01-08</p>",
            thread=thread or mail_id, file=attachment, data=data,
        )
        return mail_id
