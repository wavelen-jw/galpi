"""Permit one precise synthetic document set, independent of workspace and source IDs."""

import json

from galpi import collection_text, weekly_plan
from galpi.backend.store import digest, dump
from galpi_weekly_model import WeeklyTrialModel

PERIOD = dict(today="2027-01-07", start="2027-01-11", end="2027-01-17", previous="D1")


class PlanTrialModel(WeeklyTrialModel):
    def allow_plan(self, files, prior):
        self.allow(files)
        lines = collection_text.paragraphs(collection_text.roots(files[prior]))
        self.prior = digest(dump(lines).encode())

    def packet(self, inputs):
        prefix = weekly_plan.PROMPT + weekly_plan.MARKER
        text = inputs[0]["content"]
        if not text.startswith(prefix):
            raise ValueError("Unexpected weekly plan prompt")
        data = json.loads(text[len(prefix):])
        docs = data["documents"]
        hashes = {k: digest(dump(list(doc.values())).encode()) for k, doc in docs.items()}
        if (data != dict(**PERIOD, documents=docs) or set(docs) != {"D1", "D2", "D3"}
                or any(list(doc) != [str(i + 1) for i in range(len(doc))] for doc in docs.values())
                or hashes["D1"] != self.prior or set(hashes.values()) != self.allowed or len(self.allowed) != 3
                or inputs != [dict(role="user", content=prefix + dump(data))]):
            raise ValueError("Source outside the approved weekly plan trial")
        (self.out / "synthetic-input.json").write_text(json.dumps(data, ensure_ascii=False, indent=2))
        return data, dict(documents=hashes, **PERIOD)

    @staticmethod
    def mock_answer(data):
        def ref(term):
            return next(f"{key}:{n}" for key, doc in data["documents"].items()
                        for n, line in doc.items() if term in line)

        return dump(dict(
            tasks=[
                dict(title="행정AI 시범운영 추진",
                     details=["참여기관 설명회 개최(1.12.)", "기관별 수요조사 마감(1.14.)"],
                     refs=[ref("설명회"), ref("수요조사")]),
                dict(title="민원 안내 서비스 품질 점검",
                     details=["다국어 안내문 점검(1.13.)", "누리집 접근성 검사(1.15.)"],
                     refs=[ref("다국어"), ref("접근성")]),
            ],
            questions=[dict(text="협의회 날짜 확정 여부를 확인해 주세요.", refs=[ref("협의회")])],
        ))
