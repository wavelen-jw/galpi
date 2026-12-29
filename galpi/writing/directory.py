"""Shared user-facing metadata. Never feed the display copy into model instructions."""
from ..backend.store import digest
from . import catalog, preferences

_USAGE = {
    "policy-report": (
        "보고서·문서작성",
        "추진배경, 현황과 문제점, 개선방안, 추진일정을 담은 보고서를 작성하거나 기존 보고서를 보완합니다.",
        "첨부한 민원 상담 실적을 바탕으로 부서장에게 보고할 개선안을 작성해 줘. 전화와 방문 상담 실적을 비교하고 다음 달 추진일정을 넣어 줘.",
    ),
    "weekly-compilation": (
        "업무 자동화",
        "부서별 주간업무보고 한글 파일을 원하는 순서로 합칩니다. 첫 쪽에 요약을 추가할 수 있습니다.",
        "기획과와 운영과의 주간업무보고 파일을 차례로 올리고 첫 쪽 요약을 선택하세요.",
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

_SEARCH = {
    "policy-report": ("현황 정리·분석·기획", ["기획보고서", "행사계획", "업무계획", "결과보고"]),
    "weekly-compilation": ("여러 HWPX 합치기", ["주간업무보고 취합"]),
    "press-release": ("독자가 체감할 변화", ["언론 배포"]),
    "speaking-notes": ("행사 발언과 인사말", ["인사말", "축사", "모두말씀", "낭독문", "개회사", "발언문"]),
}


def published_key(key):
    return "personal-" + digest(("migration:" + key).encode())[:16]


# Legacy shortcuts and labels belong only to the picker and market search.
SEARCH_NAMES = {published_key(key): (key, short) for key, (short, _) in _SEARCH.items()
                if key != "weekly-compilation"}


def entries(*, operations_only=False):
    """Project reviewed editions without changing their IDs, guides or hashes."""
    for item in catalog(operations_only=operations_only):
        key = item["key"]
        if not item.get("styleTitle") and item.get("operation") != "compile-hwpx":
            continue
        field, description, example = _USAGE[key]
        short, aliases = _SEARCH[key]
        title = "파일 합치기" if item.get("operation") == "compile-hwpx" else item["title"]
        yield dict(item, title=title, field=field, short=short, aliases=aliases,
                   description=description, example=example)


def registered(db, owner, *, include_removed=False):
    if owner.startswith("@account-"):
        yield from entries(operations_only=True)
        return
    items = list(entries())
    modes = preferences.modes(db, owner, [i["key"] for i in items if not i.get("operation")])
    for item in items:
        mode = modes.get(item["key"], "auto")
        if mode == "off" and not include_removed:
            continue
        if item.get("operation"):
            yield item
        else:
            yield dict(item, automatic=mode == "auto", removed=mode == "off")
