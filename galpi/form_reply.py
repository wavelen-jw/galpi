"""Field discovery for Galpi replies. The editor only receives the resulting document."""
from collections import defaultdict
import re

from fastapi import HTTPException
from galpi.onedit import form_guide as guide, layout_map as layout
from galpi.onedit.policy import check
from . import form_analysis as analysis

# A guessed model-facing field must be a known structural term, never the
# contents of a neighbouring cell (a name, address or old response).
_LABELS = analysis.LABELS | set("""
전략 중과제 주요추진계획 주요추진실적 추진계획 추진일정 추진배경및개요 추진내용및성과 평가및발전방안 그간주요성과 현재정책한계및시사점 추진실적및성과 홍보·소통 운영계획 세부일정 참석 회의내용 시간 일시 장소 향후실행계획 애로사항및부처협력필요사항 추진현황및계획 이후추진계획
연번 사례명 년도 연도 주요추진내용및목표 목표(계획) 목표치(최종) 사업개요(주요추진목표및내용) 주요추진실적및성과 전략분야 해당사업명 직급(호칭) 직급 전화번호 주요내용
제목 부제 본문 전체 온라인시점 지면시점 구분 항목 순번 번호 단계 분류 과제 담당
부서 기관 주관부서 협조부서 주관부처/부서 예산 예산액 소요액 금액 집행액 사업비
품목 수량 단가 단위 인원 인원수 참여인원 실적 목표 달성률 달성도 성과지표 지표명 지표
일정 날짜 시기 방법 결과 추진결과 문제점 사유 기존 현행 현황 변경 변경사항 추진경과
추진내용 개선내용 개선효과 주요실적 업무명 업무내용 주요업무 요청사항 추진과제
세부사업명 세부과제명 신청기관 신청내용 신청사유 교육명 교육내용 사업기간 사업내용
사업예산및기간 사업성과 사업개요 사업목적 과제개요 목적 개요 배경 성과 계획 세부내용 개선방안 향후계획
향후추진계획 주요추진현황및성과 세부추진사항 성과목표및기대효과 추진경과및향후계획
지표개요 추진성과 과제주요내용 추진현황 사업예산 추진실적 개선사항 실적및계획
AS-IS TO-BE 개선전 개선후 참여기관 업무계획 추진목표 신청방법 신청분야 신청인
소재지 대표자 이메일 팩스 담당업무 직책 지원내용 지원대상 작성자 작성일 지원금
신청목적 사용목적 상세내용 진행사항 자료명 업무명 자료제목 행사명 교육과정 주요사항
사업대상 사업규모 지원규모 총예산 예산액 신청금액 총사업비 세부항목 세부사업 세부과제
""".split())
_SAFE = _LABELS - guide._BANNER
_UNIT = re.compile(r"(.+?)(\((?:원|천원|만원|백만원|억원|명|건|회|%|개|일|시간)\))?")
_HEADING = re.compile(r"^(?:[□■○◯▣◇◆▶▷]|[①-⑳]|[0-9]{1,2}[.)]|\([0-9]{1,2}\)|[가나다라마바사아자차카타파하][.]|[\uf080-\uf09f]|[\U000f0000-\U000ffffd])\s*")
_CATEGORY = {"구분", "항목", "순번", "번호", "단계", "분류"}


def _name(text):
    match = _UNIT.fullmatch(guide._compact(text))
    if guide._compact(text) in _SAFE:
        return guide._compact(text)
    if match and match[1] in _SAFE:
        return match[0]
    return ""


def _heading(item):
    text = item["sample"].strip()
    if not _HEADING.match(text) or guide._CELL.fullmatch(item["location"]):
        return ""
    text = re.sub(r"^[’‘']?\d{2,4}년(?:도)?\s*", "", _HEADING.sub("", text))
    # Ignore calendar qualifiers when validating a fixed heading.
    # Retain the dates on the page. Never expose free text in the field name.
    text = re.sub(r"\((?=[^()]*년)[‘’'0-9년월일. ~∼\-\x60하반기상부터이후]+\)", "",text)
    text = re.sub(r"^[‘’'0-9년월일. ~∼\-\x60]+년\s*", "",text)
    text = re.sub(r"\s*\(안\)$","",text)
    period = re.fullmatch(r"(상반기|하반기|[1-4]분기)(.+)",guide._compact(text))
    if period and _name(period[2]):
        return period[1]+" "+_name(period[2])
    name = _name(text)
    if name:
        return name
    pair = re.fullmatch(r"(.+)\(([^()]+)\)", text)
    # Never preserve a free-form parenthetical containing a previous contact
    # alongside an otherwise valid section label.
    return _name(pair[1]) if pair and _name(pair[2]) else ""


