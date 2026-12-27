"""Read-only, workspace-scoped IMAP access for HWPX collections."""

import base64
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from email import policy
from email.errors import MessageError
from email.message import EmailMessage
from email.parser import BytesHeaderParser, BytesParser
from hashlib import sha256
import imaplib
import json
import os
from pathlib import Path
import re
import ssl
import stat
from typing import Iterator


class MailError(Exception):
    """Only stable codes may escape the adapter, never wire data or login details."""


@dataclass(frozen=True, repr=False)
class _Settings:
    host: str
    port: int
    username: str
    password: str
    sent: str
    inbox: str
    ca: str | None = None

    def identity(self, user: str) -> str:
        # A password or test certificate rotation does not change the UID namespace.
        scope = (user, self.host.lower(), self.port, self.username, self.sent, self.inbox)
        return sha256(json.dumps(scope, separators=(",", ":")).encode()).hexdigest()


def _settings(user: str) -> _Settings | None:
    path = os.getenv("GALPI_COLLECTION_IMAP_FILE")
    if not path:
        return None
    try:
        with Path(path).open(encoding="utf-8") as stream:
            mode = os.fstat(stream.fileno()).st_mode
            if not stat.S_ISREG(mode) or mode & 0o077:
                raise MailError("mail_configuration")
            accounts = json.load(stream)
        if not isinstance(accounts, dict):
            raise MailError("mail_configuration")
        if user not in accounts:
            return None
        config = _Settings(**accounts[user])
        fields = (config.host, config.username, config.password, config.sent, config.inbox)
        if config.ca is not None:
            fields += (config.ca,)
        if (type(config.port) is not int or not 1 <= config.port <= 65535
                or any(not isinstance(v, str) or not v or re.search(r"[\r\n\x00]", v) for v in fields)):
            raise MailError("mail_configuration")
        return config
    except (OSError, ValueError, TypeError, RecursionError):
        raise MailError("mail_configuration") from None


def configured(user: str) -> str | None:
    settings = _settings(user)
    return settings.identity(user) if settings else None


def _quote(value: str) -> str:
    return '"' + value.replace('\\', '\\\\').replace('"', '\\"') + '"'


def _folder(name: str) -> str:
    # IMAP4rev1 mailbox names use modified UTF-7, including the literal '&-'.
    def encode(run: re.Match) -> str:
        data = base64.b64encode(run[0].encode("utf-16-be")).decode("ascii")
        return "&" + data.rstrip("=").replace("/", ",") + "-"

    return _quote(re.sub(r"[^ -~]+", encode, name.replace("&", "&-")))


_ERRORS = (imaplib.IMAP4.error, OSError, ValueError, OverflowError)
_MAX_UID = 2**32 - 1


def _number(value: bytes) -> int:
    if not re.fullmatch(rb"[1-9][0-9]{0,9}", value) or int(value) > _MAX_UID:
        raise MailError("mail_unavailable")
    return int(value)


@dataclass(repr=False)
class Mailbox:
    identity: str
    validity: str
    _client: imaplib.IMAP4_SSL

    def uids(self, after: int = 0) -> list[int]:
        """Take one UID snapshot. A range ending in '*' can include an older last UID."""
        if type(after) is not int or not 0 <= after <= _MAX_UID:
            raise MailError("mail_unavailable")
        if after == _MAX_UID:
            return []
        try:
            response, rows = self._client.uid("SEARCH", "UID", f"{after + 1}:*")
            if response != "OK" or not rows or not all(isinstance(line, bytes) for line in rows):
                raise MailError("mail_unavailable")
            ids = {_number(v) for line in rows for v in line.split()}
            return sorted(uid for uid in ids if uid > after)
        except _ERRORS:
            raise MailError("mail_unavailable") from None

    def message(self, uid: int, headers: bool = False) -> EmailMessage:
        if type(uid) is not int or not 1 <= uid <= _MAX_UID:
            raise MailError("mail_message")
        section = "HEADER" if headers else ""
        try:
            response, rows = self._client.uid("FETCH", str(uid), f"(UID BODY.PEEK[{section}])")
        except _ERRORS:
            raise MailError("mail_unavailable") from None
        # UID may appear either before or after the literal. Never match it
        # against the literal itself, nor against another unsolicited FETCH.
        literals = [(i, row) for i, row in enumerate(rows) if isinstance(row, tuple)]
        if response != "OK" or len(literals) != 1:
            raise MailError("mail_message")
        index, (head, raw) = literals[0]
        tail = rows[index + 1] if index + 1 < len(rows) else None
        if not isinstance(tail, bytes) or not tail.rstrip().endswith(b")"):
            raise MailError("mail_message")
        fields = re.findall(rb"(?:^|[ (])UID ([0-9]+)(?=[ )]|$)", head + b" " + tail, re.I)
        marker = f"BODY[{section}] {{{len(raw)}}}".encode()
        if fields != [str(uid).encode()] or not head.upper().endswith(marker):
            raise MailError("mail_message")
        try:
            parser = BytesHeaderParser if headers else BytesParser
            message = parser(policy=policy.default).parsebytes(raw)
            if not isinstance(message, EmailMessage):
                raise MailError("mail_message")
            return message
        except (MessageError, ValueError, RecursionError, IndexError):
            raise MailError("mail_message") from None


@contextmanager
def mailbox(user: str, folder: str) -> Iterator[Mailbox]:
    config = _settings(user)
    if not config:
        raise MailError("mail_unconfigured")
    if folder not in ("inbox", "sent"):
        raise MailError("mail_configuration")
    client = None
    try:
        try:
            context = ssl.create_default_context(cafile=config.ca)
            client = imaplib.IMAP4_SSL(config.host, config.port, ssl_context=context, timeout=12)
            client.debug = 0
            client.login(_quote(config.username), config.password)
            name = config.sent if folder == "sent" else config.inbox
            response, _ = client.select(_folder(name), readonly=True)
            _, values = client.response("UIDVALIDITY")
            if response != "OK" or len(values) != 1 or not isinstance(values[0], bytes):
                raise MailError("mail_unavailable")
            validity = str(_number(values[0]))
        except _ERRORS:
            raise MailError("mail_unavailable") from None
        yield Mailbox(config.identity(user), validity, client)
    finally:
        if client is not None:
            with suppress(*_ERRORS):
                client.logout()
