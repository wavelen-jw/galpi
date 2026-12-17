"""Exact Unicode offsets into immutable user questions and visible assistant answers."""

import re

PART = re.compile(r"(question|answer):(\d{1,9})-(\d{1,9})\Z")


def segments(text, limit=900):
    # Section titles start a new interval. Keep code fences intact where length permits.
    first, position, heading, fence = 0, 0, "", ""
    for line in text.splitlines(keepends=True):
        match = re.match(r"^ {0,3}(#{1,6})\s+(.+)", line) if not fence else None
        marker = re.match(r"^ {0,3}(`{3,}|~{3,})", line)
        if marker:
            token = marker[1]
            if not fence:
                fence = token
            elif token.startswith(fence):
                fence = ""
        if position > first and (match or position + len(line) - first > limit):
            yield first, position, heading
            first = position
        if match:
            heading = match[2].strip()[:100]
        position += len(line)
        while position - first > limit:
            yield first, first + limit, heading
            first += limit
    if position > first:
        yield first, position, heading


def records(rows):
    for seq, row in enumerate(rows):
        for role in ("question", "answer"):
            text = row[role]
            if not text:
                continue
            for start, end, title in segments(text):
                loc = f"{role}:{start}-{end}"
                yield dict(
                    id=f"{row['id']}@{loc}",
                    turn=row["id"],
                    location=loc,
                    title=role + (" · " + title if title else ""),
                    body=text[start:end],
                    created=row["created"],
                    source_chars=len(text),
                )


def extract_range(row, location):
    match = PART.fullmatch(location)
    if not match:
        raise ValueError("invalid_turn_range")
    role, a, b = match.groups()
    a, b = int(a), int(b)
    text = row[role]
    if not text or not 0 <= a < b <= len(text) or b - a > 900:
        raise ValueError("unavailable_turn_range")
    return dict(
        role=role, start=a, end=b, chars=b - a, source_chars=len(text), body=text[a:b]
    )
