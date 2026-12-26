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
