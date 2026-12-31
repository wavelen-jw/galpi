"""Galpi-side layout suggestions. Scan samples stay outside model requests."""
from fastapi import HTTPException
from collections import Counter, defaultdict
import re
from galpi.onedit import form_guide as guide, layout_map as layout, template_fill

LABELS = guide._LABELS | set("주관부처/부서 주관부처 주관기관 협조기관 협력기관 추진일정 추진사항 추진배경 성과요약 실적 주요내용 과제명 과제번호 전략분야 정책축 추진계획 소요예산 담당부처 주요성과 성과목표 기대효과 신청자원 사용기간".split())


def annotate(scan):
    cells = defaultdict(list)
    for x in scan["items"]:
        m = guide._CELL.fullmatch(x["location"])
        if m:
            cells[m[1],int(m[2]),int(m[3])].append(x)
    # A column heading labels the cells below it, never the next heading.
    # Use the first grid row even when a merged caption precedes it.
    rows=defaultdict(dict)
    for (table,row,col), items in cells.items():
        rows[table,row][col]=items[0]
    grids={}
    for (table,row), columns in sorted(rows.items()):
        if table in grids or len(columns)<3 or (table,row+1) not in rows:
            continue
        labels=[guide._compact(c["sample"]) for c in columns.values()]
        if len(labels)%2==0 and sum(s in LABELS for s in labels[::2])>=2:
            continue  # Alternating field names and values, not column headings.
        if (all(labels) and max(map(len,labels))<=16 and
                (all(c.get("centered") for c in columns.values()) or
                 sum(bool(re.fullmatch(r"[‘’']?\d{2,4}년?",s)) for s in labels)>=2 or
                 (len(labels)>=3 and all(re.fullmatch(r"[가-힣/]{1,6}",s) for s in labels)
                  and len(rows[table,row+1])==len(labels)))):
            grids[table]=row
    candidates = {}
    for (table,row,col), items in cells.items():
        first = items[0]
        label = guide._compact(first["sample"])
        if label in LABELS or (row == 1 and len(items)==1 and first.get("centered")
                                and re.fullmatch(r"[가-힣/]{2,10}",label)):
            first["fixedLabel"] = True
        if table in grids and row>=grids[table]:
            if row==grids[table]:
                first["columnHeading"]=True
            elif col in rows[table,grids[table]]:
                name=guide._compact(rows[table,grids[table]][col]["sample"])
                if name in LABELS:
                    first["suggestedName"]=name
            continue
        # Ignore an empty separator narrower than two full-width glyphs.
        def spacer(x):
            return not x["length"] and 0<x.get("cellWidth",0)<200*x.get("fontPt",10)
        if spacer(first):
            continue
        left=cells.get((table,row,col-1),[])
        previous=col-2 if len(left)==1 and spacer(left[0]) else col-1
        for key in [(table,row,previous),(table,row-1,col)]:
            neighbor = cells.get(key,[])
            if len(neighbor)!=1:
                continue
            name = guide._compact(neighbor[0]["sample"])
            if not re.fullmatch(r"[가-힣/]{2,18}",name) or name in guide._BANNER:
                continue
            if name not in LABELS and not (neighbor[0].get("centered") or not first["length"]):
                continue
            first["suggestedName"] = name
            if (key[1]==row and name in LABELS-guide._TIMES and label not in LABELS
                    and not (first.get("centered") and len(items)==1 and label and len(label)<7 and row==1 and col>2)):
                candidates[first["id"]] = name
            break
    counts=Counter(candidates.values())
    scan["tableCount"]=len({k[0] for k in cells})
    return {k:v for k,v in candidates.items() if counts[v]==1}


def suggest(raw, key, stamp, args):
    through, flatten = args.get("through"), args.get("flattenField",False)
    data=layout.scoped(raw,through,flatten)
    press=args.get("press") is True
    whole=args.get("whole") is True and not through
    if press and not through and not whole:
        return finish(guide.analyze(raw,key,stamp,True),True)
    try:
        scan=layout.describe(data,key,stamp,through,flatten,cell_geometry=True)
    except HTTPException:
        if through or whole:
            raise
        return finish(guide.analyze(raw,key,stamp,press),press)
    items=scan["items"]
    pairs=annotate(scan)
    labels={guide._compact(x["sample"]) for x in items[:32]}
    if any(template_fill.SLOT.fullmatch(x["sample"].strip()) for x in items):
        return guide._plan(scan,*guide._pick(items,scan["guides"],press))
    large = len(items) >= 200 or scan["tableCount"] >= 30
    bulletin = bool(labels & guide._TIMES and labels & guide._BANNER)
    if key.startswith("local-") and (large or bulletin) and not (press or whole or through):
        # In a long notice, a ledger in an annex can otherwise be the only
        # mapped content. Require an actual prose opening and a bounded draft.
        opening = [x for x in items[:24] if x["length"]][:2]
        if bulletin or (len(opening) == 2 and all(" · 표 " not in x["location"] for x in opening)):
            try:
                draft = guide.analyze(raw, key, stamp, False, full=False)
            except HTTPException as exc:
                if exc.detail != "editor_template_positions":
                    raise
            else:
                if draft["mode"] == "제목과 본문" and draft["scan"].get("through"):
                    draft["review"].append("문서 앞부분의 제목과 본문을 연결했습니다. 뒤쪽 표까지 필요하면 전체 범위를 선택하세요.")
                    return finish(draft, False)
    if not press and not labels.intersection(guide._TIMES) and (len(pairs)>=2 or "제목" in pairs.values() or
            pairs and all(" · 표 " in x["location"] or not x["length"] for x in items)):
        return guide._plan(scan,pairs,"표 항목과 값 · 나머지 원문 유지",False)
    # Skip editorial directions in white papers. Their first outer paragraph
    # may contain the entire table, so cutting there can hide all trial text.
    if not press:
        for i,x in enumerate(items[:24]):
            if not re.match(r"^\s*\[.{1,12}작성\]",x["sample"]):
                continue
            prose=next((p for p in items[i+1:i+10] if " · 표 " not in p["location"] and p["length"]>=45),None)
            heading=next((p for p in items[i+1:i+5] if re.match(r"^제\d+[절장]",p["sample"].strip())),None)
            if heading and prose:
                slots={heading["id"]:"제목",prose["id"]:"본문"}
                return guide._plan(scan,slots,"제목과 본문" if whole else "장·절과 본문 · 나머지 원문 유지",False)
    if whole:
        plan=finish(guide._plan(scan,*guide._pick(items,scan["guides"],press)),press)
        plan["review"].append("붙임과 그림 속 문구, 가려진 연락처 등 원문이 남는지 확인하세요.")
        return plan
    if not press and not through and any(x.get("columnHeading") for x in items):
        # A ledger following a narrative is part of the form. Never cut it
        # off just because its header row was excluded from the guess.
        slots,mode,is_press=guide._pick(items,scan["guides"],False)
        if mode=="제목과 본문":
            return guide._plan(scan,slots,"제목과 본문 · 표 원문 유지",is_press)
    if through or (not press and large):
        slots,mode,is_press=guide._pick(items,scan["guides"],press)
        return finish(guide._plan(scan,slots,"선택 범위 · 나머지 원문 유지",is_press),press)
    return finish(guide.analyze(raw,key,stamp,press),press)


