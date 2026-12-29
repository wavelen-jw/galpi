"""Insert reviewed personal memories. The pasted transcript stays in the browser."""
import unicodedata
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .backend.store import now, uid


ORIGIN = "가져온 기억 · "
# A preference is a default across unrelated tasks. Only a deliberately
# selected standing request can become one, never a hobby or a relationship.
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


class Import(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Source is also visible in the personal context. Never put arbitrary
    # instructions from the source footer or a conversation ID in this field.
    source: Literal["ChatGPT", "Claude", "Gemini", "Grok", "Copilot", "Perplexity", "DeepSeek", "기타"]
    items: list[Item] = Field(min_length=1, max_length=100)


def _key(text):
    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


def save(store, owner, batch: Import):
    with store.db() as db:
        # Serialize recognition and insertion, including retries from another
        # tab. Do not reactivate disabled memories or modify prior references.
        db.execute("BEGIN IMMEDIATE")
        existing = {_key(row[0]) for row in db.execute(
            """SELECT body FROM active_memories
               WHERE owner=? AND scope='global' AND kind<>'decision'""", (owner,))}
        rows = []
        stamp = now()
        for item in batch.items:
            key = _key(item.body)
            if key in existing:
                continue
            existing.add(key)
            kind, label = SECTIONS[item.section]
            source = f"{ORIGIN}{batch.source} · {label}"
            rows.append((uid("M"), owner, item.body, source, stamp, kind))
        if rows:
            db.executemany(
                """INSERT INTO memories(id,owner,body,scope,source,confirmed,active,updated,kind)
                   VALUES(?,?,?,'global',?,1,1,?,?)""", rows)
    if rows and (index := getattr(store, "history_index", None)):
        index.submit_memories(owner)
    return {"added": len(rows), "skipped": len(batch.items) - len(rows)}
