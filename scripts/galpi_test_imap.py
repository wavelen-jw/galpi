"""Loopback-only IMAP/TLS fixture. It accepts synthetic mail in memory and never sends mail."""

from contextlib import suppress
from email import policy
from email.message import EmailMessage
import json
import os
from pathlib import Path
import re
import secrets
import socket
import socketserver
import ssl
import subprocess
import tempfile
import threading

if __package__:
    from .qa_tools import qa_tool
else:
    from qa_tools import qa_tool


_ENV = "GALPI_COLLECTION_IMAP_FILE"
_FOLDERS = {b'"INBOX"': "inbox", b'"&vPSwuA- &07jJwNVo- &- &x5C4zA-"': "sent"}


class _Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


class _IMAP(socketserver.BaseRequestHandler):
    def handle(self):
        lab = self.server.lab
        self.request.settimeout(15)
        self.request.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        with suppress(OSError), lab.context.wrap_socket(self.request, server_side=True) as tls:
            with lab.lock:
                lab.clients.add(tls)
            try:
                with tls.makefile("rb") as stream:
                    self.exchange(lab, stream, tls.sendall)
            finally:
                with lab.lock:
                    lab.clients.discard(tls)

    def exchange(self, lab, stream, send):
        send(b"* OK Synthetic IMAP ready\r\n")
        authorized = False
        folder = None
        while line := stream.readline(8192):
            tag, _, command = line.rstrip(b"\r\n").partition(b" ")
            ok = tag + b" OK done\r\n"
            if command == b"CAPABILITY":
                lab.commands.append("CAPABILITY")
                send(b"* CAPABILITY IMAP4rev1\r\n" + ok)
            elif command.startswith(b"LOGIN "):
                lab.commands.append("LOGIN")
                authorized = secrets.compare_digest(command, lab.login)
                send(ok if authorized else tag + b" NO login failed\r\n")
            elif command == b"LOGOUT":
                lab.commands.append("LOGOUT")
                send(b"* BYE session ended\r\n" + ok)
                return
            elif authorized and command.startswith(b"EXAMINE "):
                lab.commands.append("EXAMINE")
                folder = _FOLDERS.get(command[8:])
                if not folder:
                    send(tag + b" NO unknown mailbox\r\n")
                    continue
                with lab.lock:
                    count = len(lab.messages[folder])
                    validity = lab.validity[folder]
                send(f"* {count} EXISTS\r\n* OK [UIDVALIDITY {validity}] stable\r\n".encode()
                     + tag + b" OK [READ-ONLY] examined\r\n")
            elif folder and (match := re.fullmatch(rb"UID SEARCH UID (\d+):\*", command)):
                lab.commands.append("UID SEARCH")
                with lab.lock:
                    ids = sorted(lab.messages[folder])
                    callback = lab.hooks.pop(folder, None)
                # IMAP ranges are inclusive even when the endpoints are reversed.
                start = min(int(match[1]), ids[-1]) if ids else 0
                matches = b"".join(b" " + str(i).encode() for i in ids if i >= start)
                if callback:
                    callback()
                send(b"* SEARCH" + matches + b"\r\n" + ok)
            elif folder and (match := re.fullmatch(rb"UID FETCH (\d+) \(UID BODY\.PEEK\[(HEADER)?\]\)", command)):
                lab.commands.append("UID FETCH")
                uid, headers = int(match[1]), bool(match[2])
                with lab.lock:
                    lab.fetches.append((folder, uid, headers))
                    data = lab.messages[folder].get(uid)
                    drop = lab.drop in ((folder, uid, headers), (folder, None, headers))
                    if drop:
                        lab.drop = None
                    sequence = sorted(lab.messages[folder]).index(uid) + 1 if data is not None else 0
                if data is None:
                    send(ok)
                    continue
                if headers:
                    data = re.split(rb"\r?\n\r?\n", data, maxsplit=1)[0] + b"\r\n\r\n"
                marker = f"* {sequence} FETCH (BODY[{'HEADER' if headers else ''}] {{{len(data)}}}\r\n".encode()
                if drop:
                    send(marker + data[:len(data) // 2])
                    return
                send(marker + data + f" UID {uid})\r\n".encode() + ok)
            else:
                # Keep the audit free of literals, addresses, authentication and search text.
                lab.commands.append("REJECTED")
                send(tag + b" BAD unsupported command\r\n")


class IMAPLab:
    """Use as a context manager. configure(workspace_id) connects only the named test user."""

    def __init__(self):
        self.lock = threading.Lock()
        self.clients = set()
        self.messages = {"sent": {}, "inbox": {}}
        self.validity = {"sent": 1001, "inbox": 2001}
        self.commands = []
        self.fetches = []
        self.hooks = {}
        self.drop = None
        self.port = 0
        self.server = None

    def __enter__(self):
        self.previous = os.environ.pop(_ENV, None)
        self.temp = tempfile.TemporaryDirectory(prefix="galpi-collection-imap-")
        try:
            root = Path(self.temp.name)
            self.path = root / "accounts.json"
            key, cert = root / "key.pem", root / "lab.pem"
            subprocess.run([
                qa_tool("openssl"), "req", "-newkey", "rsa:2048", "-nodes", "-x509", "-days", "1",
                "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1,DNS:localhost",
                "-keyout", str(key), "-out", str(cert),
            ], check=True, capture_output=True)
            self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            self.context.load_cert_chain(cert, key)
            password = secrets.token_urlsafe(24)
            self.login = f'LOGIN "manager@example.org" "{password}"'.encode()
            self.start()
            self.settings = dict(host="127.0.0.1", port=self.port, username="manager@example.org",
                                 password=password, sent="보낸 편지함 & 자료", inbox="INBOX", ca=str(cert))
            return self
        except Exception:
            self.__exit__(None, None, None)
            raise

    def __exit__(self, *_):
        self.stop()
        self.temp.cleanup()
        if self.previous is None:
            os.environ.pop(_ENV, None)
        else:
            os.environ[_ENV] = self.previous

    def configure(self, user):
        self.path.touch(mode=0o600)
        self.path.write_text(json.dumps({user: self.settings}, ensure_ascii=False), encoding="utf-8")
        os.environ[_ENV] = str(self.path)
        return self.path

    def start(self):
        if self.server is not None:
            return
        self.server = _Server(("127.0.0.1", self.port), _IMAP)
        self.server.lab = self
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True)
        self.thread.start()

    def stop(self):
        if self.server is None:
            return
        self.server.shutdown()
        with self.lock:
            for conn in self.clients:
                with suppress(OSError):
                    conn.shutdown(socket.SHUT_RDWR)
        self.server.server_close()
        self.thread.join()
        self.server = None

    def restart(self):
        self.stop()
        self.start()

    def append(self, folder: str, message: EmailMessage | bytes) -> int:
        raw = message.as_bytes(policy=policy.SMTP) if isinstance(message, EmailMessage) else message
        with self.lock:
            messages = self.messages[folder]
            uid = max(messages, default=0) + 1
            messages[uid] = raw
            return uid

    def reset(self, folder):
        with self.lock:
            self.messages[folder].clear()
            self.validity[folder] += 1

    def drop_next(self, folder, uid=None, *, headers=False):
        with self.lock:
            self.drop = (folder, uid, headers)

    def after_search(self, folder, callback):
        with self.lock:
            self.hooks[folder] = callback
