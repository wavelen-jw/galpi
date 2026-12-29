"""Synthetic notes behind an assumed internal OAuth broker. No live vendor endpoints."""
from base64 import b64encode
import json
from pathlib import Path
import re
import time
from urllib.parse import parse_qsl

import httpx

from tests.galpi.test_institution_oauth import Portal

AUDIENCE = "https://notes.internal"


def _notes(user):
    common = dict(userId=user, workspaceId="org-A", createdTime="2026-12-20T10:00:00+09:00",
                  updatedTime="2026-12-20T10:20:00+09:00", audioDuration=10000)
    first = "전체 확대는 보류합니다." if user == "staff" else "다른 사용자 전용 발언입니다."
    return {
        "note-1": dict(**common, noteId="note-1", title="시범 운영 회의",
                       attendees=[
                           dict(attendeeId="speaker-1", attendeeName="김진행", userId=user),
                           dict(attendeeId="speaker-2", attendeeName="이검토", userId=None),
                           dict(attendeeId="speaker-3", attendeeName="attendee-only", userId=None),
                       ],
                       summaries=[dict(text="summary-only")],
                       scripts=[
                           dict(blockId="block-only-1", startOffset=123, endOffset=2345,
                                attendeeId="speaker-1", attendeeName="김진행", text=first),
                           dict(blockId="block-only-2", startOffset=2500, endOffset=6789,
                                attendeeId="speaker-2", attendeeName="이검토",
                                text="두 부서만  검토해 주세요.\n금요일까지 보고합니다."),
                           dict(blockId="block-only-3", startOffset=7000, endOffset=8123,
                                attendeeId=None, attendeeName=None, text="네, 확인했습니다."),
                       ]),
        "note-2": dict(**common, noteId="note-2", title="시설 점검 회의",
                       attendees=[], summaries=[],
                       scripts=[dict(blockId="block-only-4", startOffset=0, endOffset=2000,
                                     attendeeId=None, attendeeName=None,
                                     text="미선택 녹취록 전용 발언입니다.")]),
    }


