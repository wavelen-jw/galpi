"""Private practice desk. No source, turn, index, team, invitation or memory records.

Only edits live here. Static examples are shared constants. Keep this small
and bounded like other account settings, and never include bodies in /me.
"""
import json
import secrets
from functools import lru_cache
from urllib.parse import quote
from typing import Annotated, Literal, TypedDict

from fastapi import HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field

from .web_access import key


SAMPLES = (
    dict(title="시범 운영 계획", body="공공도서관 야간 개방 시범 운영\n\n평일 퇴근 후에도 도서관을 이용할 수 있도록 개방 시간을 오후 6시에서 9시로 연장합니다.\n기간은 4월부터 6월까지이며 시립 도서관 세 곳이 참여합니다."),
    dict(title="만족도 조사", body="응답자 200명 중 174명이 만족했습니다.\n추가 요청으로 야간 귀가 안내와 좌석 확대가 있었습니다."),
    dict(title="예산 집행 내역", body="편성액 1,200만 원\n집행액 960만 원\n잔액 240만 원"),
)


@lru_cache(maxsize=len(SAMPLES))
def sample_file(index):
    from .onedit.reading import render
    sample = SAMPLES[index]
    return render("[가상 예시] " + sample["title"] + "\n" + sample["body"])


def present(state):
    return dict(state, samples=SAMPLES if state["installed"] else ())


def _key(uid):
    return key("practice-v1", uid)


def provision(db, uid):
    db.execute("INSERT OR IGNORE INTO settings(name,value) VALUES(?,?)", (_key(uid), "1"))


def enabled(db, uid):
    row = db.execute("SELECT substr(value,1,1) FROM settings WHERE name=?", (_key(uid),)).fetchone()
    return row is None or row[0] == "1"


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["install", "keep", "erase", "save", "remove"]
    revision: str = Field(max_length=32)
    id: str = Field(default="", max_length=32)
    title: str = Field(default="", max_length=80)
    body: str = Field(default="", max_length=12000)


class PracticeState(TypedDict):
    revision: str
    documents: list[dict[str, str | bool]]
    installed: bool


def load(db, uid) -> tuple[str, PracticeState]:
    row = db.execute("SELECT value FROM settings WHERE name=?", (_key(uid),)).fetchone()
    raw = row[0] if row else "1"
    state: PracticeState = json.loads(raw[1:]) if len(raw) > 1 else PracticeState(
        revision="", documents=[], installed=True)
    state["installed"] = raw.startswith("1")
    return raw, state


def change(db, uid, c):
    db.execute("BEGIN IMMEDIATE")
    db.execute("INSERT OR IGNORE INTO settings(name,value) VALUES(?,?)", (_key(uid), "1"))
    raw, state = load(db, uid)
    docs = state["documents"]
    if state["revision"] != c.revision:
        raise HTTPException(409, "practice_changed")
    if c.action == "install":
        state["installed"] = True
    elif c.action in ("keep", "erase"):
        state["installed"] = False
        if c.action == "keep":
            for doc in docs:
                doc["kept"] = True
        else:
            # A later uninstall cannot erase an earlier archive.
            docs[:] = [doc for doc in docs if doc.get("kept")]
    else:
        doc = next((d for d in docs if d["id"] == c.id), None)
        if c.id and not doc:
            raise HTTPException(404)
        if c.action == "remove":
            if not doc:
                raise HTTPException(422)
            docs.remove(doc)
        else:
            if not c.title.strip() or not c.body.strip() or "\0" in c.title + c.body:
                raise HTTPException(422)
            if not doc:
                if not state["installed"]:
                    raise HTTPException(409)
                if len(docs) >= 20:
                    raise HTTPException(413)
                created: dict[str, str | bool] = {"id": secrets.token_hex(12)}
                docs.insert(0, created)
                doc = created
            doc.update(title=c.title.strip(), body=c.body)
    state["revision"] = secrets.token_hex(12)
    updated = ("1" if state["installed"] else "0") + json.dumps(state, ensure_ascii=False)
    if not db.execute("UPDATE settings SET value=? WHERE name=? AND value=?",
                      (updated, _key(uid), raw)).rowcount:
        raise HTTPException(409, "practice_changed")
    return state


def install(routes, store, user_auth):
    @routes.get("/experience")
    def read_experience(uid: Annotated[str, user_auth]):
        with store.db() as db:
            return present(load(db, uid)[1])

    @routes.post("/experience")
    def update_experience(edit: Change, uid: Annotated[str, user_auth]):
        with store.db() as db:
            return present(change(db, uid, edit))

    @routes.get("/experience/sample/{index}")
    def example(index: int, uid: Annotated[str, user_auth]):
        with store.db() as db:
            if not 0 <= index < len(SAMPLES) or not enabled(db, uid):
                raise HTTPException(404)
        filename = quote("온AI 예시 " + SAMPLES[index]["title"] + ".hwpx")
        return Response(sample_file(index), media_type="application/octet-stream", headers={
            "Cache-Control": "private, no-store",
            "Content-Disposition": f"attachment; filename=sample.hwpx; filename*=UTF-8''{filename}",
        })
