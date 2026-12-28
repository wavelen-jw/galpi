"""Opt-in real model for the synthetic 47-agency browser test in a fresh database."""

from hashlib import sha256
import json
import os
import time
from typing import Any

from galpi.backend.runtime import Luna, visible_answer_text
from galpi.collection_analysis import analyze
from galpi.collection_reading import MARKER


# The only attachments accepted from disk for a live run are the generated
# trial request, initial 20-person response, 25-person correction and optional 28.
TRIAL_HASHES = {
    "request": "9acdf5331cce3498ccd9a5451ec718a11caca76a16c5489577336372bfcfc173",
    "0": "970d9ebd4539e3b77d54438b13ed653f3c25e715f4ef8b5b5ed8028605c68871",
    "fix-25": "4503f049778364f72922d095681760449076b5d38d79b3b403be288c5b67283e",
    "fix-28": "bea079e9abcdedbbfde653c779b8c1198ab9737801443731b0d0d5413e79bdc8",
}


class SyntheticReportModel(Luna):
    def __init__(self, out):
        super().__init__()
        if os.getenv("GALPI_TEST_PG") != "1" or not os.getenv("PGHOST", "").startswith("/tmp/galpi-check."):
            raise ValueError("Use scripts/isolated_postgres.sh")
        self.path = out / "model-requests.json"
        self.calls = []
        self.allowed = set()

    def allow(self, docs):
        # File inputs are pinned before any use. Other documents were created
        # from synthetic manuscripts by the test itself, including the expected
        # contents of the new and edited submissions made through the browser.
        if os.getenv("GALPI_SYNTHETIC_WORKS_FIXTURES") and any(
            sha256(docs[k]).hexdigest() != v
            for k, v in TRIAL_HASHES.items() if k != "fix-28" or k in docs
        ):
            raise ValueError("Only the approved synthetic WORKS attachment set can be replayed")
        for key, raw in docs.items():
            if key not in ("request", "blank"):
                body = analyze(raw)["body"]
                assert isinstance(body, list)
                self.allowed.add("\n".join(body))

    async def stream(self, inputs, tools, final, cap):
        if tools or not final or not self.allowed:
            raise ValueError("Synthetic report calls only")
        text = inputs[0]["content"]
        trace: dict[str, Any]
        started = time.monotonic()
        if len(inputs) == 1 and MARKER in text:
            group = json.loads(text.split(MARKER, 1)[1])
            if not set(group.values()) <= self.allowed:
                raise ValueError("Unexpected synthetic source")
            trace = dict(stage="read", documents={k: sha256(v.encode()).hexdigest() for k, v in group.items()})
        elif len(inputs) == 1 and "제출 자료(JSON)\n" in text:
            data = json.loads(text.split("제출 자료(JSON)\n", 1)[1])
            trace = dict(stage="draft", applied=data["applied"], changed=data["changed"],
                         prior="previous" in data, total=data["slots"]["M1"],
                         comparison=data["stage"].get("M1Change"),
                         protected=len(data.get("previous", {}).get("protected", [])))
            if data.get("responses"):
                trace["responses"] = {
                    group["field"]: dict(covered=data["slots"][total],
                                         counts={v: data["slots"][k] for k, v in group["answers"].items()})
                    for total, group in data["responses"].items()
                }
        elif len(inputs) == 3 and inputs[1]["role"] == "assistant":
            trace = dict(stage="format")
        else:
            raise ValueError("Unexpected request")
        async for event, payload in super().stream(inputs, tools, final, cap):
            if event == "response":
                assert isinstance(payload, dict)
                response: dict[str, Any] = payload
                answer = "".join(visible_answer_text(item) for item in response["output"] if item["type"] == "message")
                trace.update(
                    model=response["model"], status=response["status"], tokens=response["usage"]["total_tokens"],
                    seconds=round(time.monotonic() - started, 2), output_sha256=sha256(answer.encode()).hexdigest(),
                )
                self.calls.append(trace)
                self.path.write_text(json.dumps(self.calls, ensure_ascii=False, indent=2) + "\n")
                print("MODEL", trace["stage"], trace["model"], trace["status"], trace["seconds"], flush=True)
            yield event, payload
