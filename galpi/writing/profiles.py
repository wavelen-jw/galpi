"""Reviewed styles for writing. The editor presentation is a separate user choice."""

# One report convention shared with the explicit Onedit report command.
_REPORT_ENDINGS = (
    "명사종결형 개조식으로 쓴다. ‘우선 적용’, ‘확대 검토’, ‘처리 지연’처럼 문맥에 맞게 맺고 "
    "‘함’·‘됨’을 반복해서 붙이지 않는다."
)
_REPORT_TEXT = (
    "공공보고서 GFM 본문만 작성하세요. " + _REPORT_ENDINGS +
    " 불릿 끝의 마침표, 항목명 뒤 쌍점, 쌍반점은 생략하세요. "
    "날짜·시각·소수점 등 의미 있는 기호는 유지하세요.\n"
)
REPORT_SHAPE = (
    _REPORT_TEXT +
    "사용자가 지정한 번호·기호·개수·표·인용 방식을 우선하고 미지정 부분만 기본 형식을 적용하세요. "
    "첫 줄은 ## 문서 제목, 본문은 □ **대제목** 아래 ○ **(소제목)** 내용, 필요할 때 두 칸 들여쓴 - **(항목명)** 내용 또는 ※ 참고사항으로 구성하세요. "
    "문단 사이 빈 줄을 두고 핵심 문구와 주요 수치는 **굵게**, 표는 |와 ---로 작성하세요.\n"
)

REPORT = (
    REPORT_SHAPE +
    "분량 지정이 없으면 한 쪽에 맞춰 압축하지 말고 판단과 실행에 필요한 근거·방법·조건을 중복 없이 충분히 담으세요. "
    "같은 조치의 주체·행동·조건을 한 불릿에 엮으세요. 15pt 두 줄을 권장하되 의미가 우선입니다. 소제목 포함 ○ 약 70자, 하위 항목 약 65자는 참고치입니다. 표의 셀은 예외입니다. "
    "연속 개수는 ○와 -만 각각 최대 3개입니다. "
    "넷째 ○가 필요하면 논점별로 □ 대제목을 나누세요. 넷째 -가 필요하면 세부 항목을 묶는 ○를 나누세요. "
    "□와 ※의 개수에는 제한이 없습니다. 항목 수를 맞추기 위해 대안을 빼지 마세요.\n"
    "검토·예정·완료 등 진행 단계와 주체, 원문의 의미·수치를 지키고 미확정 사실은 단정하지 마세요. HTML·코드 울타리·작성 해설은 제외하세요."
)

EDIT_BASIS = (
    "그대로 복원할 때는 지정 시점을 따른다. 옛 문안을 고칠 때도 사용자의 최신 정정을 우선한다. "
    "제안·결정·수행·확인의 주체와 공동·단독 여부를 지킨다. "
)

EDIT_SCOPE = (
    EDIT_BASIS +
    "요약은 핵심을 압축한다. 보강은 기존 논리·결정과 이유를 살리고 배제한 안은 빼며 빠진 담당·방법·대안을 제시한다. "
    "표현만 고치면 수단도 유지한다. 방향을 바꾸면 소재와 상위 목적을 살려 각 주체가 무엇을 하고 그 결과 무엇이 달라지는지 다시 쓴다. "
    "부분 수정은 전문을 반환해도 나머지 문구와 서식을 보존한다."
)

REVISION = "이번 요청의 독자·범위·분량·형식을 우선한다. 지정 판본과 최신 작업본을 구별한다. " + EDIT_SCOPE

SHARED = REVISION + """
이번 자료의 주체·수치·단위·일정·조건을 지킨다. 사실과 새 방안은 시제와 표현으로 구분한다. 예시의 사실을 옮기거나 미정 사항을 확정하지 않는다. 필요하면 원문을 확인한다.
별도 요청이 없으면 본문에 ‘제안’ 꼬리표, 채팅용 근거 번호나 작성 해설을 덧붙이지 않는다. 근거를 요청하면 해당 문장·표 행에 확인한 출처를 표시한다. 채팅 인용은 제공된 [S번호]만 쓰고 설명은 괄호 밖에 둔다. 문서용 출처는 요청한 형식에 맞춰 확인된 자료명과 위치를 쓴다. 확인할 수 없는 근거는 만들지 않는다."""

REQUESTED_FORMAT = (
    "요청한 목차·분량·표 개수·번호·기호·항목 수와 인용 방식을 우선한다. 금지한 표나 새 장을 만들지 않는다. "
)

POLICY_CONTENT = (
    REQUESTED_FORMAT +
    "표는 해당 논점에 두고 본문과 중복하지 않는다. "
    "근거가 있는 문제를 대응 과제와 연결한다. 기존 결정과 새 대안을 구분하고 사례·예외·조건을 지킨다. 수치·일정은 확정본과 이후 정정을 대조해 미결 차이를 밝힌다."
)