FIXED_HEADINGS = LABELS | {"동정자료", "핵심성과"}


def finish(plan,press):
    annotate(plan["scan"])
    labels={guide._compact(x["sample"]) for x in plan["scan"]["items"][:32]}
    if (press or labels.intersection(guide._TIMES)) and {"제목","본문"}<=set(plan["slots"].values()):
        plan["press"]=True
        table=plan["scan"]["items"]
        for i,x in enumerate(table[:30]):
            if guide._compact(x["sample"]) not in {"보도시점","보도일시","보도일자"}:
                continue
            match=guide._CELL.fullmatch(x["location"])
            if not match:
                continue
            cells=[y for y in table[i+1:i+5] if (a:=guide._CELL.fullmatch(y["location"]))
                   and a[1]==match[1] and int(a[3])>int(match[3]) and int(a[2])<=int(match[2])+1]
            if not cells or not all(plan["slots"].get(y["id"]) in (None,"비우기") for y in cells):
                continue
            if len(cells)>=2 and cells[0]["hint"]=="온라인시점" and cells[1]["hint"]=="지면시점":
                plan["slots"].update({cells[0]["id"]:"온라인시점",cells[1]["id"]:"지면시점"})
            elif len(cells)>=3 and cells[1]["sample"].strip() in ("조간","석간") and re.search(r"\d",cells[2]["sample"]):
                plan["slots"].update({cells[0]["id"]:"지면시점",cells[2]["id"]:"온라인시점"})
            elif len(cells)==1 and cells[0]["hint"] in {"문자","빈칸"}:
                plan["slots"][cells[0]["id"]]="보도시점"
            break
    if not press:
        for x in plan["scan"]["items"]:
            # A centered value can be a previous department or a person's name.
            # Never undo a privacy clear solely on the basis of alignment.
            if (x.get("fixedLabel") and (x.get("columnHeading") or guide._compact(x["sample"]) in FIXED_HEADINGS)
                    and plan["slots"].get(x["id"])=="비우기"):
                del plan["slots"][x["id"]]
    return plan


def private_copy_plan(plan):
    """Offer empty values for previous work without removing the form's grid."""
    scan, slots = plan["scan"], plan["slots"]
    if not slots:
        return plan
    annotate(scan)
    headings = FIXED_HEADINGS
    cleared = 0
    for item in scan["items"]:
        key, sample = item["id"], item["sample"]
        if not item["length"] or key in slots:
            continue
        label = guide._compact(sample)
        cell = guide._CELL.fullmatch(item["location"])
        field = cell and cell[3] == "1" and re.fullmatch(
            r"[가-힣/]{1,10}(?:유형|분류|과제|문구|내용|계획|일정|실적|목표|기준|사유|요약|구분|기관|부서)", label)
        heading = item.get("columnHeading") or label in headings or field
        if heading and not (guide._PHONE.search(sample) or guide.CONTACT.search(sample)):
            continue
        slots[key] = "비우기"
        cleared += 1
    if scan.get("unmappedText", {}).get("clearable"):
        plan["clearOtherText"] = True
    # Recommend the existing reversible cleanup only for cleared body runs.
    run = 0
    for item in scan["items"]:
        if guide._CELL.fullmatch(item["location"]) or slots.get(item["id"]) != "비우기":
            run = 0
            continue
        run += 1
        if run >= 3:
            plan["labTrim"] = True
            break
    if cleared:
        plan["mode"] = plan["mode"].split(" · ")[0] + " · 이전 내용 비우기"
        plan["review"].append(f"이전 내용 {cleared}곳을 비우도록 제안했습니다. 필요한 문구는 위치 목록에서 확인하세요.")
    return plan
