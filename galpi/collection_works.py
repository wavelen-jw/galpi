"""Read-only NAVER WORKS Mail REST mapping. No access tokens or raw MIME required."""

import base64
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from html import unescape
import re

from . import collection_messages as messages
from .backend.extraction import MAX_UPLOAD, valid_empty_hwpx
from .backend.store import digest, now


INBOX = 0
SENT = 1


class WorksError(Exception):
    """Only safe, actionable messages may cross the provider boundary."""


@contextmanager
def _mapping():
    try:
        yield
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        raise WorksError("네이버웍스 메일 정보를 확인할 수 없습니다. 다시 확인해 주세요.") from None


def _stamp(value):
    try:
        dt = datetime.fromisoformat(value)
        if dt.tzinfo:
            return int(dt.timestamp())
    except (TypeError, ValueError, OverflowError, OSError):
        pass
    return 0


def _mail_id(value):
    if type(value) is not int or not 0 < value < 2**63:
        raise ValueError("mail_message")
    return value


def _recipients(mail):
    contacts = {}
    for field in ("to", "cc", "bcc"):
        for address in mail.get(field, []):
            email = messages.clean(address["email"]).casefold()
            if email:
                contacts[email] = contacts.get(email) or messages.clean(address.get("name"))
    return [dict(email=email, name=name or email) for email, name in contacts.items()]


@dataclass(frozen=True, repr=False)
class _Attachment:
    key: str
    name: str
    size: int
    expires: int | None = None
    fid: str = ""

    def describe(self):
        info: dict = dict(id=self.key, name=self.name)
        if self.expires is not None:
            info.update(expires=self.expires, expired=self.expires <= now())
        return info

    def read(self, get, bigfile, mail_id):
        if type(self.size) is not int or not 0 < self.size <= MAX_UPLOAD:
            raise ValueError("attachment")
        if self.expires is not None:
            if not self.fid or self.expires <= now():
                raise WorksError(
                    "기한부 HWPX 첨부의 다운로드 기한이 지났거나 다운로드 정보를 확인할 수 없습니다."
                )
            data = bigfile(self.fid)
        else:
            result = get(f"/{_mail_id(mail_id)}/attachments/{self.key}")
            if _filename(result["filename"]) != self.name:
                raise ValueError("attachment")
            data = base64.b64decode(result["data"], validate=True)
        if not isinstance(data, bytes) or len(data) != self.size or not valid_empty_hwpx(data):
            raise ValueError("attachment")
        return data


def _filename(value):
    clean = re.sub(r"[\\/\x00-\x1f]", "_", messages.clean(value))
    stem = clean[:-5] if clean.lower().endswith(".hwpx") else clean
    return (stem[:185] or "서식") + ".hwpx"


def _parts(detail):
    seen = set()
    for part in detail["attachments"]:
        number = part["attachmentId"]
        if number == -2 or part.get("contentDisposition") == "inline":
            continue
        filename = messages.clean(part["filename"])
        if not filename.lower().endswith(".hwpx") and part.get("contentType") != "application/hwp+zip":
            continue
        name = _filename(filename)
        if type(number) is not int or (number != -1 and number <= 0):
            raise ValueError("attachment")
        if number == -1 or part.get("bigFileFid") or part.get("bigFileExpireTime"):
            # All timed attachments use -1. Keep the per-file capability out of the UI and DB.
            fid = part.get("bigFileFid") or ""
            key = "timed-" + digest(fid.encode())
            file = _Attachment(key, name, part["size"], _stamp(part.get("bigFileExpireTime")), fid)
        else:
            file = _Attachment(str(number), name, part["size"])
        if file.key in seen:
            raise ValueError("attachment")
        seen.add(file.key)
        yield file


def _summary(mail, folder) -> dict:
    if mail["folderId"] != folder:
        raise WorksError("선택한 메일이 해당 메일함에 없습니다.")
    address = mail["from"]
    sender = messages.clean(address["email"]).casefold()
    if not sender:
        raise ValueError("sender")
    return dict(
        id=str(_mail_id(mail["mailId"])),
        title=messages.clean(mail["subject"]),
        time=_stamp(mail["sentTime"]),
        sender=sender,
        label=messages.clean(address.get("name")),
    )


