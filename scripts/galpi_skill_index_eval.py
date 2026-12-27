"""Local CPU cost of adding a knowledge link, separated from normal upload work."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, process_time
from unittest.mock import patch

from galpi.backend import materials
from galpi.backend.store import Store
from galpi.core import index_resources, nemotron
from galpi.core.worker import Jobs, Worker
from galpi.writing import passage_index, personal
from scripts.galpi_eval_store import provision
from scripts.galpi_skill_search_eval import EXTRA, busy, cpu_sample, wait_idle


def timed(worker, idle):
    count = 0
    encode = materials.embed

    def observed(texts, role):
        nonlocal count
        assert role == "passage"
        count += len(texts)
        return encode(texts, role)

    usage = wait_idle(idle)
    ticks = cpu_sample()
    with patch.object(materials, "embed", observed):
        start, cpu = monotonic(), process_time()
        while worker.process():
            if worker.errors:
                raise RuntimeError("index_failed")
        elapsed, consumed = monotonic() - start, process_time() - cpu
    return dict(busyBefore=usage, busyDuring=busy(ticks) if elapsed > .1 else None, count=count,
                seconds=round(elapsed, 5), cpu=round(consumed, 5))


def samples(large):
    if large:
        # One nearly full block, with distinct windows and a realistic token mix.
        body = "".join(f"제{i}항 대관 신청서는 시설 관리 부서에 제출한다. 변경 신청은 전날까지 접수한다. " for i in range(250))
        yield "large", "rules", body[:10000]
        return
    for name, case in (("short", "heat"), ("long", "hall"), ("reupload", "hall")):
        yield name, case, EXTRA[case][3]["knowledge"]


def exercise(root, idle, large):
    store = Store(provision(root / "work"))
    with store.db() as db:
        db.executescript(personal.SCHEMA)
        db.execute("INSERT INTO users(id,org,token) VALUES('author','org','fixture')")
    with closing(Jobs(store)) as queue, closing(Worker(store)) as worker:
        store.history_index = queue
        for name, case, text in samples(large):
            source = materials.ingest(store, "author", case + ".txt", text.encode(),
                                      initial_approval=1, defer_vectors=True)
            queue.submit_file("author", source)
            file = timed(worker, idle)
            with store.db() as db:
                db.execute("""INSERT INTO galpi_writing_skills VALUES(?, 'author', 'test', 'test',
                    'test', 'all', '', 'v', 100, 0)""", (name,))
                db.execute("INSERT INTO galpi_skill_assets VALUES(?,?,0,'knowledge',0,'file',?,NULL)",
                           (name, name, source))
            passage_index.schedule(store, "author", skill=name)
            extra = timed(worker, idle)
            with store.db() as db:
                assert passage_index.ready(db, "source", source, materials.contract())
                windows = db.execute("""SELECT count(*) FROM galpi_skill_vectors WHERE kind='source'
                    AND item=? AND length(vec)=? AND contract=?""",
                    (source, 4*nemotron.CONTRACT.dim, nemotron.CONTRACT.key)).fetchone()[0]
            yield dict(case=name, upload=file, extra=extra, windows=windows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeat", type=int, default=3, choices=range(1, 11))
    parser.add_argument("--idle", type=int, default=30, choices=range(1, 101), metavar="PERCENT")
    parser.add_argument("--large", action="store_true", help="Only test one 10,000 character block")
    args = parser.parse_args()
    os.environ["CHATNEXT_EMBED_DEVICE"] = "cpu"
    os.environ.pop("CHATNEXT_EMBEDDING", None)
    with nemotron.selected():
        wait_idle(args.idle)
        index_resources.configure()
        materials.embed([""], "query")
        for trial in range(args.repeat):
            with TemporaryDirectory() as tmp:
                for result in exercise(Path(tmp), args.idle, args.large):
                    print(json.dumps(dict(result, trial=trial+1)), flush=True)


if __name__ == "__main__":
    main()
