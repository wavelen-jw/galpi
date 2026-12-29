"""Insert reviewed personal memories. The pasted transcript stays in the browser."""
import unicodedata
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .backend.store import now, uid


ORIGIN = "가져온 기억 · "
# The source category survives a change of usage or workspace. Only a
# standing request starts as a preference unless the user explicitly opts in.
EDITED = " · 직접 수정"
SECTIONS = {
    1: ("fact", "기본 정보"),
    2: ("fact", "관심사와 선호"),
    3: ("fact", "인간관계"),
    4: ("progress", "일정·프로젝트·계획"),
    5: ("preference", "요청 사항"),
}


class Item(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)
    section: int = Field(ge=1, le=5)
    body: str = Field(min_length=1, max_length=4000, pattern=r"^[^\x00]+$")
    workspace: str = Field(default="", max_length=200, pattern=r"^[^\x00]*$")
    usage: Literal["related", "default"] | None = None


class Import(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Source is also visible in the personal context. Never put arbitrary
    # instructions from the source footer or a conversation ID in this field.
    source: Literal["ChatGPT", "Claude", "Gemini", "Grok", "Copilot", "Perplexity", "DeepSeek", "기타"]
    items: list[Item] = Field(min_length=1, max_length=100)


def _key(text):
    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


def metadata(source, kind):
    """Read the service and original category of both old and new imports."""
    if not source or not source.startswith(ORIGIN):
        return None
    service, _, label = source[len(ORIGIN):].removesuffix(EDITED).partition(" · ")
    for section, (_, title) in SECTIONS.items():
        if label == title:
            return dict(source=service, section=section, edited=source.endswith(EDITED),
                        usage="default" if kind == "preference" else "related")


def _existing(db, owner):
    return {(scope, _key(body)) for scope, body in db.execute(
        """SELECT scope,body FROM active_memories
           WHERE owner=? AND kind<>'decision'""", (owner,))}


def edit_source(db, owner, prior, change):
    from .workspace import require_workspace
    source = prior["source"]
    if change.scope != prior["scope"] and change.scope != "global":
        require_workspace(db, owner, change.scope)
    if change.kind not in ("preference", "fact", "progress", prior["kind"]):
        raise HTTPException(422, "invalid_import_usage")
    key = (change.scope, _key(change.body))
    if key != (prior["scope"], _key(prior["body"])) and key in _existing(db, owner):
        raise HTTPException(409, "duplicate_imported_memory")
    if change.body != prior["body"] and not source.endswith(EDITED):
        return source + EDITED
    return source


def save(store, owner, batch: Import):
    from .workspace import require_workspace
    with store.db() as db:
        # Serialize recognition and insertion, including retries from another
        # tab. Do not reactivate disabled memories or modify prior references.
        db.execute("BEGIN IMMEDIATE")
        for workspace in {item.workspace.casefold() for item in batch.items if item.workspace}:
            if workspace == "global":
                raise HTTPException(422, "invalid_workspace_title")
            require_workspace(db, owner, workspace)
        existing = _existing(db, owner)
        rows = []
        stamp = now()
        for item in batch.items:
            scope = item.workspace.casefold() or "global"
            key = (scope, _key(item.body))
            if key in existing:
                continue
            existing.add(key)
            kind, label = SECTIONS[item.section]
            if item.usage == "default":
                kind = "preference"
            elif item.usage == "related" and kind == "preference":
                kind = "fact"
            source = f"{ORIGIN}{batch.source} · {label}"
            rows.append((uid("M"), owner, item.body, scope, source, stamp, kind))
        if rows:
            db.executemany(
                """INSERT INTO memories(id,owner,body,scope,source,confirmed,active,updated,kind)
                   VALUES(?,?,?,?,?,1,1,?,?)""", rows)
    if rows and (index := getattr(store, "history_index", None)):
        index.submit_memories(owner)
    return {"added": len(rows), "skipped": len(batch.items) - len(rows)}