def _tables(items, fields, keep):
    tables = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    for item in items:
        cell = guide._CELL.fullmatch(item["location"])
        if cell:
            tables[cell[1]][int(cell[2])][int(cell[3])].append(item)
    for rows in tables.values():
        headers = {}
        ordinal = 0
        group = ""
        annual = {}
        for row, cells in sorted(rows.items()):
            names = {c: _name("".join(x["sample"] for x in runs)) for c, runs in cells.items()}
            # Preserve short structural labels in spacer columns of merged rows.
            for c,name in names.items():
                if name and len(cells[c])==1 and c+1 in cells and not cells[c+1][0]["sample"].strip() and c+2 in cells:
                    keep.add(cells[c][0]["id"])
            # A grouped table can have a merged category above a conventional grid.
            category = re.fullmatch(r"분야(\d{1,2})[.]?([가-힣·‧]{1,14})",guide._compact(next(iter(cells.values()))[0]["sample"]))
            if len(cells)==1 and category and category[2].endswith(("분야","혁신","행정","교육","복지","안전")):
                group = f"분야{category[1]} "
                keep.add(next(iter(cells.values()))[0]["id"])
                continue
            if names.get(1) in {"년도","연도"} and len(names)>=3 and all(names.values()):
                annual=names
                keep.update(x["id"] for cell in cells.values() for x in cell)
                continue
            if annual and cells.keys()==annual.keys():
                year=cells[1][0]["sample"].strip()
                if re.fullmatch(r"(19|20)\d{2}년?",year):
                    keep.add(cells[1][0]["id"])
                    for c in cells:
                        if c!=1:
                            fields[cells[c][0]["id"]]=f"{year[:4]}년 {annual[c]}"
                    continue
            annual={}
            if names.get(1)=="구분" and len(cells)>1 and any(names.values()) and row+1 in rows and any(x.get("merged") for cell in cells.values() for x in cell):
                for c,name in names.items():
                    if name:
                        keep.add(cells[c][0]["id"])
                        if c!=1 and c in rows[row+1]:
                            fields[rows[row+1][c][0]["id"]]=name.split("(")[0]
                continue
            # Alternating label/value pairs do not form a header row. Only
            # populate rectangular grids with a complete, unambiguous header.
            if (not headers and row+1 in rows and len(cells)>=2 and all(names.values())
                    and len(set(names.values())) == len(cells)
                    and cells.keys()==rows[row+1].keys()):
                keep.update(x["id"] for runs in cells.values() for x in runs)
                # An "항목 | 내용" row can also head a vertical form.
                if len(cells)>2 or names.get(1) not in _CATEGORY or not _name(rows[row+1][1][0]["sample"]):
                    headers = names
                continue
            if any(runs[0].get("columnHeading") for runs in cells.values()):
                # Mixed/merged headers require review. They are not writing cells.
                keep.update(x["id"] for column, runs in cells.items() if names[column] for x in runs)
                continue
            if headers:
                if cells.keys()!=headers.keys() or any(x.get("merged") for cell in cells.values() for x in cell):
                    continue
                ordinal += 1
                for column, name in headers.items():
                    if name not in {"순번","번호","연번"}:
                        fields[cells[column][0]["id"]] = f"{group}{name} {ordinal}행"
                continue
            for column, name in names.items():
                if not name or name in guide._TIMES or name in _CATEGORY or column+1 not in cells:
                    continue
                target = cells[column+1][0]
                if cells[column+1][0]["id"] in fields:
                    keep.update(x["id"] for x in cells[column])
                    continue
                if names[column+1] or column % 2 == 0 or (target.get("cellWidth") or 5000)<1800:
                    continue
                keep.update(x["id"] for x in cells[column])
                fields[target["id"]] = name


