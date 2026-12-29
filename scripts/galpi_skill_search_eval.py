"""Paired live evaluation with synthetic accounts, sources and fresh conversations only."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, process_time, sleep
from unittest.mock import patch

from fastapi.testclient import TestClient
import httpx
import httpx2

from galpi.backend import embeddings
from galpi.backend.chat_timing import ChatTiming
from galpi.backend.runtime import Luna
from galpi.core import nemotron
from scripts.galpi_eval_store import evaluation_provider as provider
from galpi.core.worker import Worker
from galpi.models import LUNA, SOLAR
from galpi.writing import personal, semantic
from galpi.writing.lookup import shortlist
from scripts.galpi_skill_eval import API, HOST, ALL_SKILLS, SYNONYMS, CASES, fixture, observe, post

# Do not include labels, evaluation criteria or future questions in model input.
QUESTIONS = {k: v[0] for k, v in SYNONYMS.items()} | {
    "heat": "추운 계절에 방을 데우느라 든 돈은 한 집에 얼마까지 보태 주는지 묻는 분께 짧게 써 줘.",
    "bulky": "못 쓰는 장롱을 버리려면 어디에 알리고 얼마를 내야 하는지 묻는 이웃에게 쪽지를 써 줘.",
    "hall": "동네 사람들이 배드민턴을 치려고 실내 코트를 빌린대. 한 시간에 얼마인지 문자로 써 줘.",
    "pet": "강아지에게 몸속 칩을 달아 주려는데 몇 살부터 어디서 할 수 있는지 묻는 분께 써 줘.",
    "neutral": CASES["neutral"][0], "near": CASES["near"][0],
}
TARGETS = dict(tuition="refund", bus="library", wallet="lost", car="parking",
               minutes="meeting", museum="closure", heat="heat", bulky="bulky", hall="hall", pet="pet")
NOISE = "식권은 구내식당 입구 판매기에서 구입한다. 사무용품 신청은 총무팀에서 담당한다."
RULE = "지식 자료에 있는 기준과 절차에 근거해 문의한 내용만 한두 문장으로 안내하세요. 확인되지 않는 값은 추정하지 마세요."
EXTRA = {
    "heat": ("난방비 지원 안내", "동절기 에너지 바우처 가구별 보조 상한 회신", RULE,
             {"knowledge": NOISE + "\n난방비 지원액은 가구당 최대 17만 원이다.\n체험 학습비 지원액은 4만 원이다."}),
    "bulky": ("대형 폐기물 배출 신고", "가구류 수거 수수료와 접수처 안내", RULE,
              {"knowledge": "세탁기 무상 방문 수거는 별도 예약이다.\n" + NOISE +
               "\n대형 폐기물 중 옷장 수거 수수료는 8천 원이며 푸른결 앱에서 신고한다."}),
    "hall": ("체육관 대관료 안내", "공공 체육 시설 이용료 질의에 대한 회신", RULE,
             {"knowledge": NOISE * 19 + " 실외 축구장 대관료는 9천 원이다. 체육관 대관료는 60분당 3만 2천 원이다."}),
    "pet": ("반려견 등록 절차", "동물등록 내장형 무선식별장치 삽입 대상 및 접수 기관 안내", RULE,
            {"knowledge": "화분은 어디서 구입하든 화단 반입 금지다.\n" + NOISE +
             "\n반려견 등록용 내장형 무선식별장치 삽입은 생후 2개월부터 별솔 동물병원에서 실시한다."}),
}
# Markers are checked locally against the serialized input and never used to generate a query.
MARKERS = dict(heat="17만 원", bulky="푸른결", hall="3만 2천 원", pet="별솔",
               tuition="배움마당", bus="솔마루", wallet="누리관", car="700원", minutes="[계류]")
CATALOG = ALL_SKILLS | EXTRA


def check_cases():
    for case, key in TARGETS.items():
        title, description, _, docs = CATALOG[key]
        q = QUESTIONS[case]
        assert not shortlist({key: dict(title=title, description=description)}, q, None).get(key), case
        if case in MARKERS:
            line, = [s for body in docs.values() for s in body.splitlines() if MARKERS[case] in s]
            assert not [w for w in personal.keywords(q) if w in line.replace(" ", "")], case


def account(site, stack, invite, name):
    c = TestClient(site, base_url=HOST, headers={"Origin": HOST})
    stack.callback(c.close)
    post(c, "/work/account/register", name="가상 사용자", email=name+"@example.org", code=invite)
    c.headers["X-Galpi-Workspace"] = c.get("/work/session").json()["workspace"]
    return c


def prepare(site, author, dense):
    # This temporary evaluation site exercises sharing across synthetic accounts.
    with site.db() as db:
        db.execute("INSERT OR REPLACE INTO settings VALUES('market.allow_global_sharing','1')")
    store = site.work.state.store
    skills = {}
    for key, (title, description, prompt, docs) in CATALOG.items():
        assets = []
        for role, text in docs.items():
            r = author.post(API+"/files", content=text.encode(), headers={"x-filename": role+".txt"})
            r.raise_for_status()
            source = r.json()["id"]
            author.put(API+"/files/"+source+"/permission", json=dict(enabled=True)).raise_for_status()
            assets.append(dict(source=source, role=role, share=True))
        item = post(author, API+"/onedit/personal-save", title=title, description=description,
                    prompt=prompt, audience="all", attachments=assets)
        skills[key] = {field: item[field] for field in ("key", "sha256")}
        # Leave the last file waiting, and use a detached private copy for bulky.
        if key == "hall" and dense:
            with nemotron.selected():
                worker = Worker(store)
                started = monotonic()
                while worker.process():
                    assert not worker.errors
                print("index seconds", round(monotonic() - started, 4), flush=True)
    with store.db() as db:
        rows = db.execute("""SELECT a.skill, count(*), sum(CASE WHEN b.vec_contract=? AND length(b.vec)=?
                           THEN 1 ELSE 0 END) FROM blocks b JOIN galpi_skill_assets a ON b.source=a.source
                           GROUP BY a.skill""", (nemotron.CONTRACT.key, 8*nemotron.CONTRACT.dim))
        indexed = {k: [count, done] for skill, count, done in rows for k, s in skills.items() if s["key"] == skill}
    print("indexed", indexed, flush=True)
    for name, (count, done) in indexed.items():
        assert count and done == (count if dense and name != "pet" else 0)
    assert set(indexed) == {k for k, v in CATALOG.items() if v[3]}
    return skills


def reader(site, stack, invite, name, skills):
    c = account(site, stack, invite, name)
    pins = dict(skills)
    for key, pin in skills.items():
        if key == "hidden":
            continue
        if key == "bulky":
            item = post(c, API+"/onedit/personal-copy", **pin)
            pins[key] = {k: item[k] for k in ("key", "sha256")}
        else:
            post(c, API+"/onedit/personal-add", **pin, added=True)
    return c, pins


def cpu_sample():
    # Linux host CPU counters. Exclude guest time already charged to user/nice.
    values = list(map(int, Path("/proc/stat").read_text().splitlines()[0].split()[1:9]))
    return sum(values), values[3]


def busy(start):
    ticks, idle = cpu_sample()
    return round(100 * (1 - (idle - start[1]) / (ticks - start[0])), 2)


def wait_idle(limit):
    if limit is None:
        return None
    start = monotonic()
    while monotonic() - start < 600:
        before = cpu_sample()
        sleep(2)
        if (usage := busy(before)) <= limit:
            return usage
    raise TimeoutError("host_not_idle")


def measure(c, pins, case, model, direct, *, idle=None):
    keys = {v["key"]: k for k, v in pins.items()}
    data = dict(text=QUESTIONS[case], approve=True, model=model, auto_tools=True, use_attached=True)
    if direct:
        data["onedit"] = dict(mode="compose", writing=pins[TARGETS[case]])
    else:
        data["writing_mode"] = "auto"
    trace, times = [], {}
    stages, calls, headers, encodes = {}, [], [], []
    event = ChatTiming.event
    embed = semantic.materials.embed
    windows = semantic._windows

    def count_windows(index, missing):
        times["windows"] = len(missing)
        return windows(index, missing)

    def count_embeddings(texts, role):
        start = monotonic()
        cpu = process_time()
        vectors = embed(texts, role)
        encodes.append(dict(role=role, count=len(texts), seconds=round(monotonic()-start, 4),
                            cpu=round(process_time()-cpu, 4)))
        if role == "passage" and times.get("windows"):
            times["encoded"] = len(texts)
            times["encodeTime"] = round(monotonic()-start, 4)
        return vectors

    def timing(self, kind, value, listening):
        event(self, kind, value, listening)
        if kind == "done":
            times["first"] = self.first_text
            stages.update(self.sample(value, listening))
            for receipt in value.get("receipts") or []:
                if "modelStartSeconds" in receipt:
                    usage = receipt.get("usage") or {}
                    details = usage.get("output_tokens_details") or {}
                    calls.append(dict(start=receipt["modelStartSeconds"], seconds=receipt["seconds"],
                                      first=receipt.get("modelFirstTextSeconds"),
                                      output=usage.get("output_tokens"), reasoning=details.get("reasoning_tokens")))

    def wrap(send):
        record = observe(send, keys, trace, [])

        async def capture(client, request, **options):
            if request.url.path in ("/v1/responses", "/v1/chat/completions"):
                wire = json.dumps(json.loads(request.content), ensure_ascii=False)
                assert CATALOG["hidden"][2] not in wire
                if case in MARKERS and MARKERS[case] in wire:
                    times["marker"] = True
                sent = monotonic()
                response = await record(client, request, **options)
                headers.append(round(monotonic()-sent, 4))
                return response
            return await record(client, request, **options)
        return capture

    with ExitStack() as stack:
        for cls in {httpx.AsyncClient, httpx2.AsyncClient}:
            stack.enter_context(patch.object(cls, "send", wrap(cls.send)))
        stack.enter_context(patch.object(ChatTiming, "event", timing))
        stack.enter_context(patch.object(semantic, "_windows", count_windows))
        stack.enter_context(patch.object(semantic.materials, "embed", count_embeddings))
        pre = wait_idle(idle)
        load = cpu_sample() if idle is not None else None
        cpu = process_time()
        start = monotonic()
        r = c.post(API+"/chats/new/send", json=data)
        seconds = monotonic()-start
        used_cpu = process_time()-cpu
        host = busy(load) if load else None
    r.raise_for_status()
    t, = c.get(API+"/chats/"+r.headers["X-Galpi-Chat"]).json()["turns"]
    assert t["status"] == "completed" and t["question"] == QUESTIONS[case] and not t["parent"]
    assert trace and all(row["cap"] == Luna.output_cap and "hidden" not in row["offered"] for row in trace)
    used, tools, guides = [], [], []
    for receipt in t["receipts"]:
        for s in receipt.get("writingSkills", []) + ([receipt["writingSkill"]] if "writingSkill" in receipt else []):
            used.append(keys.get(s["key"], s["key"]))
            guides.append(s.get("deliveredSha256"))
        if "name" in receipt:
            tools.append(receipt["name"])
    return dict(stages=stages, callTimes=calls, headerTimes=headers, encodes=encodes,
                cpu=round(used_cpu, 4), busyBefore=pre, busyDuring=host,
                model=model, direct=direct, case=case, target=TARGETS.get(case), used=used,
                offered=trace[0]["offered"], calls=len(trace), tools=tools, provider=trace[0]["model"],
                guides=guides, windows=times.get("windows", 0), encoded=times.get("encoded", 0), encodeTime=times.get("encodeTime", 0),
                first=round(times["first"], 4), seconds=round(seconds, 4), answer=t["answer"],
                marker=times.get("marker", False) if case in MARKERS else None)


def run(root, adapters, mode, tasks, save, *, cold=False, idle=None):
    dense = mode == "semantic"
    if dense:
        os.environ.pop("CHATNEXT_EMBEDDING", None)
        os.environ["CHATNEXT_EMBED_DEVICE"] = "cpu"
        with nemotron.selected():
            start = monotonic()
            embeddings.encode([""], "query")
            print("preload", round(monotonic()-start, 3), flush=True)
    else:
        os.environ["CHATNEXT_EMBEDDING"] = "lexical"
    # Keep the same index scheduling, account lifecycle and menu in both arms.
    # Use independent small installations. The site's normal invitation quota
    # and login rules apply to synthetic accounts too.
    for offset in range(0, len(tasks), 10):
        wait_idle(idle)
        site, invite = fixture(root/str(offset), adapters, dense=True)
        with ExitStack() as stack:
            stack.enter_context(TestClient(site, base_url=HOST))
            skills = prepare(site, account(site, stack, invite, "author"), dense)
            for i, (case, direct, model) in enumerate(tasks[offset:offset+10]):
                with ExitStack() as accounts:
                    c, pins = reader(site, accounts, invite, f"reader{i}{model}", skills)
                    if cold:
                        # Simulate each reader on a fresh web process for passages.
                        # Keep the persisted index and the primed skill menu.
                        site.work.state.store.history_index.query_vectors.passage_vectors.clear()
                    row = measure(c, pins, case, model, direct, idle=idle)
                    print(json.dumps(row | dict(mode=mode, cold=cold), ensure_ascii=False), file=save, flush=True)
                    print(model, mode, case, direct, row["used"], row["marker"], row["seconds"], flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", required=True, action="store_true")
    parser.add_argument("mode", choices=["semantic", "lexical"])
    parser.add_argument("name")
    parser.add_argument("--model", choices=["luna", "solar", "both"], default="both")
    parser.add_argument("--cases", nargs="+", choices=QUESTIONS)
    parser.add_argument("--cold", action="store_true", help="Clear the passage cache before each question")
    parser.add_argument("--direct", action="store_true", help="Only force the chosen skills")
    parser.add_argument("--idle", type=int, choices=range(1, 101), metavar="PERCENT",
                        help="Require at most this much host CPU use over two seconds before each send (Linux)")
    parser.add_argument("--repeat", type=int, choices=range(1, 11), default=1,
                        help="Repeat with new accounts, alternating model order")
    parser.add_argument("--skip", type=int, default=0, help="Already completed turns of an interrupted run")
    args = parser.parse_args()
    if not args.name.isalnum():
        parser.error("Invalid run name")
    check_cases()
    os.umask(0o077)
    for k in list(os.environ):
        if k.startswith(("GALPI_", "CHATNEXT_")) and k not in ("GALPI_TEST_PG", "GALPI_EVAL_SOLAR_SERVICE", "GALPI_EVAL_SOLAR_STORE", "CHATNEXT_APPROVED_KEY_FILE", "CHATNEXT_EMBED_DEVICE"):
            del os.environ[k]
    out = Path("output/skills-live")
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    solar = provider(out/"solar-usage", api_key=os.environ["UPSTAGE_API_KEY"], limit_usd=5)
    models = ("luna", "solar") if args.model == "both" else (args.model,)
    tasks = [(case, args.direct) for case in args.cases or (EXTRA if args.direct else QUESTIONS)]
    if not args.cases and not args.direct:
        tasks += [(case, True) for case in EXTRA]
    batch = [(case, direct, model) for i in range(args.repeat) for case, direct in tasks
             for model in (models[::-1] if i % 2 else models)]
    if not 0 <= args.skip < len(batch) or any(direct and k not in TARGETS for k, direct in tasks):
        parser.error("Invalid turn range or direct control")
    with TemporaryDirectory() as tmp, (out/f"{args.name}.jsonl").open("x") as save:
        run(Path(tmp)/"fixture", [(LUNA, Luna()), (SOLAR, solar)], args.mode, batch[args.skip:], save, cold=args.cold, idle=args.idle)


if __name__ == "__main__":
    main()
