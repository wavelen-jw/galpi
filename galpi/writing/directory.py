"""Shared user-facing metadata. Never feed the display copy into model instructions."""
from ..backend.store import digest
from . import catalog, preferences

_USAGE = {
    "policy-report": (
        "보고서·문서작성",
        "추진배경, 현황과 문제점, 개선방안, 추진일정을 담은 보고서를 작성하거나 기존 보고서를 보완합니다.",
        "첨부한 민원 상담 실적을 바탕으로 부서장에게 보고할 개선안을 작성해 줘. 전화와 방문 상담 실적을 비교하고 다음 달 추진일정을 넣어 줘.",
    ),
    "press-release": (
        "보고서·문서작성",
        "정책 변화와 주민이 체감할 효과, 이용 방법을 보도자료로 정리합니다.",
        "첨부한 야간 민원실 운영계획으로 보도자료를 써 줘. 이용 시간과 신청 방법을 강조해 줘.",
    ),
    "speaking-notes": (
        "보고서·문서작성",
        "행사계획이나 정책보고서를 바탕으로 청중 앞에서 바로 읽을 인사말·축사·모두말씀을 작성합니다.",
        "주민 간담회에서 구청장이 전할 2분 분량의 인사말을 써 줘. 주민 제안에 대한 감사로 시작해 줘.",
    ),
}

# Optional examples in the market UI. These are never part of a writing guide.
SUGGESTIONS = {
    "policy-report": [
        "첨부한 사업계획에서 예상되는 문제점과 대응 방안을 한 쪽으로 정리해 줘.",
        "기존 보고서에서 의사결정이 필요한 사항을 앞에 놓고 추진 일정은 표로 정리해 줘.",
    ],
    "press-release": [
        "첨부한 지원사업 공고를 주민들이 이해하기 쉬운 보도자료로 바꿔 줘.",
        "기존 보도자료에서 바뀌는 대상과 시행일이 첫 문단에 드러나도록 다듬어 줘.",
    ],
    "speaking-notes": [
        "행사계획을 참고해 자원봉사자에게 감사를 전하는 짧은 축사를 써 줘.",
        "첨부한 회의 안건을 바탕으로 회의 시작 때 전할 모두말씀을 작성해 줘.",
    ],
}

_SEARCH = {
    "policy-report": ("현황 정리·분석·기획", ["기획보고서", "행사계획", "업무계획", "결과보고"]),
    "press-release": ("독자가 체감할 변화", ["언론 배포"]),
    "speaking-notes": ("행사 발언과 인사말", ["인사말", "축사", "모두말씀", "낭독문", "개회사", "발언문"]),
}


def published_key(key):
    return "personal-" + digest(("migration:" + key).encode())[:16]


# Legacy shortcuts and labels belong only to the picker and market search.
SEARCH_NAMES = {published_key(key): (key, short) for key, (short, _) in _SEARCH.items()}


def entries():
    """Project reviewed editions without changing their IDs, guides or hashes."""
    for item in catalog():
        key = item["key"]
        if item.get("operation") or not item.get("styleTitle"):
            continue
        field, description, example = _USAGE[key]
        short, aliases = _SEARCH[key]
        yield dict(item, field=field, short=short, aliases=aliases,
                   description=description, example=example)


def registered(db, owner, *, include_removed=False):
    """Only selectable writing guides. Local operations have a separate registry."""
    if owner.startswith("@account-"):
        return  # Member guides come from the published and personal skill catalog.
    items = list(entries())
    modes = preferences.modes(db, owner, [i["key"] for i in items])
    for item in items:
        mode = modes.get(item["key"], "auto")
        if mode != "off" or include_removed:
            yield dict(item, automatic=mode == "auto", removed=mode == "off")
