"""Loopback mail, disposable DB, and only documents generated inside the weekly browser scenario."""

import json
import os
import time
from datetime import date

from galpi import collection_text, weekly_evidence
from galpi.backend.runtime import Luna, visible_answer_text
from galpi.backend.store import digest, dump


def fixture(data):
    docs = data["documents"]

    def ref(key, term):
        at = next(n for n, text in docs[key].items() if term in text)
        return f"{key}:{at}"

    result = dict(progress=[], schedule=[])
    if "C1" in data["progress"]:
        result["progress"].append(dict(state="진행 중", summary="12곳 중 10곳 점검 완료, 2곳은 3월 17일 점검 예정",
            refs=[ref("P1", "12곳"), ref("C1", "10곳"), ref("C1", "17일")]))
    if "C2" in data["progress"]:
        result["progress"].append(dict(state="실적", summary="개통 계획 공지",
            refs=[ref("P2", "일정 공지"), ref("C2", "공지"), ref("C2", "3월 15일")]))
    if "C2" in docs and "일괄" in dump(docs["C2"]):
        result["schedule"].append(dict(state="일정 확인", summary="3월 15일 일괄 개통과 17일 점검 일정 확인",
            question="점검 전인 2곳도 15일에 개통할 수 있나요?",
            refs=[ref("C1", "17일"), ref("C1", "개통 불가"), ref("C2", "일괄")]))
    return dump(result)


class WeeklyTrialModel(Luna):
    def __init__(self, out, *, live):
        super().__init__()
        if os.getenv("GALPI_TEST_PG") != "1" or not os.getenv("PGHOST", "").startswith("/tmp/galpi-check."):
            raise ValueError("Disposable PostgreSQL required")
        self.live = live
        self.out = out
        self.allowed = set()
        self.calls = []

    def allow(self, examples):
        for raw in examples.values():
            lines = collection_text.paragraphs(collection_text.roots(raw))
            self.allowed.add(digest(dump(lines).encode()))

    mock_answer = staticmethod(fixture)

    def packet(self, inputs):
        text = inputs[0]["content"]
        prefix = weekly_evidence.PROMPT + weekly_evidence.MARKER
        if not text.startswith(prefix):
            raise ValueError("Unexpected prompt")
        data = json.loads(text[len(prefix):])
        docs = data["documents"]
        hashes = {k: digest(dump(list(doc.values())).encode()) for k, doc in docs.items()}
        if (set(data) != {"week", "previousWeek", "today", "progress", "documents"}
                or not docs or not set(hashes.values()) <= self.allowed
                or not set(docs) <= {"P1", "P2", "C1", "C2"}
                or not set(data["progress"]) <= set(docs)
                or any(date.fromisoformat(data[k]).isoformat() != data[k] for k in ("week","previousWeek","today"))
                or inputs != [dict(role="user", content=prefix + dump(data))]):
            raise ValueError("Unexpected source outside the synthetic weekly test")
        return data, dict(documents=hashes, progress=data["progress"])

    async def stream(self, inputs, tools, final, cap):
        if tools or not final or len(inputs) != 1 or inputs[0]["role"] != "user":
            raise ValueError("Unexpected model use")
        data, scope = self.packet(inputs)
        started = time.monotonic()

        async def response():
            if self.live:
                async for event in super(WeeklyTrialModel, self).stream(inputs, [], True, cap):
                    yield event
            else:
                yield "response", dict(model="fixture", status="completed", usage={"total_tokens": 0},
                    output=[dict(type="message", role="assistant",
                                 content=[dict(type="output_text", text=self.mock_answer(data))])])

        async for event, payload in response():
            if event == "response":
                answer = "".join(visible_answer_text(item) for item in payload["output"] if item["type"] == "message")
                trace = dict(model=payload["model"], status=payload["status"], **scope,
                             seconds=round(time.monotonic() - started, 2), tokens=payload["usage"]["total_tokens"],
                             output_sha256=digest(answer.encode()))
                self.calls.append(trace)
                (self.out / "model-calls.json").write_text(json.dumps(self.calls, indent=2) + "\n")
                (self.out / f"synthetic-answer-{len(self.calls)}.txt").write_text(answer)
                print("MODEL", trace["model"], trace["status"], trace["seconds"], flush=True)
            yield event, payload
