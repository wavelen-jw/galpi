"""Owner-only dry runs of a proposed mapping. No files, chats or model requests are saved."""
import json
import re

from fastapi import HTTPException

from . import layout_map, template_fill


# These are fictional layout probes, never writing instructions or user examples.
_SHORT = "공공시설 이용 안내"
_LONG = "주민이 함께 사용하는 공공시설의 운영 시간을 늘리고 주말에도 온라인 예약 신청을 받습니다"
_SUBTITLES = (
    "신청 기간 안에 원하는 날짜와 이용 시간을 정하고 누리집에서 예약한 뒤 안내 문자를 확인",
    "장비가 필요한 주민은 신청할 때 대여 여부를 선택하고 취소할 때에는 다음 이용자를 위해 사전에 통보",
)
_BODY = (
    "공공시설 이용을 희망하는 주민은 신청 기간에 누리집에서 이용할 날짜와 시간대를 선택할 수 있습니다.",
    "평일 저녁이나 주말에 이용하려는 주민을 위해 운영 일정을 함께 안내합니다. 시설별 휴관일은 신청 전에 확인합니다.",
    "방문하기 전에는 신청 결과와 이용 가능한 장비 목록을 살펴봅니다. 예약한 일정을 바꾸려면 안내 창구에 문의합니다.",
    "희망하는 시간에 신청이 몰리면 다른 시간대를 먼저 안내합니다. 변경이 어려운 경우에는 신청자에게 일정을 다시 알립니다.",
    "시설 점검이 필요한 날에는 예약을 받지 않습니다. 기존 예약에 변동이 생기면 이용자가 다른 날을 선택할 수 있도록 지원합니다.",
    "이용이 끝나면 빌린 장비를 반납하고 정리 상태를 함께 확인합니다. 도움이 필요한 경우 현장 안내 창구를 이용할 수 있습니다.",
    "시범 운영 기간에는 시설별 이용 현황을 살피고 주민 의견을 듣습니다. 이용자가 자주 묻는 사항은 누리집에 올릴 계획입니다.",
    "시범 운영을 마친 뒤에는 이용자의 의견과 운영 결과를 검토해 다음 운영 계획을 마련하고 일정을 다시 안내합니다.",
)
_DATES = (("3월 17일 오전 10시", "3월 18일 조간"), ("2028년 11월 12일 14시", "2028년 11월 13일 조간"),
          ("11월 20일 오후 2시", "11월 21일 조간"))


def _examples(mapping, press, tables=()):
    """Exercise the same parser as an actual answer, including unmapped lead fields."""
    roles = {}
    for position, key in mapping["slots"].items():
        if not mapping.get("properties", {}).get(position, {}).get("tableRows"):
            roles.setdefault(key, []).append(position)
    custom = [k for k in roles if k not in {"제목", "부제", "본문", "전체", "비우기", "온라인시점", "지면시점", "보도시점"}]
    subtitle = press or "부제" in roles
    times = press or any(k in roles for k in ("보도시점", "온라인시점", "지면시점"))
    names = ("짧은 제목 · 부제 없음", "긴 제목 · 여러 부제", "긴 본문") if subtitle else ("짧은 입력", "긴 입력", "긴 본문")
    if tables and not subtitle:
        names = ("짧은 입력", "긴 입력", "여러 행")
    for i, name in enumerate(names):
        title = _LONG if i == 1 else _SHORT
        subtitles = _SUBTITLES[:(0, 2, 1)[i]] if subtitle else ()
        body = _BODY if i == 2 else _BODY[:1]
        lines, probes = [], []

        def probe(role, text, index=0):
            positions = roles.get(role) or roles.get("전체") or roles.get("본문") or roles.get("제목")
            if positions:
                probes.append([positions[min(index, len(positions)-1)], text])

        if times:
            online, printed = _DATES[i]
            lines.extend(["온라인 보도: " + online, "지면 보도: " + printed])
            for j, (key, date) in enumerate((("온라인시점", online), ("지면시점", printed))):
                if press or key in roles or "보도시점" in roles:
                    probe(key if key in roles else "보도시점", date, j)
        # Bound both generated text and lookup work in the renderer. Unexercised
        # fields are explicitly reported via pending, never treated as verified.
        for j, label in enumerate(custom[:80], 1):
            if not re.search(r"[:：|\r\n#]", label):
                value = ("서식 검사용 예시 문구 " if i == 1 else "예시 ") + f"{j:03d}"
                lines.append(label + ": " + value)
                probe(label, value)
        lines.extend(["## " + title, *("- " + text for text in subtitles), "", *body])
        if "제목" in roles or "전체" in roles or press:
            probe("제목", title)
        for j, text in enumerate(subtitles):
            probe("부제", text, j)
        if "본문" in roles or "전체" in roles or press:
            for j, text in enumerate(body):
                probe("본문", text, j)
        # Use only the selected table's header labels locally. All data cells
        # are synthetic and never reuse the original rows as examples.
        for number, (position, columns) in enumerate(tables, 1):
            escaped = [re.sub(r"\s+", " ", label).replace("|", r"\|") for label in columns]
            lines.extend(("", "|" + "|".join(escaped) + "|", "|" + "---|" * len(columns)))
            for row in range(1, (1, 2, 6)[i] + 1):
                cells = [f"예시 {number}-{row}-{col:02d}" for col in range(1, len(columns)+1)]
                if i == 1:
                    cells[-1] += " 이용 일정을 확인하고 변경 사항을 안내합니다."
                lines.append("|" + "|".join(cells) + "|")
                if len(probes) < 200:
                    probes.extend([position, text] for text in cells[:200-len(probes)])
        yield name, "\n".join(lines), probes