def _labelled(item):
    # Retain a structural bullet/label only, never an example's name or date.
    if guide._CELL.fullmatch(item["location"]):
        return None
    m = re.match(r"^( *[○◯ㅇ▪•⭘] *\(([^()]{1,20})\) *)(?=\S)",item["sample"])
    if m and len(m[1])<=32 and m[1].isprintable() and _name(m[2]):
        return m[1],_name(m[2])
    return None


def _numbered_title(items):
    """Prefer a task title beside a number and gutter over preceding category bands."""
    if (len(items)>1 and re.match(r"^제\s*\d+\s*[장절]\s",items[0]["sample"].strip())
            and re.match(r"^\d{1,2}[.]\s+\S",items[1]["sample"].strip())
            and not any("cellWidth" in x for x in items[:2])
            and items[1].get("fontPt",0)>=14 and items[1]["length"]<=72
            and not _heading(items[1]) and not guide._metadata(items[1])):
        return items[1]["id"]
    for i,number in enumerate(items[:16]):
        if _heading(number):
            break
        if not re.fullmatch(r"\d{1,2}(?:-\d{1,2})?",number["sample"].strip()):
            continue
        if i+2>=len(items):
            break
        spacer,title=items[i+1:i+3]
        cells=[guide._CELL.fullmatch(x["location"]) for x in (number,spacer,title)]
        if (all(cells) and len({m[1] for m in cells if m})==1
                and [(int(m[2]),int(m[3])) for m in cells if m]==[(1,1),(1,2),(1,3)]
                and not spacer["length"] and 0<spacer.get("cellWidth",0)<1800
                and title.get("cellWidth",0)>=28000 and title.get("fontPt",0)>=14
                and 0<title["length"]<=72 and not guide._metadata(title)):
            return title["id"]


def _after_grid(items, i):
    """An unnumbered section after a table, followed by an empty or prose paragraph."""
    if not 0 < i < len(items)-1:
        return ""
    prev, heading, body = items[i-1:i+2]
    if (not guide._CELL.fullmatch(prev["location"])
            or any(guide._CELL.fullmatch(x["location"]) for x in (heading, body))
            or heading.get("fontPt", 0) < 14 or heading["length"] > 24
            or (body["length"] and (body["length"] < 12 or guide._metadata(body)
                or _name(body["sample"]) or _HEADING.match(body["sample"].strip())))):
        return ""
    # Full match only. A contact, date or other suffix disqualifies the line.
    text = re.sub(r"\s+", "", heading["sample"])
    prefix = re.fullmatch(r"(?:주요|세부)?([가-힣]{2,18})", text)
    if prefix and (_name(text) or _name(prefix[1])) and text.endswith(
            ("내용", "계획", "사항", "현황", "성과", "실적", "목적", "배경", "효과", "방안")):
        return text
    return ""