class ClovaPortal(Portal):
    """The broker maps each OIDC subject to that member's enterprise user ID."""

    def __init__(self):
        super().__init__()
        # Equal note IDs for different users expose accidental cache sharing.
        self.data = {user: _notes(user) for user in ("staff", "other")}
        self.calls = []
        self.oauth_calls = []
        self.refresh_access = {}
        self.status = 200
        self.page_size = 20

    def config(self, directory, addresses):
        path = Path(super().config(directory, addresses))
        cfg = json.loads(path.read_text())
        for op in ("authorize", "token", "revoke"):
            cfg["endpoints"][op] = self.issuer + "/oauth2/v2.0/" + op
        cfg["resources"]["records"] = dict(label="클로바노트", scope="ainote.read", protocol="works-clovanote",
                                            audience=AUDIENCE, endpoints=addresses)
        path.write_text(json.dumps(cfg))
        return str(path)

    def issue(self, args, subject="staff"):
        self.oauth_calls.append("authorize")
        if "ainote.read" in args["scope"].split():
            assert set(args["scope"].split()) == {"openid", "ainote.read"}
            assert "resource" not in args
        return super().issue(args, subject)

    def handle(self, req):
        """One test issuer fronts Galpi sign-in and enterprise-style member delegation."""
        assert req.url.copy_with(path="", query=None) == httpx.URL(self.issuer)
        op = req.url.path.rsplit("/", 1)[-1]
        assert op in {"jwks", "introspect", "token", "revoke"}
        self.oauth_calls.append(op)
        assert req.url.path == ("/oauth2/v2.0/" if op in {"token", "revoke"} else "/") + op
        assert req.method == ("GET" if op == "jwks" else "POST")
        assert not req.url.query
        data = dict(parse_qsl(req.content.decode()))
        if op == "jwks":
            return super().handle(req)
        assert req.headers["content-type"].startswith("application/x-www-form-urlencoded")
        if op == "revoke":
            assert data.get("token_type_hint") in {"refresh_token", "access_token"}
        member = False
        if op == "token":
            if data["grant_type"] == "authorization_code":
                flow = self.codes.get(data["code"])
            else:
                assert data["grant_type"] == "refresh_token"
                flow = self.refresh.get(data["refresh_token"])
            if not flow:
                return httpx.Response(400, json={"error": "invalid_grant"})
            member = "ainote.read" in flow[0]["scope"].split()
        elif op == "introspect":
            # The institution login supports introspection. The notes API does not.
            assert self.tokens.get(data["token"], {}).get("aud") != AUDIENCE
        if member:
            assert "resource" not in data and "authorization" not in req.headers
            if data.get("client_id") != "galpi" or data.get("client_secret") != self.secret:
                return httpx.Response(400, json={"error": "invalid_client"})
        elif op != "revoke" or "authorization" in req.headers:
            basic = b64encode(("galpi:" + self.secret).encode()).decode()
            if req.headers.get("authorization") != "Basic " + basic:
                return httpx.Response(401)
        status, result = self.respond(op, data)
        if status == 200 and member:
            access = result["access_token"]
            grant = self.tokens[access]
            grant.update(aud=AUDIENCE, exp=int(time.time()) + 3600)
            result.update(expires_in="3600", scope=grant["scope"])
            self.refresh_access[result["refresh_token"]] = access
            if "refresh_token" in data:
                previous = self.refresh_access.pop(data["refresh_token"], None)
                self.tokens.pop(previous, None)
        if status == 200 and op == "revoke" and data["token_type_hint"] == "refresh_token":
            self.tokens.pop(self.refresh_access.pop(data["token"], None), None)
        return httpx.Response(status, json=result)

    def notes(self, req):
        """httpx.MockTransport handler. Retain no headers, search queries or bodies."""
        self.calls.append(req.url.path)
        assert req.method == "GET" and not req.content
        assert req.url.copy_with(path="", query=None) == httpx.URL(AUDIENCE)
        assert "cookie" not in req.headers
        scheme, _, token = req.headers.get("authorization", "").partition(" ")
        grant = self.tokens.get(token)
        if (scheme != "Bearer" or not grant or not grant["active"] or grant["exp"] <= time.time()):
            return httpx.Response(401)
        match = re.fullmatch(r"/v1\.0/users/([^/]+)/ainote/(search|notes)(?:/([^/]+))?", req.url.path)
        if not match:
            return httpx.Response(404)
        user, method, note_id = match.groups()
        scopes = set(grant["scope"].split()) - {"openid", "offline_access"}
        if (grant["sub"] != user or user not in self.data or grant["aud"] != AUDIENCE
                or grant["client_id"] != "galpi" or scopes != {"ainote.read"}):
            return httpx.Response(403)
        if self.status != 200:
            return httpx.Response(self.status, json={"message": "private-error"})
        notes = self.data[user]
        if note_id:
            assert method == "notes" and not req.url.query
            return httpx.Response(200, json=notes[note_id]) if note_id in notes else httpx.Response(404)

        params = req.url.params
        assert params.get("count") == "20"
        assert set(params) <= {"count", "query", "cursor", "startTime", "endTime"}
        query = params.get("query", "")
        assert (method == "search" and query.strip()) or (method == "notes" and "query" not in params)
        rows = [{k: v for k, v in note.items() if k not in {"scripts", "attendees", "summaries"}}
                for note in notes.values() if query in note["title"]
                or any(query in line["text"] for line in note["scripts"])
                or any(query in person["attendeeName"] for person in note["attendees"])]
        cursor = params.get("cursor")
        if cursor is not None and cursor != "cursor-1":
            return httpx.Response(400)
        start = 1 if cursor else 0
        end = start + self.page_size
        meta = {"nextCursor": "cursor-1"} if end < len(rows) else {}
        return httpx.Response(200, json={"notes": rows[start:end], "responseMetaData": meta})