def _inputs(root, raw, mapping, press, *, compact_blanks=False, arrange=None):
    from .form_guide import risks
    from .share_form import protect_pictures
    cases = []
    slots = mapping["slots"]
    headers = {}
    review = risks(raw, mapping, table_headers=headers)
    raw, protection = protect_pictures(raw)
    review.update(protection)
    boxes = review["emptyBoxes"]
    for i, (name, answer, probes) in enumerate(_examples(mapping, press, headers.values())):
        issues = []
        body = next((p for p, key in slots.items() if key == "본문"), None)
        case = dict(name=name, probes=probes, issues=issues, images=review["images"], body=body)
        if protection.get("omittedPictures"):
            issues.append(dict(kind="picture", message="잘림 범위나 형식을 확인하지 못한 그림이 빠집니다. 보이는 부분만 PNG로 넣어 다시 등록하세요."))
        if isinstance(boxes, list) and boxes:
            issues.append(dict(kind="review", id=boxes[0], notice=True,
                               message=f"문구를 모두 비운 한 칸 표가 {len(boxes)}곳 있습니다. 빈 상자로 둘지, 부제 등 다른 항목을 연결할지 확인하세요."))
        cases.append(case)
        try:
            rendered, info = template_fill.render(
                raw, answer, form_styles=True, slots=slots, properties=mapping.get("properties"),compact_blanks=compact_blanks, arrange=arrange,
                fit_placement=mapping.get("fitPlacement", False), clear_other=mapping.get("clearOtherText", False))
        except HTTPException as exc:
            if exc.detail == "editor_table_headers":
                issues.append(dict(kind="review", message="반복 표의 머리행을 시험할 수 없습니다. 실제 표를 넣어 확인하세요."))
                continue
            if exc.detail not in {"editor_template_slots", "editor_template_no_match"}:
                raise
            issues.append(dict(kind="review", message="이 시험의 값이 들어갈 위치가 없습니다. 항목 이름과 연결을 확인하세요."))
            continue
        (root / f"{i}.hwpx").write_bytes(rendered)
        pending = set(info["pending"]) - ({"부제"} if not i else set())
        for keys, kind, message in (
            (pending, "review", "예시 값을 채울 수 없는 항목입니다. 실제 원고로 확인하세요."),
            (set(info.get("retained", ())), "retained", "값이 없어 이전 문구를 유지하는 위치가 있습니다."),
            (set(info.get("unplaced", ())), "missing", "부제나 보도시점이 빠집니다. 항목을 연결하거나 본문 앞 표시를 선택하세요."),
        ):
            if keys:
                position = next((p for p, label in slots.items() if label in keys), None)
                position = position or next((p for p, label in slots.items() if label == "본문"), None)
                issues.append(dict(kind=kind, message=message, **({"id": position} if position else {})))
    (root / "cases.json").write_text(json.dumps(cases, ensure_ascii=False), encoding="utf8")
    return review