class Works:
    """One account, scoped to one operation. Opaque cursors are local to a listing."""

    def __init__(self, get, bigfile):
        self._get = get
        self._bigfile = bigfile
        self._files = {}

    def _pages(self, folder, query=""):
        with _mapping():
            folders = self._get("/mailfolders")["mailFolders"]
            if not any(f["folderType"] == "S" and f["folderId"] == folder for f in folders):
                raise WorksError("네이버웍스 기본 메일함을 찾지 못했습니다.")
        if query:
            path = "/search"
            params = dict(folderId=folder, query=query, previewMode="attachment", count=200)
        else:
            path = f"/mailfolders/{folder}/children"
            params = dict(
                searchFilterType="attach" if folder == INBOX else "all", isUnread="false", count=200
            )
        cursors, seen = set(), set()
        while True:
            with _mapping():
                response = self._get(path, dict(params))
                if not isinstance(response["mails"], list):
                    raise ValueError("mail_list")
                rows = []
                for mail in response["mails"]:
                    item = _summary(mail, folder)
                    if query:
                        # /search can wrap hits in <mark> tags.
                        item["title"] = re.sub(r"</?mark>", "", item["title"], flags=re.I)
                    if item["id"] not in seen:
                        rows.append(item)
                        seen.add(item["id"])
                cursor = response.get("responseMetaData", {}).get("nextCursor")
            yield rows
            if cursor is None or cursor == "":
                return
            if not isinstance(cursor, str) or cursor in cursors:
                raise WorksError("네이버웍스 메일 목록을 끝까지 확인하지 못했습니다. 다시 확인해 주세요.")
            cursors.add(cursor)
            params["cursor"] = cursor

    def sent(self, query=""):
        return [
            dict(id=item["id"], title=item["title"], time=item["time"])
            for page in self._pages(SENT, query.strip())
            for item in page
        ]

    def inbox(self, request_id):
        # A request's thread is bounded. Search also requires keywords and defaults
        # to a one-year window. Scan attachment pages independently of both.
        yield from self._pages(INBOX)

    def detail(self, mail_id, *, sent=True):
        with _mapping():
            if not re.fullmatch(r"[1-9][0-9]{0,18}", mail_id):
                raise ValueError("mail_id")
            number = _mail_id(int(mail_id))
            params = dict(hasThreads="true", threadCount=400) if sent else None
            result = self._get(f"/{number}", params)
            mail = result["mail"]
            item = _summary(mail, SENT if sent else INBOX)
            if item["id"] != mail_id or not isinstance(result["attachments"], list):
                raise ValueError("mail_detail")
            if sent and not item["time"]:
                raise WorksError("요청 메일의 발송 시각을 확인할 수 없습니다.")
            files = {f.key: f for f in _parts(result)}
            self._files[mail_id] = files
            item.update(
                files=[f.describe() for f in files.values()],
                threads=[
                    str(_mail_id(t["mailId"])) for t in result.get("threads", []) if t["folderId"] == INBOX
                ],
            )
            if sent:
                body = unescape(re.sub("<[^>]*>", " ", mail["body"]))
                item.update(
                    # Stable content proof for reauthorization, never retain or send the body to the UI.
                    body_hash=digest(mail["body"].encode()),
                    link_hashes={digest(url.encode()) for url in re.findall(
                        r"https?://[^\s<>\"']+/#join=[A-Za-z0-9_.-]+",body)},
                    deadline=messages.deadline(item["title"], body, item["time"]),
                    recipients=_recipients(mail),
                )
            return item

    @staticmethod
    def header(detail, spec, threaded):
        return messages.identify_fields(
            spec,
            detail["title"],
            detail["sender"],
            detail["label"],
            detail["time"],
            detail["id"],
            threaded,
            filenames=[file["name"] for file in detail.get("files", [])],
        )

    def attachment(self, mail_id, file):
        try:
            part = self._files[mail_id][file["id"]]
            return part.read(self._get, self._bigfile, int(mail_id))
        except (KeyError, TypeError, ValueError):
            raise WorksError("HWPX 첨부를 읽지 못했습니다. 다시 확인해 주세요.") from None