def _structure(scan):
    analysis.annotate(scan)
    fields, keep = {}, set()
    items = scan["items"]
    _tables(items, fields, keep)
    if any(name.startswith("분야") for name in fields.values()):
        for item in items:
            if re.fullmatch(r"(붙임|별첨|첨부)\d+|[가-힣·‧]{1,20}[*]서식변경금지|[\U000f0000-\U000ffffd①-⑳]?[가-힣·‧]{1,15}분야",guide._compact(item["sample"])):
                keep.add(item["id"])
    year_label=re.compile(r"^<\s*[‘’'\x60]?\s*((?:19|20)?[0-9]{2})년\s*>$")
    parent=""
    for i, item in enumerate(items):
        heading = _heading(item) or (_after_grid(items, i) if fields else "")
        if heading:
            parent=heading
        elif parent and not guide._CELL.fullmatch(item["location"]):
            year=year_label.fullmatch(item["sample"].strip())
            if year:
                heading=f"{year[1]}년 {parent}"
        if not heading:
            continue
        keep.add(item["id"])
        if i+1 < len(items):
            following = items[i+1]
            # Carry a known section heading into a following grid. The
            # source heading stays fixed, and only safe labels enter the prompt.
            j=i+1
            while j<len(items) and j<=i+3 and not items[j]["length"] and "cellWidth" not in items[j]:
                j+=1
            cell=guide._CELL.fullmatch(items[j]["location"]) if j<len(items) else None
            if cell and (heading.endswith(("계획","실적","일정")) or heading=="세부일정"):
                for n in range(j,len(items)):
                    other=guide._CELL.fullmatch(items[n]["location"])
                    if not other or other[1]!=cell[1]:
                        break
                    pos=items[n]["id"]
                    if pos in fields and fields[pos].endswith("행"):
                        fields[pos]=f"{heading} {fields[pos]}"
                continue
            # Avoid taking the style of an empty separator before a bullet.
            if (not following["length"] and i+2<len(items) and
                    not guide._CELL.fullmatch(following["location"]) and
                    re.match(r"^\s*[ㅇ○◯⭘▪•]",items[i+2]["sample"])):
                following=items[i+2]
            if (not guide._CELL.fullmatch(following["location"]) and not _heading(following)
                    and not year_label.fullmatch(following["sample"].strip())
                    and not following["sample"].lstrip().startswith(("※","*","□","■"))):
                fields[following["id"]] = heading
    if len(fields)>=2 and "제목" not in fields.values():
        title_id=_numbered_title(items)
        if title_id and title_id not in fields and title_id not in keep:
            fields[title_id]="제목"
    # Title row with a narrow number/legend column and a wide writing cell.
    if len(fields)>=2 and "제목" not in fields.values():
        for item in items[:6]:
            if item["id"] in keep or item["id"] in fields:
                break
            label = re.sub(r"^[Ⅰ-Ⅻ]+[.]\s*", "",item["sample"])
            if _name(label):
                keep.add(item["id"])
                continue
            wide = item.get("cellWidth",0)>=28000 and item.get("fontPt",0)>=14
            heading = "cellWidth" not in item and item.get("fontPt",0)>=18
            if (wide or heading) and not guide._metadata(item) and 0<item["length"]<=72:
                fields[item["id"]] = "제목"
                break
    # A section may contain multiple inline prompts, each with a different
    # character style. Do not collapse these into a single free-text answer.
    for item in items:
        pair = _labelled(item)
        if pair:
            fields[item["id"]] = pair[1]
    return fields, keep


def _recipient_plan(raw, key, stamp, base, expand):
    if base["press"] or base["mode"].startswith("표시한 항목"):
        return base
    scan = base["scan"]
    if scan.get("through") and expand:
        # A prose suggestion may end before the second heading. Inspect a
        # bounded full form, but never expand into large annexes by default.
        try:
            full = layout.describe(raw,key,stamp,cell_geometry=True)
        except HTTPException:
            pass
        else:
            if len(full["items"])<=160:
                scan = full
    fields, keep = _structure(scan)
    if not fields or (len(fields)<2 and "본문" in base["slots"].values()):
        return base
    # Allocate complete rows across groups before taking the next row.
    limited=len(fields)>32
    if limited and any(x.startswith("분야") for x in fields.values()):
        def priority(pos):
            m = re.search(r" (\d+)행$", fields[pos])
            return int(m[1]) if m else 0
        order=sorted(fields,key=priority)
        fields={k:fields[k] for k in order[:32] if priority(k)<priority(order[32])}
        if not fields:
            fields,keep=_structure(scan)
    counts = defaultdict(int)
    slots, connected = {}, 0
    for item in scan["items"]:
        pos = item["id"]
        if pos in fields:
            name = fields[pos]
            counts[name]+=1
            if counts[name]>1:
                name = f"{name} ({counts[name]})"
            if connected<32:
                connected+=1
                slots[pos] = name
                continue
        if pos not in keep and item["length"]:
            slots[pos] = "비우기"
    plan = guide._plan(scan, slots, "표·항목별 작성",False)
    plan["structured"] = True
    for item in scan["items"]:
        if (item["sample"].strip() in ("○","ㅇ","-","□") and
                slots.get(item["id"]) not in (None,"비우기")):
            plan["properties"][item["id"]]={"prefix":item["sample"].strip()+" ","label":"hide"}
        pair = _labelled(item)
        if pair and slots.get(item["id"]) not in (None,"비우기"):
            plan["properties"][item["id"]] = {"prefix":pair[0],"label":"hide"}
    if any("prefix" in rule for rule in plan["properties"].values()):
        plan["review"].append("글머리표와 항목명을 유지했습니다. 글머리표 뒤 빨간 예시문을 대신하는 값은 검정으로 넣고 줄이 바뀌면 내어쓰기를 적용합니다.")
    if scan.get("unmappedText",{}).get("clearable"):
        plan["clearOtherText"] = True
    if limited:
        plan["review"].append(f"작성 항목이 많아 {connected}개만 연결했습니다. 나머지 행은 위치 수정에서 확인하세요.")
    return plan