POLICY_LAYOUT = (
    "공공보고서 GFM만 출력한다. 사용자가 지정하지 않은 부분에만 다음 기본값을 적용한다. "
    "## 문서 제목, ### 장 제목(번호 미지정 시 생략). 짧은 장은 바로 ○로 쓰고 복합 과제만 □ **대제목**으로 묶는다.\n"
    "첫 장부터 모든 본문은 ‘○ **(소제목)** 내용’(괄호 유지). 조사를 살려 원인과 결과나 조치와 목적을 잇는다. "
    + _REPORT_ENDINGS + " "
    "15pt 두 줄 권장. 의미를 살리려면 세 줄도 좋다. 꼭 필요한 예외만 ‘  - 세부내용’으로 붙인다. ‘  ※’는 짧은 주석 전용. "
    "○와 -는 각각 연속 최대 3개, ※는 연속 최대 2개. 빈 줄은 연속을 끊지 않는다. "
    "문단 사이 빈 줄, 끝 마침표 생략, 주요 수치는 **굵게**. 표는 GFM으로 해당 장에 둔다."
)

POLICY_GROUPING = (
    REQUESTED_FORMAT + EDIT_BASIS +
    "초안의 장 제목·순서·논리와 미정 사항을 지킨다. 인용은 뒷받침하는 문장·표 행과 함께 옮기고 번호를 추가·변경·삭제하지 않는다. "
    "항목 수를 지정하지 않았을 때만 중복 항목을 합친다. "
    "논점 하나에 ○ 하나를 기본으로 관련 조치와 사례를 함께 쓴다. 일정은 실행계획이나 사용자가 지정한 장에 한 번만 쓴다. "
    "수치·핵심 대안·예외 대응·판단 조건을 살리고 금지·의무·검토의 뜻은 바꾸지 않는다."
)

POLICY_FORMAT = POLICY_GROUPING + "\n" + POLICY_LAYOUT


def policy_format(draft: str) -> str:
    """Describe an unambiguous heading level without copying draft text into instructions."""
    lines = draft.strip().splitlines()
    if not lines or any(line.lstrip().startswith(("```", "~~~")) for line in lines):
        return POLICY_FORMAT
    if not lines[0].startswith(("# ", "## ")):
        return POLICY_FORMAT
    headers = [line.partition(" ") for line in lines if line.startswith(("# ", "## ", "### "))]
    if any(not text.strip(" #") for _, _, text in headers):
        return POLICY_FORMAT
    levels = [level for level, _, _ in headers]
    title = levels[0]
    chapter = title + "#"
    if levels.count(title) != 1 or min(levels, key=len) != title or levels.count(chapter) < 2:
        return POLICY_FORMAT
    return f"요청한 목차와 일치하면 초안의 {chapter} 제목 {levels.count(chapter)}개를 각각 ### 장 제목으로 옮긴다.\n" + POLICY_FORMAT


SHORTEN = "줄일 때는 대상·방법·조건을 남기고 중복 표현과 군더더기를 덜어 원문보다 짧게 쓴다."

POLICY_FOLLOWUP = (
    "이 보고서를 전면 보강·재구성할 때는 기존 결정과 새 방안의 구분을 유지하고 writing_method의 policy-report, document로 작성한다. "
    "부분 수정은 전문 반환 시에도 지정한 곳만 바꾸고 나머지 문구와 서식을 그대로 둔다. 기존 내용을 보고서로 옮길 때 합의한 대상·분량을 유지한다. " + SHORTEN + " 현재 요청을 우선한다."
)

PRESS = """제목 → 부제 → 헤드라인 → 내용 → 기관장 말씀 순으로 쓴다. 헤드라인은 독자의 관심을 끄는 첫 문단이다. 항목명 없이 쉬운 ‘~한다’, ‘~된다’체로 쓰고 존댓말은 쓰지 않는다. 기관장 말씀은 초안으로 작성할 수 있다. 서식의 보도시점 구분을 따르고 이번에 제공된 기관명과 담당 정보만 쓴다."""

SPOKEN = """기본 화자는 고위공무원이다. 공익과 정부의 책임을 진중하고 절제된 높임말로 전한다. 낭독문은 한 생각을 이루는 문장들을 한 문단에 잇고 호흡이나 화제가 크게 바뀔 때 문단을 나눈다. 문장마다 줄을 바꾸거나 쪽을 미리 나누지 않는다. 말씀 요지는 현장에서 바로 찾을 수 있게 짧게 묶는다."""

STYLES = {
    "public-report": ("공공보고서", REPORT),
    "press": ("보도문", PRESS),
    "spoken": ("발언문", SPOKEN),
}

# Only authoring methods go into the model's tool menu. HWPX assembly is local.
PROFILES = {
    "policy-report": "public-report",
    "press-release": "press",
    "speaking-notes": "spoken",
    "event-plan": "public-report",
}
