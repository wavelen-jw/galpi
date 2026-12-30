"""Read-only projections of WORKS ClovaNote member responses, without network access."""
from datetime import datetime
import hashlib
import json
import re

from .connector_adapter import MAX_BODY, MAX_RESULTS


class NoTranscript(ValueError):
    """A note without any script cannot be attached as a transcript."""


class TranscriptTooLarge(ValueError):
    """The preview and model must receive the same complete transcript."""


def identifier(value) -> str:
    """Only an opaque, single path component can be used as a member/note key."""
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9_.-]{0,255}", value):
        raise ValueError("remote_format")
    return value


def _millis(value):
    if type(value) is not int or not 0 <= value < 2**63:
        raise ValueError("remote_format")
    return value


def _clock(ms):
    seconds, fraction = divmod(ms, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02}.{fraction:03}"


def _time(value):
    if not isinstance(value, str) or not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?"
            r"(?:Z|[+-][0-9]{2}:[0-5][0-9])", value):
        raise ValueError("remote_format")
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        raise ValueError("remote_format") from None


def _label(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 200 or not value.isprintable():
        raise ValueError("remote_format")
    return value


def _metadata(note, user_id, workspace_id) -> dict:
    if (not isinstance(note, dict) or note.get("userId") != user_id
            or note.get("workspaceId") != workspace_id):
        raise ValueError("remote_format")
    key = identifier(note.get("noteId"))
    title = _label(note.get("title"))
    created = _time(note.get("createdTime"))
    updated = _time(note.get("updatedTime"))
    if updated < created or not 0 <= updated.timestamp() < 253402300800:
        raise ValueError("remote_format")
    duration = _millis(note.get("audioDuration"))
    body = f"노트 생성 {created.isoformat(' ')} · 녹음 길이 {_clock(duration)}"
    # Bind to the exact edition, including sub-second changes. No raw IDs in the preview.
    identity = (workspace_id, user_id, key, title, body, updated.isoformat())
    version = hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()
    return dict(title=title, body=body, version=version, updated=int(updated.timestamp()), locator=key)


def parse_list(data, user_id, workspace_id) -> list[dict]:
    """Project list/search identically and reject mixed or oversized pages as a whole."""
    identifier(user_id)
    identifier(workspace_id)
    notes = data.get("notes") if isinstance(data, dict) else None
    if not isinstance(notes, list) or len(notes) > MAX_RESULTS:
        raise ValueError("remote_format")
    rows = [_metadata(note, user_id, workspace_id) for note in notes]
    if len({row["locator"] for row in rows}) != len(rows):
        raise ValueError("remote_format")
    return rows


def parse_attendees(data, user_id, workspace_id, note_id) -> dict:
    """Separate, transient roster. A listed attendee is not necessarily a speaker."""
    row = _metadata(data, identifier(user_id), identifier(workspace_id))
    people = data.get("attendees")
    if (row["locator"] != identifier(note_id) or not isinstance(people,list)
            or len(people)>1000 or any(not isinstance(person,dict) for person in people)):
        raise ValueError("remote_format")
    return dict(title=row["title"], attendees=[_label(p.get("attendeeName")) for p in people])


def parse_note(data, user_id, workspace_id, note_id) -> dict:
    """Keep source order, overlapping turns and verbatim script text. Never use summaries."""
    row = _metadata(data, identifier(user_id), identifier(workspace_id))
    if row["locator"] != identifier(note_id):
        raise ValueError("remote_format")
    scripts = data.get("scripts")
    if not isinstance(scripts, list):
        raise ValueError("remote_format")
    if not scripts:
        raise NoTranscript("empty_transcript")

    seen = set()
    lines = []
    total = 0
    version = hashlib.sha256(row["version"].encode())
    for block in scripts:
        if not isinstance(block, dict):
            raise ValueError("remote_format")
        block_id = identifier(block.get("blockId"))
        start = _millis(block.get("startOffset"))
        end = _millis(block.get("endOffset"))
        if block_id in seen or not start <= end <= data["audioDuration"]:
            raise ValueError("remote_format")
        seen.add(block_id)
        attendee = block.get("attendeeId")
        if attendee is not None:
            identifier(attendee)
        name = block.get("attendeeName")
        speaker = "화자 미상" if name is None or name == "" else _label(name)
        text = block.get("text")
        if (not isinstance(text, str) or not text.strip()
                or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]", text)):
            raise ValueError("remote_format")
        line = f"[{_clock(start)}–{_clock(end)}] {speaker}  {text}"
        total += len(line) + bool(lines)
        if total > MAX_BODY:
            raise TranscriptTooLarge("remote_too_large")
        lines.append(line)
        version.update(json.dumps((block_id, attendee, name, start, end, text), ensure_ascii=False).encode())
    return dict(row, body="\n".join(lines), version=version.hexdigest())
