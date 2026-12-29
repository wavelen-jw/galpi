"""Allow only the two ordered sets of freshly generated synthetic staff or department plans."""

import json

from galpi import collection_text, weekly_department
from galpi.backend.store import digest, dump
from galpi_weekly_model import WeeklyTrialModel

PERIOD = dict(start="2027-01-11", end="2027-01-17")
ORIGINAL = ("planning", "service", "field")
CORRECTED = ("planning", "service", "revised")


class DepartmentTrialModel(WeeklyTrialModel):
    def allow_department(self, examples, *, bureau=False):
        sets = [ORIGINAL, CORRECTED]
        if not self.live and not bureau:
            sets += [("first_date", "second_date"), ("second_date", "first_date")]
        self._authorize(examples, sets, bureau)

    def allow_handoff(self, files, *, bureau):
        if self.live:
            raise ValueError("Handoff fixture is local only")
        self._authorize(files, [("combined", "service"), ("service", "combined")] if bureau else [CORRECTED], bureau)

    def _authorize(self, examples, sets, bureau):
        self.bureau = bureau
        self.prefix = (weekly_department.BUREAU_PROMPT + weekly_department.BUREAU_MARKER if bureau else
                       weekly_department.PROMPT + weekly_department.MARKER)
        self.authorized = {}
        for keys in sets:
            docs = {}
            for i, key in enumerate(keys, 1):
                lines = collection_text.paragraphs(collection_text.roots(examples[key]))
                docs[f"D{i}"] = {str(n): line for n, line in enumerate(lines, 1)}
            self.authorized[keys] = dict(**PERIOD, documents=docs)

    def packet(self, inputs):
        for keys, data in self.authorized.items():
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

        if len(data["documents"]) == 2 and self.bureau:
            return dump(dict(tasks=[dict(title="행정AI 사용자 교육", details=[detail(
                "1월 12일 시청 대회의실에서 20명 대상 문서 검색 및 개인정보 비식별 실습",
                ref("D1", "비식별"), ref("D2", "비식별"))])], questions=[]))
        if len(data["documents"]) == 2:
            return dump(dict(tasks=[], questions=[
                detail("설명회 날짜가 1월 11일인지 1월 12일인지 확인",
                       ref("D1", "설명회 개최"), ref("D2", "설명회 개최"))]))
        tasks = [
            dict(title="행정AI 사용자 교육", details=[
                detail("1월 12일 시청 대회의실에서 20명 대상 문서 검색 및 개인정보 비식별 실습",
                       ref("D1", "문서 검색"), ref("D2", "비식별"))]),
            dict(title="민원센터 현장점검", details=[
                detail("1월 13일 가람센터 현장점검", ref("D1", "가람센터")),
                detail("1월 14일 누리센터 현장점검", ref("D2", "누리센터"))]),
            dict(title="민원 누리집 접근성 개선", details=[
                detail("1월 11일 접근성 개선안 국장 결재", ref("D3", "결재"))]) if self.bureau else
            dict(title="민원 누리집 점검", details=[
                detail("1월 11일 누리집 접근성 검사", ref("D3", "1월 11일"))]),
        ]
        refs = [ref(key, "최종본") for key in ("D1", "D3")]
        questions = []
        if "1월 13일" in dump(data["documents"]["D3"]):
            questions.append(detail("민원안내서 최종본 배포일이 1월 13일과 1월 15일 중 언제인가요?", *refs))
        else:
            tasks.append(dict(title="민원안내서 배포", details=[detail("1월 15일 최종본 배포", *refs)]))
        return dump(dict(tasks=tasks, questions=questions))
