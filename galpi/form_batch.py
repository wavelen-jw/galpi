"""Manager-only review and export of immutable collection editions."""
from datetime import datetime, timedelta, timezone
from io import BytesIO
from threading import BoundedSemaphore
from zipfile import BadZipFile, ZipFile
import json

from fastapi import HTTPException
from . import collection, collection_compile, collection_validation
from .backend.extraction import MAX_UPLOAD, MAX_ARCHIVE
from .team_access import original, require

_check_slot = BoundedSemaphore(1)
_PART_LIMIT = 100


def _selection(ids, limit):
    require(type(ids) is list and 0 < len(ids) <= limit and
            all(type(k) is str for k in ids) and len(set(ids)) == len(ids), 422)
    return set(ids)


def split(rows, sizes, limit, expanded=MAX_ARCHIVE):
    parts = []
    size = unpacked = 0
    for row, (size1, expanded1) in zip(rows, sizes, strict=True):
        require(0 < size1 <= limit and 0 <= expanded1 <= expanded, 413)
        if (not parts or len(parts[-1]) >= _PART_LIMIT or size + size1 > limit
                or unpacked + expanded1 > expanded):
            parts.append([])
            size = unpacked = 0
        parts[-1].append(row["source"])
        size += size1
        unpacked += expanded1
    return parts


def partition(store, user, job, ids, kind):
    selected = _selection(ids, 500)
    require(kind in ("zip", "hwpx", "references"), 422)
    with store.db() as db:
        db.execute("BEGIN")
        collection.managed(db, user, job)
        rows = [r for r in collection_compile.manifest(db, job) if r["source"] in selected]
        require(len(rows) == len(selected), 409)

    def sizes():
        for row in rows:
            path = store.file_dir / row["hash"]
            n = path.stat().st_size
            expanded = 0
            if kind == "hwpx":
                with ZipFile(path) as archive:
                    expanded = sum(entry.file_size for entry in archive.infolist())
            yield n, expanded

    try:
        if kind == "references":
            total = [n for n, _ in sizes()]
            require(max(total) <= 10*1024**2 and sum(total) <= 30*1024**2, 413)
            return [ids]
        return split(rows, sizes(), MAX_UPLOAD if kind == "hwpx" else 96*1024**2)
    except (OSError, BadZipFile):
        raise HTTPException(409) from None


def recheck(store, user, job, ids):
    selected = _selection(ids, 10)

    def snapshot():
        with store.db() as db:
            db.execute("BEGIN")
            template = dict(collection.template(db, user, job))
            rows = [dict(r) for r in db.execute(
                """SELECT h.source,s.hash,v.value AS revision FROM hwpx_targets t
                   JOIN hwpx_submissions h ON h.target=t.id
                   JOIN sources s ON s.id=h.source AND s.owner=('@account-' || ?)
                   LEFT JOIN collection_reviews q ON q.source=h.source
                   LEFT JOIN settings v ON v.name=('forms.edition.' || t.id)
                   WHERE t.collection=? AND (h.id=t.applied OR q.state='pending') ORDER BY t.ordinal,h.rowid""",
                (user, job)) if r["source"] in selected]
            require(len(rows) == len(selected), 409)
            return template, rows

    require(_check_slot.acquire(blocking=False), 429)
    try:
        template, rows = snapshot()
        result = {}
        baseline = None
        current = None
        for row in rows:
            if baseline is None or current != row["revision"]:
                current = row["revision"]
                if current:
                    with store.db() as db:
                        entry = db.execute("SELECT content FROM galpi_form_packets WHERE id=? AND parent=?",
                                           (json.loads(current), job)).fetchone()
                        require(entry, 409)
                        baseline = bytes(entry[0])
                else:
                    baseline = original(store, template)
            issues = collection_validation.inspect(store, job, original(store, row), baseline)
            result[row["source"]] = issues[:50]
        require((template, rows) == snapshot(), 409)
        return result
    finally:
        _check_slot.release()


def workbook(board):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    from openpyxl.utils import get_column_letter

    book = Workbook()
    sheet = book.worksheets[0]
    sheet.title = "기관별 현황"
    sheet.freeze_panes = "C2"
    for col, width in enumerate([8, 32, 16, 14, 14, 24, 22, 52], 1):
        sheet.column_dimensions[get_column_letter(col)].width = width

    def append(values):
        sheet.append(values)
        for cell in sheet[sheet.max_row]:
            if isinstance(cell.value, str):
                cell.data_type = "s"  # Names beginning with '=' must remain literal text.
            if cell.row == 1:
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = PatternFill("solid", fgColor="214677")

    append(["번호", "기관", "제출 상태", "최근 제출", "반영 판본", "최근 제출 시각(KST)", "제출 경로", "접수 당시 확인 사항"])
    status = {"review": "보완 필요", "submitted": "반영 완료", "editing": "작성 중", "waiting": "미제출"}
    kst = timezone(timedelta(hours=9))
    for i, item in enumerate(board["targets"], 1):
        history = item["history"]
        last = max((h for h in history if h.get("number")), key=lambda h:h["number"], default=None)
        used = next((s for s in history if s["id"] == item["applied"]), None)
        def clean(s):
            return ILLEGAL_CHARACTERS_RE.sub("", s)[:32767]
        issues = " / ".join(f'{v["location"]} {v["reason"]}' for v in (last or {}).get("issues", []) or [])
        append([i, clean(item["name"]), status[item["status"]], last["number"] if last else None,
                used["number"] if used else None,
                datetime.fromtimestamp(last["time"], kst).replace(tzinfo=None) if last else None,
                ", ".join({"mail":"메일","form":"서식 채우기","weekly":"주간계획"}.get(c,"공동편집") for c in last["channels"]) if last else "", clean(issues)])
    sheet.auto_filter.ref = sheet.dimensions
    output = BytesIO()
    book.save(output)
    return output.getvalue()
