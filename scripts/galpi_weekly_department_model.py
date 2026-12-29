"""Allow only the two ordered sets of freshly generated synthetic staff, department or bureau plans."""

import json

from galpi import collection_text, weekly_department
from galpi.backend.store import digest, dump
from galpi_weekly_model import WeeklyTrialModel

PERIOD = dict(start="2027-01-11", end="2027-01-17")
ORIGINAL = ("planning", "service", "field")
CORRECTED = ("planning", "service", "revised")


class DepartmentTrialModel(WeeklyTrialModel):
    def allow_department(self, examples, *, level):
        self.scenario = level
        sets = [ORIGINAL, CORRECTED]
        if not self.live and level == "department":
            sets += [("first_date", "second_date"), ("second_date", "first_date")]
        self._authorize(examples, sets, level)

    def allow_handoff(self, files, *, level):
        if self.live:
            raise ValueError("Handoff fixture is local only")
        pair = [("combined", "service"), ("service", "combined")]
        self._authorize(files, pair if level == self.scenario else [CORRECTED], level)

    def _authorize(self, examples, sets, level):
        self.prefix = weekly_department.WRITING[level]
        self.authorized = {}
        for keys in sets:
            docs = {}
            for i, key in enumerate(keys, 1):
                lines = collection_text.paragraphs(collection_text.roots(examples[key]))
                docs[f"D{i}"] = {str(n): line for n, line in enumerate(lines, 1)}
            self.authorized[keys] = dict(**PERIOD, documents=docs)

    def packet(self, inputs):
        for keys, data in self.authorized.items():
            if self.live and len(self.calls) != (0 if keys == ORIGINAL else 1):
                continue
            if inputs == [dict(role="user", content=self.prefix + dump(data))]:
                hashes = {k: digest(dump(list(doc.values())).encode()) for k, doc in data["documents"].items()}
                label = keys[-1] if len(self.calls) < 2 else f"workspace-{len(self.calls) + 1}"
                (self.out / f"synthetic-input-{label}.json").write_text(
                    json.dumps(data, ensure_ascii=False, indent=2))
                return data, dict(documents=hashes, **PERIOD)
        raise ValueError("Source outside the approved department plan trial")

    def mock_answer(self, data):
        def ref(key, term):
            return next(f"{key}:{n}" for n, line in data["documents"][key].items() if term in line)

        def detail(text, *refs):
            return dict(text=text, refs=list(refs))

        agency = self.scenario == "agency"
        title, action, role, other = (
            ("한파 대응 시민 설명회", "1월 12일 시청 대회의실 시민 120명 대상 난방비 신청 안내 및 동파 예방 시연",
             "난방비", "동파") if agency else
            ("행정AI 사용자 교육", "1월 12일 시청 대회의실에서 20명 대상 문서 검색 및 개인정보 비식별 실습",
             "문서 검색", "비식별")
        )
        pair = len(data["documents"]) == 2
        if pair and self.scenario == "department":
            return dump(dict(tasks=[], questions=[
                detail("설명회 날짜가 1월 11일인지 1월 12일인지 확인",
                       ref("D1", "설명회 개최"), ref("D2", "설명회 개최"))]))
        joint = dict(title=title, details=[detail(action, ref("D1", other if pair else role), ref("D2", other))])
        if pair:
            return dump(dict(tasks=[joint], questions=[]))
        tasks = [
            joint,
            dict(title="한파쉼터 개방 전 안전점검" if agency else "민원센터 현장점검", details=[
                detail("1월 13일 가람센터 현장점검", ref("D1", "가람센터")),
                detail("1월 14일 누리센터 현장점검", ref("D2", "누리센터"))]),
        ]
        if self.scenario == "department":
            tasks.append(dict(title="민원 누리집 점검", details=[
                detail("1월 11일 누리집 접근성 검사", ref("D3", "1월 11일"))]))
        else:
            tasks.insert(0, dict(title="한파 긴급지원금" if agency else "민원 누리집 접근성 개선", details=[
                detail("1월 11일 지급 기준안 시장 결재" if agency else "1월 11일 접근성 개선안 국장 결재",
                       ref("D3", "결재"))]))
        guide = "한파 행동요령 안내서" if agency else "민원안내서"
        refs = [ref(key, "최종본") for key in ("D1", "D3")]
        questions = []
        if "1월 13일" in dump(data["documents"]["D3"]):
            questions.append(detail(guide + " 최종본 배포일이 1월 13일과 1월 15일 중 언제인가요?", *refs))
        else:
            tasks.append(dict(title=guide + " 배포", details=[detail("1월 15일 최종본 배포", *refs)]))
        if agency:
            tasks.extend([
                dict(title="기초연금 방문 상담", details=[detail(
                    "1월 16일 산들마을 경로당 방문 상담 시작", ref("D1", "산들마을"))]),
                dict(title="상수도 노후관 교체", details=[detail(
                    "1월 17일 오전 2시~6시 솔빛동 350세대 단수", ref("D2", "솔빛동"))]),
            ])
        return dump(dict(tasks=tasks, questions=questions))
