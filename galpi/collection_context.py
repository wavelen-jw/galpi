"""Keep the request's purpose visible after the authorised submissions are summarised."""

import json
import re

from .collection_messages import clean
from .collection_text import MASK, private_label, redact
from .collection_validation import entry


# Metadata printed on a blank form describes the task, not a respondent's result.
_PURPOSE = re.compile(r"목적|취지|배경|대상|범위|기간|기준일|요청사항|활용계획|판단사항")
_CELL = re.compile(r"^\[표 (\d+) 행 (\d+) 열 (\d+)\] ?")


def _usable(value):
    return (
        not entry(value)
        and not private_label(value)
        and MASK not in value
        and redact(value) == value
        and not re.search(r"[{}<>@]|://", value)
    )


def from_form(template, body, field):
    """Use the immutable form only as a local index into the redacted submission.

    Do not add passages unique to the original HWPX. This also avoids presenting
    an agency's filled-in '사업 목적' as the purpose of the whole collection.
    """
    visible, printed = set(), set()
    cells = {}
    for line in body:
        if MASK in line:
            continue
        if cell := _CELL.match(line):
            table, row, col = cell.groups()
            value = clean(line[cell.end() :])
            cells[table, row, int(col)] = value
            visible.add(value)
        else:
            visible.add(clean(line))
            pair = re.split("[:：]", line, 1)
            if len(pair) == 2:
                printed.add((clean(pair[0]), clean(pair[1])))
    for (number, row, col), name in cells.items():
        if (number, row, col + 1) in cells:
            printed.add((name, cells[number, row, col + 1]))

    result = {}
    for (_, table, index), (label, value) in template.items():
        name = field(label)
        if not _usable(name):
            continue
        if table == -1 and label == "제출 내용":
            if index == 0 and "form" not in result and value in visible and _usable(value):
                result["form"] = value
            continue
        if table >= 0 and label not in visible:
            continue
        if entry(value):
            if table >= 0 and name not in ("비고", "기타"):
                result.setdefault("fields", []).append(name)
            continue
        if not _usable(value) or (label, value) not in printed:
            continue
        key = name.replace(" ", "")
        if key in ("제목", "조사명", "취합명"):
            result.setdefault("form", value)
        elif _PURPOSE.search(key):
            result.setdefault("purpose", []).append(name + " · " + value)
    return result


def brief(store, db, task, facts, entries):
    """Use only the current packet's permitted agencies, even on a cache hit."""
    result = {}
    if not entries:
        return result
    row = db.execute(
        """SELECT m.spec FROM collection_mail m JOIN hwpx_collections c ON c.id=m.job
           WHERE c.id=? AND c.manager=?""",
        (task["job"], task["manager"]),
    ).fetchone()
    # Selection suggests the subject as the collection title. Only signal the
    # provenance of that confirmed title. No other mailbox content is in scope.
    title = clean(task["title"])
    if row and title and clean(json.loads(row[0]).get("title")) == title:
        result["request"] = "취합명"
    instruction = clean(task["instruction"])
    purpose, fields = {}, {}
    for fact in facts:
        if fact["agency"] not in entries:
            continue
        context = fact.get("formContext", {})
        heading = context.get("form")
        if heading and heading not in title and heading not in instruction:
            result.setdefault("form", heading)
        for item in context.get("purpose", ()):
            value = item.partition(" · ")[2]
            if value not in instruction and value not in title:
                purpose[item] = None
        fields.update(dict.fromkeys(context.get("fields", ())))
    if purpose:
        result["purpose"] = list(purpose)
    if fields:
        result["fields"] = list(fields)
    return result
