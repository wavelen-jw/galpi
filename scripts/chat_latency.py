"""Read Galpi timing lines from stdin. Emit aggregates only, never input lines."""
from collections import defaultdict
import json
import math
from statistics import median
import sys


FIELDS = ("firstTextMs", "totalMs", "admissionMs", "setupMs", "prepMs", "contextMs",
          "memoryReadMs", "profileMs", "vectorMs", "vectorQueueMs", "vectorEncodeMs",
          "documentsMs", "historyMs", "searchMs", "modelFirstTextMs", "modelMs",
          "terminalWaitMs", "streamCloseMs", "toolsMs", "postMs", "commitMs")


def summary(lines):
    groups = defaultdict(list)
    for line in lines:
        if "galpi.chat.timing" not in line:
            continue
        try:
            row = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if not isinstance(row, dict) or row.get("event") != "galpi.chat.timing":
            continue
        model = row.get("model")
        if model not in ("luna", "solar", "inkling", "other"):
            continue
        # Detached, failed and buffered turns must not skew visible text latency.
        group = ("detached" if row.get("detached") else
                 "unfinished" if row.get("status") != "completed" else
                 "no_text_event" if row.get("firstTextMs") is None else
                 "search" if row.get("searchMs") is not None else "no_search")
        groups[model, group].append(row)
    for (model, group), rows in sorted(groups.items()):
        stats = {}
        for field in FIELDS:
            values = sorted(v for row in rows if type(v := row.get(field)) in (int, float)
                            and 0 <= v < math.inf)
            if values:
                stats[field] = dict(n=len(values), median=round(median(values), 1),
                                    p95=values[math.ceil(.95 * len(values)) - 1])
        yield dict(model=model, group=group, samples=len(rows), times=stats,
                   vectorsReused=sum(r.get("vectorReused") is True for r in rows),
                   vectorsComputed=sum(r.get("vectorReused") is False for r in rows),
                   coldStarts=sum(r.get("vectorCold") is True for r in rows),
                   withMajorFaults=sum(type(r.get("vectorMajorFaults")) is int
                                       and r["vectorMajorFaults"] > 0 for r in rows))


if __name__ == "__main__":
    print(json.dumps(list(summary(sys.stdin)), indent=2))
