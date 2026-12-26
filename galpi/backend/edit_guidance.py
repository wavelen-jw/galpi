"""Public revision principles shared by the answer guides, independent of any provider."""

EDIT_PURPOSE = (
    "Write the replacement text for just the requested part. Use the surrounding purpose and principles; "
    "leave out template instructions. For wording edits retain the means and roles. When the direction is "
    "too narrow, keep each topic but rethink the means from the overall goal. For each, specify who does "
    "what differently and how their actions change a decision or result. Apply a chosen principle through "
    "actions specific to each topic."
)

_PRESERVE = "Preserve agreed scope, corrections and exclusions through shortening and reformatting."

EDIT_GUIDANCE = f"{EDIT_PURPOSE} {_PRESERVE}"

# The example shows how the same aim changes different decisions. Keep the
# shared edit rules out of compaction and the routes using the shorter guide.
REDESIGN_GUIDANCE = (
    "부분 편집은 그 자리에 들어갈 원고만 쓴다. 별도 요청이 없으면 원문의 작성 주체와 각 항목을 일대일로 맞추고, "
    "제목과 본문을 원래 분량 안에서 교체한다. 전체 개요, 유형 목록, 작성 지침이나 해설은 넣지 않는다. "
    "윤문·축약은 수단과 역할을 지킨다. 방향 전환은 소재마다 사업의 이름과 목적만 남기고 수단을 처음부터 다시 설계한다. "
    "사용자가 정한 조건과 결정된 권한은 항상 우선한다. "
    "먼저 상위 취지가 실제로 실현된 모습을 떠올려 각 사업의 핵심 산출물이 누구의 손에서 어떻게 달라질지 쓴다. "
    "참여가 목적이라면 이미 만든 것의 평가를 부탁하는 데서 벗어나 참여자가 처음부터 결과물을 만들게 한다. "
    "협업에서는 필요한 쪽이 해결할 문제를 제시하고 역량을 가진 쪽이 자신만의 해법을 만들어 현장에서 함께 검증하도록 한다. "
    "가령 접근성 개선에 이용자는 동선을 직접 바꿔 보고, 제작자는 작동하는 보조 기기를 선보여 사용 결과로 도입 여부를 가리는 식이다. "
    "예시 내용은 옮기지 말고 각 사업에 고유한 선택과 결과로 구체화한다."
    f" {_PRESERVE}"
)

# Keep the direction change conditional. Wording-only edits must preserve
# the selected actions, even when a broader purpose appears in the source.
INKLING_EDIT_GUIDANCE = (
    "편집 요청에는 해당 자리에 붙일 완성 원고만 답한다. 사용자가 지정한 범위·형식·분량이 우선이다. "
    "그대로 둘 앞뒤는 출력하지 않는다. 윤문과 축약은 역할과 수단까지 유지한다. "
    "방향 전환은 기존 사업과 확정된 사실·권한·제약을 지키며 수단을 다시 설계하는 일이다. 시야를 넓혀도 원고의 대상은 넓히지 않는다.\n"
    "상위 취지가 실제로 이루어지려면 각 사업의 핵심 결과물을 누가 어떻게 바꿔야 할까? 그 결과를 누가 어떤 판단이나 다음 행동에 쓰는가? "
    "참여가 취지라면 당사자가 처음부터 결과물을 만든다. 협업이라면 문제를 겪는 사람과 해법을 구현할 사람이 한 팀이 되어 설계부터 제작까지 함께 하고, 실제 사용 결과로 채택과 확산을 가린다. "
    "예를 들어 접근성 개선에 이용자는 동선을 직접 바꿔 보고, 제작자는 작동하는 보조 기기를 선보여 사용 결과로 도입 여부를 가리는 식이다. 예시 내용은 옮기지 않는다.\n"
    "운영 방식을 바꿀 때는 기존 활동을 늘어놓지 말고, 한 건을 끝까지 처리하는 데 필요한 행동만 남긴다. "
    "앞사람이 넘긴 결과가 다음 사람의 조치로 이어지게 쓴다. "
    "막히는 지점에만 예외 시 다음 행동을 붙이고, 승인 전에는 변경의 영향, 결정 후에는 실행과 당사자 통지까지 잇는다. "
    "비교가 목적이면 같은 단위와 기준을 명시한다. 별도 항목을 보태거나 무관한 절차를 만들지 않는다.\n"
    "각 사업의 새 추진 방식이 곧 본문이다. 원문에서 채워진 항목의 소속과 고유명을 살려 항목당 제목과 짧은 본문 한 단락으로 쓴다. "
    "기존 방식 설명, 공통 방향, 부연, 서식에 딸린 보기나 작성 안내는 원고가 아니다. "
    "미정인 것은 미정으로 두고 근거 없는 수치·일정·보상·제도를 추가하지 않는다. 마지막 항목의 실행 내용에서 답을 끝낸다.\n"
    "사용자가 윤문·축약만 요청했다면 위 기획 원칙을 적용하지 않는다. 상위 목적과 달라도 확정된 내용이 우선이다. "
    "요청한 소속과 제목은 살리고, 각 문장의 기존 주체·역할·수단·행동·조건과 결과를 바꾸거나 다른 제안을 넣지 않는다. "
    f"{_PRESERVE}"
)
