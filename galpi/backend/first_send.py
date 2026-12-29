"""Short-lived receipts for an approved member's opening message."""
from dataclasses import dataclass
import json
import re

from fastapi import HTTPException
from fastapi.responses import Response

from .store import digest, dump, now

WINDOW = 86400


@dataclass(frozen=True)
class Opening:
    name: str
    signature: str
    issued: int

    @classmethod
    def identify(cls, token, owner, provider, params):
        if not re.fullmatch(r"[0-9]{10}-[a-f0-9]{32}", token):
            raise HTTPException(422, "invalid_request_id")
        issued = int(token[:10])
        # Bind omitted fields as well: some options infer defaults only when absent.
        data = [token, owner, owner.model, provider, params.model_dump(exclude_unset=True)]
        signature = digest(json.dumps(data, sort_keys=True).encode())
        return cls("first.send." + token[:10] + "." + digest(token.encode()), signature, issued)

    def existing(self, db, owner, one):
        # Called under the same namespace write lock as chat and turn creation.
        # Expired keys cannot create new chats even after a receipt was pruned.
        if abs(now() - self.issued) > WINDOW:
            raise HTTPException(409, "expired_request_id")
        row = db.execute("SELECT value FROM settings WHERE name=?", (self.name,)).fetchone()
        if not row:
            return None
        signature, chat, turn = json.loads(row[0])
        if signature != self.signature:
            raise HTTPException(409, "request_mismatch")
        one(db, "chats", chat, owner)
        status = one(db, "turns", turn, owner)["status"]
        # Return only the acceptance and status. The normal authenticated GET
        # loads the current transcript and follows a still-running request.
        frames = (("start", turn), ("done", {"turn": turn, "status": status}))
        return Response("".join("data: " + dump(dict(type=k, value=v)) + "\n\n" for k, v in frames),
                        media_type="text/event-stream", headers={
                            "Cache-Control": "no-store", "X-Galpi-Chat": chat, "X-Galpi-Turn": turn})

    def save(self, db, chat, turn):
        db.execute("INSERT INTO settings(name,value) VALUES(?,?)",
                   (self.name, dump([self.signature, chat, turn])))
