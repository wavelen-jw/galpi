"""Reviewed styles for writing. The editor presentation is a separate user choice."""

from .definition import PACKAGES

_policy = PACKAGES["policy-report"][1]
_press = PACKAGES["press-release"][1]
_spoken = PACKAGES["speaking-notes"][1]
SOURCE_RULES = _policy["기본 원칙"]
REPORT_DRAFT = _policy["1차 집필"]
REPORT_SHAPE = _policy["일반 서식"]
POLICY_SHAPE = _policy["출력 서식"]
FINISH = _policy["2차 편집"]
PAGE = _policy["한 쪽 분량"]
PRESS_CONTENT = _press["기본 원칙"]
PRESS = "## 출력 서식\n\n" + _press["출력 서식"]
SHARED = "목적과 독자에 맞춰 핵심 쟁점과 판단 근거를 분명히 하고 실행할 방안을 구체화한다. " + SOURCE_RULES
SPOKEN = _spoken["출력 서식"]
REPORT = SHARED + "\n" + REPORT_SHAPE


def author_guide(item):
    if item.get("singlePass"):
        return item["shared"] + "\n\n" + item["method"]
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


def policy_followup(*, method_only, key="policy-report"):
    selection = key if method_only else key + ", document"
    return _policy["후속 요청"].format(selection=selection, shorten=SHORTEN)


STYLES = {
    "public-report": ("공공보고서", REPORT_SHAPE),
    "press": ("보도문", PRESS),
    "spoken": ("발언문", SPOKEN),
}

# Only authoring methods go into the model's tool menu. HWPX assembly is local.
PROFILES = {key: meta["style"] for key, (meta, _) in PACKAGES.items()}
PURPOSES = {key: meta["purpose"] for key, (meta, _) in PACKAGES.items()}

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

def draft_key(key):
    return "report" if key == "policy-report" else "draft_" + key
