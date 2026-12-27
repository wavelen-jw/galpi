"""Reviewed styles for writing. The editor presentation is a separate user choice."""

SOURCE_RULES = (
    "원자료와 최신 정정에 따라 주체·수치·단위·조건·예외와 결정 상태를 지킨다. "
    "관측 사실과 추정, 확정 사항과 새 제안을 구별한다. 부분 수정은 지정한 범위만 고친다. "
    "근거를 요청하면 해당 내용에 확인한 출처를 표시한다."
)

SHARED = "목적과 독자에 맞춰 핵심 쟁점과 판단 근거를 분명히 하고 실행할 방안을 구체화한다. " + SOURCE_RULES

# The shared first draft uses this in place of the full catalog guide.
# Selection and formatting still use the same pinned skill.
REPORT_DRAFT = """사용자가 요청한 목적과 범위에 맞춰 제목에 이어 필요한 내용을 구성한다. 핵심 판단과 전달하려는 메시지가 분명하게 드러나도록 논리적으로 구성하고, 판단에 필요한 내용은 충실하게 담되 중복과 불필요한 설명을 줄여 간결하게 작성한다.

원자료의 주체·대상·기준 시점·수치·단위·조건·예외와 결정 상태를 정확히 반영한다. 최신 정정을 적용하고 나머지 조건은 유지한다. 사실과 해석, 추정과 제안을 구분하며, 수치와 계산은 현황의 의미를 설명하거나 판단을 뒷받침하는 데 필요한 범위에서 제시한다.

현황을 단순히 나열하지 않고 주요 변화와 특징, 그 의미와 시사점을 도출한다. 현황만 요청한 경우에는 분석과 해석상 한계까지만 다룬다.

개선이 필요하면 달성하려는 목적을 중심으로 목표 달성을 가로막는 핵심 문제와 기존 방식의 한계를 분석한다. 확인된 근거를 바탕으로 개선 필요성과 방향을 도출하고, 필요한 경우 대안을 같은 기준으로 비교하여 제안한 방안이 더 적절한 이유와 남는 한계를 설명한다.

추진방안은 앞서 분석한 문제에 대응하도록 구성한다. 기존 운영에서 무엇을 바꾸고, 그 변화가 어떻게 문제를 해결하며 목표 달성에 기여하는지 분명하게 설명한다. 업무 여건과 제약을 고려하여 실행 주체·방법·절차를 필요한 수준으로 구체화한다.

각 항목이 서로 연결되도록 하되, 같은 판단과 근거는 가장 적합한 위치에서 한 번만 설명한다. 요약·대안표·기대효과·결정 요청은 사용자 요청이나 판단에 필요할 때만 둔다. 검토 사항을 모두 별도 절로 나열하지 않는다."""

REPORT_SHAPE = """사용자가 지정한 서식·분량을 우선하고 나머지는 다음 공통 원칙을 따른다.
- 첫 줄은 ## 문서 제목으로 쓰고 ### 장 제목과 □ **대제목**은 필요할 때만 별도 문단에 둔다.
- 본문은 ○ **(소제목)** 내용, 세부 설명은 두 칸 들여쓴 - 내용, 주석은 ※로 구분한다.
- 하나의 불릿에는 하나의 핵심 내용을 담는다. 소제목과 공백을 포함해 60자 이내로 작성하고, 불가피한 경우에만 90자까지 허용한다.
- 같은 불릿 기호는 최대 3개까지 연속해서 쓴다.
- 명사종결형 개조식으로 쓰고 문단 사이에 빈 줄을 둔다. 주요 수치는 **굵게** 표시한다.
- 표는 해당 논점에 GFM으로 배치하고 머리행과 각 행의 열 수를 맞춘다."""

REPORT = SHARED + "\n" + REPORT_SHAPE


def author_guide(item):
    return "\n".join(part for part in (item.get("shared", SHARED), item["title"], item.get("inputs"), item.get("method")) if part)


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

SHORTEN = "줄일 때는 대상·방법·조건을 남기고 중복 표현과 군더더기를 덜어 원문보다 짧게 쓴다."


def policy_followup(*, method_only):
    selection = "policy-report" if method_only else "policy-report, document"
    return (
        f"이 보고서를 전면 보강·재구성할 때는 기존 결정과 새 방안의 구분을 유지하고 writing_method의 {selection}로 작성한다. "
        "부분 수정은 전문 반환 시에도 지정한 곳만 바꾸고 나머지 문구와 서식을 그대로 둔다. "
        "기존 내용을 보고서로 옮길 때 합의한 대상·분량을 유지한다. " + SHORTEN + " 현재 요청을 우선한다."
    )


PRESS = (
    "보도시점이 있으면 온라인·지면 구분을 살려 제목 앞에 둔다. ## 제목 아래에 - 부제를 두고 빈 줄 뒤에 "
    "첫 문단과 본문, 기관장 말씀을 쉬운 ‘~한다’체로 쓴다. 공개용 담당 정보는 끝에 둔다."
)

SPOKEN = (
    "청중에게 직접 말하듯 절제된 높임말을 쓴다. 낭독문은 호흡과 화제에 따라 문단을 나누고 "
    "발언 요지는 현장에서 바로 찾을 수 있게 짧게 묶는다."
)

STYLES = {
    "public-report": ("공공보고서", REPORT_SHAPE),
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

# Short selection labels only. They never enter the document or its style digest.
ATTACHMENT = (
    "Distinguish cited file facts, user decisions and "
    "your proposals. Compare editions and corrections before resolving conflicting figures or dates."
)

SELECT = (
    "새 문서를 작성하거나 전면 재구성할 때 결과물에 맞는 작성법을 조회한다. "
    "질문·검토·단순 요약·부분 수정이거나 맞는 작성법이 없으면 조회하지 않는다. "
    "부분 수정은 지정 범위 밖의 문구와 서식을 유지한다."
)

TARGET_PRIORITY = "이번 요청이 우선입니다."
REMAINING = "이미 받은 작성법은 그대로 사용합니다. 다른 결과물이 필요할 때만 선택합니다."

FINISH = (
    "사용자 원요구와 최신 정정을 우선한다. 최초 원고의 핵심 판단·근거·사실·조건을 살리면서 "
    "중복을 덜고 순서와 표현을 다듬어 지정한 형식과 분량의 최종 문서만 작성한다."
)
PAGE = "제목과 표를 포함해 한 쪽에 들어가도록 판단에 필요한 근거와 조건을 중심으로 압축한다."


def draft_key(key):
    return "report" if key == "policy-report" else "draft_" + key


PURPOSES = {
    "policy-report": "보고용 문서 작성·전면 재구성",
    "press-release": "언론에 배포할 소식",
    "speaking-notes": "낭독 원고나 발언 요지",
    "event-plan": "행사 진행 순서와 역할 분담",
}
