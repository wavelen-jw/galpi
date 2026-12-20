"""Per-request coverage of extracted blocks. Never equate delivery with review."""
import json
from collections.abc import Iterator
from itertools import chain, islice

from galpi.core.context import BOUNDARY
from galpi.backend.runtime import limits


def gaps(total, seen):
    start = 1
    for n in sorted(seen):
        if n > start:
            yield start, n-1
        start = n+1
    if start <= total:
        yield start, total


class Reading:
    def __init__(self, item, current):
        self.docs = {}
        if not current:
            return
        parts = item.get("content")
        # Only the application-generated data part. A user's text can have
        # the same prefix and must never be treated as file metadata.
        if not isinstance(parts, list) or len(parts) < 2:
            return
        text = parts[0].get("text", "")
        if not text.startswith(BOUNDARY):
            return
        for rec in json.loads(text[len(BOUNDARY):]):
            sid = rec.get("source")
            if "blocks" in rec and sid in current:
                self.docs[sid] = dict(total=rec["blocks"], version=rec["version"], ref=rec["ref"],
                                      status=rec["status"], seen={p["n"] for p in rec.get("passages", ())})

    def record(self, result):
        # Only observe accepted tool results, after the shared size check.
        if not self.docs:
            return
        if isinstance(result, list):
            for item in result:
                self.record(item)
        if not isinstance(result, dict):
            return
        if "n" in result and "ref" in result and not result.get("preview") and "span" not in result:
            doc = self.docs.get(result.get("source"))
            n = result["n"]
            if doc and result.get("edition") == doc["version"] and type(n) is int and 1 <= n <= doc["total"]:
                doc["seen"].add(n)
        for k in ("pages", "passages", "hits", "results", "documents", "context"):
            if k in result:
                self.record(result[k])

    def summary(self):
        return [dict(source=sid, version=d["version"], status=d["status"], total=d["total"],
                     provided=len(d["seen"]), missing=list(islice(gaps(d["total"], d["seen"]), 4)))
                for sid, d in self.docs.items()
                if not d["total"] or len(d["seen"]) < d["total"] or d["status"] != "extracted"]

    def read(self, library, args, check):
        if not self.docs or type(args["start"]) is not int or args["start"] != 1 or (
                type(args["count"]) is not int or not 1 <= args["count"] <= 30):
            raise ValueError("invalid_range")
        # Read the least-covered editions first, one interval per file per
        # pass. Reuse the normal authorized read for every contiguous slice.
        todo = sorted(self.docs, key=lambda s: len(self.docs[s]["seen"]) / max(1, self.docs[s]["total"]))
        missing: dict[str, Iterator[tuple[int, int]]] = {s: iter(gaps(self.docs[s]["total"], self.docs[s]["seen"])) for s in todo}
        room, pages = 121_000, []
        for lap in range(30):
            if not todo or len(pages) >= 30:
                break
            again = []
            for pos_in_round, sid in enumerate(todo):
                if len(pages) >= 30 or room < 500:
                    break
                if check:
                    check()
                interval = next(missing[sid], None)
                if not interval:
                    continue
                start, end = interval
                # Reserve a first visit for large and small attachments alike.
                # Recycle spare bytes in the next round. Never split a block.
                share = room // min(30-len(pages),len(todo)-pos_in_round) if not lap else room
                count = min(args["count"], end-start+1)
                while count:
                    before = len(library.refs)
                    page = library._page(dict(source=sid, start=start, count=count), check)
                    page.pop("next_read", None)
                    if page.get("error"):
                        return page if not pages else {"pages": pages, "remaining": True}
                    size = limits(page)+1
                    if size <= share or (count == 1 and size <= room):
                        pages.append(page)
                        room -= size
                        pos = start+len(page["passages"])
                        if pos <= end:
                            missing[sid] = chain([(pos, end)], missing[sid])
                        again.append(sid)
                        break
                    del library.refs[before:]
                    count //= 2
            todo = again
        left = sum(d["total"]-len(d["seen"]) for d in self.docs.values()) - sum(
            len(p["passages"]) for p in pages)
        value = dict(pages=pages, remaining_blocks=left)
        if left:
            value["next_read"] = args
        return value
