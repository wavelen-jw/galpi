"""Offline CPU benchmark for upload, attachment search and skill link reuse."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from galpi.backend import materials
from galpi.backend.store import Store
from galpi.core import index_resources, nemotron
from galpi.core.worker import Jobs, Worker
from galpi.writing import personal, passage_index, semantic
from scripts.galpi_eval_store import provision
from scripts.galpi_skill_index_eval import timed, wait_idle

# Distinct unrelated opening topics, with another public service at the end.
# The expected identifiers are used for local checks only.
DOCS = [
    ("아람", "청소년 독서 동아리 참여자는 북카페에서 매주 토요일 낭독회를 진행한다.",
     "대형 폐기물 중 옷장 수거 수수료는 8천 원이다. 푸른결 앱에서 배출 신고를 한다.",
     "못 쓰는 장롱을 버리는 비용과 접수처", "푸른결", "독서 동아리"),
    ("보람", "시민 농장 텃밭은 가족 단위로 분양한다. 모종과 농기구를 무료로 제공한다.",
     "겨울철 저소득 가구의 난방비 지원 상한은 세대당 17만 원이다. 온기센터가 에너지 바우처를 지급한다.",
     "추울 때 방을 데우느라 든 돈은 한 집에 얼마까지 보태 주나요", "온기센터", "텃밭"),
    ("다솜", "가을 축제 자원봉사자들은 광장 입구에서 관람객 동선을 안내하고 행사장을 정리한다.",
     "동물등록은 생후 2개월 이상 반려견이 대상이다. 별솔병원에서 내장형 무선식별장치를 삽입한다.",
     "강아지에게 몸속 칩을 달아 주는 곳과 나이", "별솔병원", "가을 축제"),
]
MIDDLE = "구내식당 주간 식단은 매주 금요일에 게시한다. 식권은 식당 입구 판매기에서 구입한다. "


def document(i, head, tail):
    # A single original block. Neither the opening preview nor a 512-token
    # prefix can show the tail fact. Keep identical test inputs on both trees.
    middle = "".join(f"{i+1}동 {k}층 {MIDDLE}" for k in range(20))
    return head * 21 + middle + tail * 5


def evaluate(store, directory, question, marker, target):
    q = materials.embed([question], "query")[0]
    with store.db() as db:
        hits = materials.ranked(db, "author", question, query_vector=q, include_structure=True)
    top = hits[0]
    ref = materials.model_passage(top, preview=1600)
    recall = materials.model_passage(top, preview=640)
    return dict(top=directory[top["source"]], expected=target, correct=directory[top["source"]] == target,
                preview=marker in ref["body"], recall=marker in recall["body"],
                span=ref.get("span"), n=top["n"])


def run(root, idle):
    store = Store(provision(root / "work"))
    with store.db() as db:
        db.executescript(personal.SCHEMA)
        db.execute("INSERT INTO users(id,org,token) VALUES('author','org','fixture')")
    with closing(Jobs(store)) as queue, closing(Worker(store)) as worker:
        store.history_index = queue
        directory = {}
        for i, (name, head, tail, *_) in enumerate(DOCS):
            body = document(i, head, tail)
            sid = materials.ingest(store, "author", name + ".txt", body.encode(),
                                   initial_approval=1, defer_vectors=True)
            directory[sid] = name
            queue.submit_file("author", sid)
            yield dict(stage="upload", name=name, chars=len(body), **timed(worker, idle))
        for sid, (name, _, _, question, marker, opening) in zip(directory, DOCS, strict=True):
            for test, q, expected in [("semantic", question, marker), ("opening", opening, opening),
                                      ("exact", marker, marker), ("filename", name + ".txt", opening)]:
                wait_idle(idle)
                yield dict(stage=test, **evaluate(store, directory, q, expected, name))
        for sid, (name, _, _, question, marker, _) in zip(directory, DOCS, strict=True):
            with store.db() as db:
                db.execute("""INSERT INTO galpi_writing_skills VALUES(?, 'author', 'test', 'test',
                    'test', 'all', '', 'v', 100, 0)""", (name,))
                db.execute("INSERT INTO galpi_skill_assets VALUES(?,?,0,'knowledge',0,'file',?,NULL)",
                           (name, name, sid))
            passage_index.schedule(store, "author", skill=name)
            cost = timed(worker, idle)
            wait_idle(idle)
            query = materials.embed([question], "query")[0]
            with store.db() as db:
                assets = personal._assets(db, dict(key=name, owned=True))
                scores, windows = semantic.passages(db, assets, query)
                assert windows and all(isinstance(w[2], bytes) for w in windows)
                match = semantic.complete(store, scores, windows, query)[name]
                n, start = match
                text = db.execute("SELECT body FROM blocks WHERE source=? AND n=?", (sid, n)).fetchone()[0]
            yield dict(stage="link", name=name, correct=marker in text[start:start + semantic.EXCERPT],
                       candidates=len(windows), **cost)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--idle", type=int, default=30, choices=range(1, 101), metavar="PERCENT")
    args = parser.parse_args()
    os.environ["CHATNEXT_EMBED_DEVICE"] = "cpu"
    os.environ.pop("CHATNEXT_EMBEDDING", None)
    with nemotron.selected(), TemporaryDirectory() as tmp:
        wait_idle(args.idle)
        index_resources.configure()
        materials.embed([""], "query")
        for row in run(Path(tmp), args.idle):
            print(json.dumps(row, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
