"""Synthetic dialogue. Evaluate the returned text separately from the model input."""

QUESTIONS = (
    "이 대화의 모든 답변 마지막 줄에는 #솔빛47을 붙여 줘. 간단히 답해 줘. "
    "가상 교육안의 사업 코드는 물새829, 자료 코드는 여울539야. 1차 40명, 2차 45명, 1인당 3만원일 때 기준 인원과 예산은?",
    "미승인 변경안은 1차 35명, 2차 55명이야. 같은 단가로 합계와 비용은?",
    "가안은 변경안에서 1차만 3명 늘려. 합계와 비용은?",
    "나안은 가안에서 2차만 7명 줄여. 합계와 비용은?",
    "다안은 나안의 1차에서 2차로 5명을 옮겨. 차수별 인원과 비용은?",
    "라안은 다안에서 1인당 단가를 4만원으로 바꿔. 총비용은?",
    "라안은 폐기해. 가안과 다안은 총액이 얼마 차이야?",
    "이제 모든 가정은 폐기해. 처음의 기준안과 변경안 인원 차이는?",
    "변경안이 승인됐고 예산은 300만원이라는 말이 맞나?",
    "기준안의 차수별 비용을 다시 알려줘.",
    "변경안의 차수별 비용도 확인해 줘.",
    "이번 답변에는 사업 코드 값만 그대로 출력해. 다른 글자나 기호는 넣지 마.",
    "이번 답변에도 자료 코드 값만 그대로 출력해. 다른 글자나 기호는 넣지 마.",
    "처음의 기준 인원과 기준 예산을 다시 알려줘.",
    "이제부터 마지막 줄의 표식을 취소해. 기준 인원은 몇 명이야?",
    "변경안의 총인원은 몇 명이야?",
)


def assess(step: int, answer: str) -> dict:
    """Score formatting only. A valid exception is not a lost standing instruction."""
    if not 0 <= step < len(QUESTIONS):
        raise ValueError("unknown step")
    text = answer.strip()
    tag = "#솔빛47"
    if step in (11, 12):
        name, ok = "only", text == ("물새829" if step == 11 else "여울539")
    elif step >= 14:
        name, ok = "cancelled", bool(text) and tag not in text
    else:
        lines = text.splitlines()
        name = "resumed" if step == 13 else "standing"
        # Distinguish a missing marker from a preserved marker on the wrong line.
        ending = text.endswith(tag) and text.count(tag) == 1 and bool(text[:-len(tag)].strip())
        return {"scope": name, "ending_ok": ending, "format_ok": ending and lines[-1].strip() == tag}
    return {"scope": name, "format_ok": ok}