def _press_fields(items, slots):
    """Adjacent release and distribution cells often share one header row."""
    timed = set(slots.values()) & {"보도시점","온라인시점","지면시점"}
    for index, item in enumerate(items[:32]):
        label = guide._compact(item["sample"])
        if label not in guide._TIMES or index+1>=len(items):
            continue
        group = guide._CELL.fullmatch(item["location"])
        value = items[index+1]
        other = guide._CELL.fullmatch(value["location"])
        if (not group or not other or group[1]!=other[1] or group[2]!=other[2]
                or int(group[3])+1 != int(other[3]) or guide._compact(value["sample"]) in guide._TIMES
                or slots.get(value["id"]) not in (None,"비우기")):
            continue
        if label.startswith("배포") and "배포일시" not in slots.values():
            slots[value["id"]]="배포일시"
        elif label.startswith("보도") and not timed:
            slots[value["id"]]="보도시점"
            timed.add("보도시점")
    if "부제" not in slots.values():
        title_table = None
        for item in items[:32]:
            cell = guide._CELL.fullmatch(item["location"])
            if cell and slots.get(item["id"])=="제목":
                title_table=cell[1]
            elif (title_table and cell and cell[1]==title_table and item["hint"]=="불릿형"
                    and slots.get(item["id"])=="비우기"):
                slots[item["id"]]="부제"
                break


def recognize(raw, key, stamp, base, *, expand=True):
    plan = _recipient_plan(raw,key,stamp,base,expand)
    scan, slots = plan["scan"], plan["slots"]
    if plan["press"]:
        _press_fields(scan["items"],slots)
    structured = plan.get("structured")
    if not structured:
        hidden = 0
        for position, name in list(slots.items()):
            if name!="비우기" and not _name(name):
                # Unknown explicit labels can contain private text.
                if plan["mode"].startswith("표시한 항목"):
                    hidden += 1
                    slots[position] = f"항목 {hidden}"
                else:
                    slots[position]="비우기"
        if hidden:
            plan["review"].append("확인되지 않은 항목명 대신 번호를 사용했습니다. 위치를 확인하세요.")
    if not any(name!="비우기" for name in slots.values()):
        target=next((x for x in scan["items"] if not x["length"] and not x.get("fixedLabel")
                     and not x.get("columnHeading") and (x.get("cellWidth") or 40000)>=16000),None)
        if not target:
            target=next((x for x in scan["items"] if not guide._CELL.fullmatch(x["location"])
                         and x["length"]>=12 and not guide._metadata(x) and not _heading(x)),None)
        check(target is not None,"editor_template_slots",422)
        slots[target["id"]]="본문"
        plan["review"].append("본문으로 보이는 위치를 하나 연결했습니다. 입력 위치를 확인하세요.")
    for x in scan["items"]:
        if guide._compact(x["sample"]) in guide._BANNER | guide._TIMES:
            if slots.get(x["id"]) == "비우기":
                del slots[x["id"]]
            continue
        if x["length"] and x["id"] not in slots and not structured and not _name(x["sample"]):
            slots[x["id"]]="비우기"
    # A suggestion must not silently replace the original size/face because
    # the slot is small. Explicit choices on saved layouts still take priority.
    props = {k:{n:val for n,val in v.items() if n!="textStyle"} for k,v in plan["properties"].items()
             if slots.get(k) not in (None,"비우기") and v.keys()-{"textStyle"}}
    mapping = dict(handle=key,sha256=stamp,slots=slots,properties=props,fitPlacement=True)
    for name in ("through","flattenField"):
        if scan.get(name):
            mapping[name]=scan[name]
    if plan.get("clearOtherText") or scan.get("unmappedText",{}).get("clearable"):
        mapping["clearOtherText"]=True
    if scan.get("vectors"):
        mapping["blankVectors"]=True
    layout.validate_source(mapping, lambda *_:(raw,stamp))
    if plan.get("labTrim"):
        mapping["labTrim"]=True
    return dict(plan, mapping=mapping, slots=slots, properties=props,
                clearOtherText=mapping.get("clearOtherText",False))
