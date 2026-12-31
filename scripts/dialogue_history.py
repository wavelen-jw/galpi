"""Update the 40-case dialogue ledger from local member trials. Never contact a model."""
import argparse
import hashlib
import json
import math
import re
import statistics
from collections import Counter
from pathlib import Path

DOC = Path(__file__).resolve().parents[1] / "docs/DIALOGUE-QUALITY.md"
LEDGER = DOC.with_suffix(".json")
START, END = "<!-- dialogue40:start -->", "<!-- dialogue40:end -->"
MODELS = {"solar": "솔라", "luna": "루나"}
GROUPS = ["일상·일반 질문", "설명·개념", "분석·비교·기획", "짧은 후속 요청", "정정·반론",
          "주제 전환·복귀", "문서 작성·수정", "첨부자료", "도구·실패 복구", "15턴 복합 업무"]
GRADES = ["바로 사용", "부분 수정", "재요청"]


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def read_lines(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def collect(folder, edition, commit, field):
    from openpyxl import load_workbook

    require(re.fullmatch(r"[0-9a-f]{7,40}", commit), "커밋 형식 확인")
    require(re.fullmatch(r"기존|[1-9][0-9]*차", edition), "차수 형식 확인")
    cases = [c for i in range(1, 5) for c in json.loads((folder / f"c{i}.json").read_text())]
    require([c["id"] for c in cases] == list(range(1, 41)), "40개 유형 누락 또는 중복")
    fingerprint = hashlib.sha256(json.dumps(cases, sort_keys=True).encode()).hexdigest()
    book = load_workbook(folder / "dialogue40.xlsx", read_only=True, data_only=True)
    grades = {}
    for n, label, arm, _, grade, _, *rest in book["평가"].iter_rows(min_row=3, values_only=True):
        if arm != field:
            continue
        values = rest[:5 if 33 <= n <= 36 else 4]
        require(all(v in (0, 1, 2) for v in values), "평가값 누락")
        idx = 0 if min(values) == 2 else 2 if min(values) == 0 else 1
        require((label, n) not in grades and grade == GRADES[idx], (label, n, grade))
        grades[label, n] = idx
    book.close()
    require(len(grades) == 80, "평가 80건 필요")
    data = {"edition": edition, "commit": commit, "corpus": fingerprint}
    for model, label in MODELS.items():
        calls, times, results = [], [], []
        candidates = 0
        for case in cases:
            n = case["id"]
            name = f"{n:02}_{model}_G.jsonl"
            rows = read_lines(folder / "data" / name)
            wire = read_lines(folder / "wire" / name)
            require([r["q"] for r in rows] == case["q"], name)
            require(Counter(w["i"] for w in wire) == {i: len(r["usage"]) for i, r in enumerate(rows, 1)}, name)
            for w in wire:
                require(w["model"] == model and w["cap"] == 32768 and
                        w["effort"] == ("high" if model == "solar" else "xhigh"), name)
            for i, row in enumerate(rows, 1):
                require(row["i"] == i and row["m"] == model and row["status"] == "completed"
                        and row["usage"] and row["answer"], name)
                packet = next(w for w in wire if w["i"] == i)
                candidates += int("writing_candidates" in str(packet["visible"]))
                calls.extend(row["usage"])
                times.append(row["seconds"])
            results.append(grades[label, n])
        require(len(times) == 172, "턴 수 불일치")
        data[model] = dict(grades=results, turns=len(times), calls=len(calls), candidates=candidates,
                           input=sum(u["input_tokens"] for u in calls),
                           output=sum(u["output_tokens"] for u in calls),
                           median=round(statistics.median(times), 2),
                           p90=round(sorted(times)[math.ceil(len(times)*.9)-1], 2))
    return data


def table(title, columns, rows):
    def line(vals):
        return "| " + " | ".join(map(str, vals)) + " |"
    return "\n".join([f"### {title}", "", line(columns), line(["---"]*len(columns)), *map(line, rows)])


def render(history):
    quality, cost, changes, groups = [], [], [], []
    for model, label in MODELS.items():
        prior = None
        for d in history:
            r = d[model]
            tag = d["edition"]
            grades = r["grades"]
            require(len(grades) == 40 and set(grades) <= {0, 1, 2}, "등급 불일치")
            quality.append([label, tag, d["commit"], *(grades.count(i) for i in range(3)),
                            f"{grades.count(0)/40:.1%}", grades[32:36].count(2)])
            cost.append([label, tag, r["calls"], f'{r["input"]:,}', f'{r["output"]:,}', r["candidates"],
                         f'{r["median"]:.2f}', f'{r["p90"]:.2f}'])
            if prior:
                pairs = list(zip(prior[model]["grades"], grades))
                better = [str(i) for i, (a, b) in enumerate(pairs, 1) if a > b]
                worse = [str(i) for i, (a, b) in enumerate(pairs, 1) if a < b]
                changes.append([label, prior["edition"]+" → "+tag, len(better), 40-len(better)-len(worse),
                                len(worse), "·".join(better) or "없음", "·".join(worse) or "없음"])
            prior = d
    for i, group in enumerate(GROUPS):
        block = slice(i*4, i*4+4)
        groups.append([f"{i*4+1:02}–{i*4+4:02}", group, *[
            " → ".join(str(d[m]["grades"][block].count(0)) for d in history) for m in MODELS]])
    order = " → ".join(d["edition"] for d in history)
    return "\n\n".join([
        table("실무 활용성 · 모델별 40건", ["모델", "판본", "커밋", "바로 사용", "부분 수정", "재요청", "바로 사용률", "도구 4건 중 재요청"], quality),
        table("동일 유형의 등급 변화", ["모델", "비교", "개선", "동률", "하락", "개선 유형 번호", "하락 유형 번호"], changes),
        table("업무별 바로 사용 건수 · 각 4건 · "+order, ["유형", "업무", "솔라", "루나"], groups),
        table("모델별 172턴의 처리 비용과 시간", ["모델", "판본", "생성 호출", "입력 토큰", "출력 토큰", "스킬 후보 제공 턴", "중앙값(초)", "P90(초)"], cost)
    ])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    action = p.add_mutually_exclusive_group()
    action.add_argument("--append", type=Path, metavar="RUN")
    action.add_argument("--check", action="store_true")
    p.add_argument("--edition")
    p.add_argument("--commit")
    p.add_argument("--field", default="개선 후")
    args = p.parse_args()
    history = json.loads(LEDGER.read_text()) if LEDGER.exists() else []
    if args.append:
        require(args.edition and args.commit, "차수와 커밋 필요")
        require(args.edition not in {d["edition"] for d in history}, "기존 차수 덮어쓰기 금지")
        data = collect(args.append, args.edition, args.commit, args.field)
        if history:
            require(history[0]["corpus"] == data["corpus"], "과제가 달라 별도 시험으로 기록 필요")
        history.append(data)
    require(history, "집계 이력 없음")
    original = DOC.read_text()
    require(original.count(START) == original.count(END) == 1, "자동 표 경계 확인")
    before, _, tail = original.partition(START)
    require(END in tail, "표 순서 확인")
    result = before + START + "\n\n" + render(history) + "\n\n" + END + tail.split(END)[1]
    if args.check:
        require(original == result, "표 갱신 필요")
    else:
        if args.append:
            LEDGER.write_text(json.dumps(history, ensure_ascii=False, indent=2) + "\n")
        DOC.write_text(result)
    print(" / ".join(d["edition"] for d in history), "OK")


if __name__ == "__main__":
    main()
