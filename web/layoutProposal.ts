export type Position={columnHeading?:boolean;fixedLabel?:boolean;suggestedName?:string;id:string;location:string;sample:string;length:number;hint:string;style:string;canFlow?:boolean;fontPt?:number;shape?:string;dashBullet?:boolean;centered?:boolean;
  repeatTable?:{headers:string[];rows:number;members:string[]}};
type GuideKey="title"|"body";
export type GuideSelection=Partial<Record<GuideKey,string>>;
export type TextStyle={id:string;pt:number};
export type Scan={hasPictures?:boolean;tableCount?:number;large?:boolean;handle:string;sha256:string;through?:number;flattenField?:boolean;textStyles?:TextStyle[];unmappedText?:{clearable:number;protected:number};vectors?:boolean;items:Position[];guides?:Record<GuideKey,string[]>};
export const options={
  label:{auto:"원고대로",hide:"생략",show:"표시"},
  duplicate:{exclude:"별도 배치 시 제외",keep:"본문에도 유지"},
  missing:{blank:"비우기",remove:"문단 삭제",original:"원문 유지"},
  size:{auto:"자동 조정",fixed:"문단 수 고정"},
  repeated:{original:"원본 처리",join:"쉼표로 연결"},
  indent:{original:"원본 문단 유지",outline:"항목별 내어쓰기"},
  next:{auto:"자동",link:"함께 배치",split:"연결 해제"}
};
// Only authors can opt into row replacement and press-specific layout rules.
export type Rule={[K in Exclude<keyof typeof options,"indent">]?:keyof typeof options[K]} & {
  prefix?:string;suffix?:string;headings?:string;textStyle?:string;overflow?:"afterTable";
  lead?:"unmapped"|"marked"|"hanging";indent?:keyof typeof options.indent|"none"|"hanging";
  tableRows?:"repeat";rowNumber?:"circled";listLabel?:string;endMark?:string;pressFit?:"title"|"release"|"inline";
};
export type Rules=Record<string,Rule>;
export type LayoutMap=Omit<Scan,"unmappedText"|"items"|"vectors"|"guides"|"textStyles">&{labTrim?:boolean;labArt?:boolean;labFlow?:boolean;labAppendPage?:boolean;fitPlacement?:boolean;slots:Record<string,string>;properties?:Rules;clearOtherText?:boolean;blankVectors?:boolean};
export function previewPositions(items:Position[],ids:Set<string>){
  // A blank anchor may have no text rectangle. Let a visible member lead to it.
  return items.filter(x=>ids.has(x.id)||x.repeatTable?.members.some(id=>ids.has(id)));
}
export function repeatCoverage(items:Position[],rules:Rules){
  const members=new Set(items.flatMap(x=>rules[x.id]?.tableRows==="repeat"?x.repeatTable?.members??[]:[]));
  const labels=new Map<string,string>();
  for(const x of items)if(members.has(x.id))labels.set(x.id,x.location.includes(" · 1행 ")?"머리글 유지":"행 반복");
  return labels;
}
export function positionSummary(slots:LayoutMap["slots"],rules:Rules={}){
  const ids=Object.keys(slots).filter(id=>slots[id].trim());
  const tables=ids.filter(id=>rules[id]?.tableRows==="repeat").length;
  const direct=ids.length-tables;
  return [direct||!tables?"연결·비우기 "+direct+"곳":"",tables?"행 반복 표 "+tables+"개":""].filter(Boolean).join(" · ");
}
export function repeatRule(numbered=false):Rule{
  return numbered?{tableRows:"repeat",rowNumber:"circled"}:{tableRows:"repeat"};
}
export function toggleRepeat(anchor:Position,slots:LayoutMap["slots"],rules:Rules){
  if(!anchor.repeatTable)throw Error("editor_table_rows");
  const next={...slots},properties={...rules};
  const enable=rules[anchor.id]?.tableRows!=="repeat";
  let removed=0;
  for(const id of anchor.repeatTable.members){
    if(next[id]?.trim())removed++;
    delete next[id];
    delete properties[id];
  }
  if(enable){
    next[anchor.id]="전체";
    properties[anchor.id]=repeatRule();
  }
  return {slots:next,properties,removed:enable?removed:0};
}
export const keys=["제목","부제","본문","전체","발표 기관","보도시점","온라인시점","지면시점","배포일","담당부서","담당자","연락처","실국","책임자","책임자 직위","책임자 연락처","담당자 직위","일시","장소","사업명","기간","대상","주소","신청기간","비우기"];
export function proposalRequest(items:Position[],slots:Record<string,string>={}){
  // Free-form field names, preview text and filenames stay local.
  const tables=new Map<string,string[]>();
  for(const x of items){
    const table=x.location.match(/^구역 \d+ · 표 \d+/)?.[0];
    if(!table)continue;
    const ids=tables.get(table)??[];
    ids.push(x.id);
    tables.set(table,ids);
  }
  return "이 문서의 입력 위치와 속성을 제안해 줘. 각 행은 위치ID, 위치, 유형, 글자수, 글자모양 번호, 모양 단서, 기존 연결이다. 기존 연결이 있으면 해당 위치의 속성만 제안한다.\n"+
    JSON.stringify(items.map(x=>[x.id,x.location,x.hint,x.length,/^\d+$/.test(x.style)?x.style:"",x.shape||"",slots[x.id]?(keys.includes(slots[x.id])?slots[x.id]:"사용자항목"):""]))+"\n표별 위치 묶음 "+JSON.stringify([...tables.values()].filter(ids=>ids.length>1));
}
// Additional hints are opt-in after a local draft. Never transmit source
// text, arbitrary user field names, font names, measurement values or styles.
export function structureHints(items:Position[],local:LayoutMap["slots"]){
  const hints=items.flatMap(p=>{
    const key=local[p.id];
    const tags=[keys.includes(key)?key:"",p.centered?"가운데":"",p.dashBullet?"글머리":"",
      p.canFlow?"표 뒤로 연결 가능":"",(p.fontPt??0)>=18?"큰 글자":""].filter(Boolean);
    return tags.length?[[p.id,...tags]]:[];
  });
  return "\n작성자가 검토 중인 연결과 상대 배치 단서 "+JSON.stringify(hints);
}

export function preserveCleared(items:Position[],local:LayoutMap["slots"],proposal:LayoutMap["slots"]){
  // A second opinion may suggest new roles. Silence never reintroduces a
  // name or a date that the author already decided to remove.
  const next={...proposal};
  for(const {id} of items)if(local[id]&&!next[id])next[id]="비우기";
  return next;
}

export const proposalGuide=`문서 구조에 따라 입력 위치와 속성을 제안한다. JSON 객체 하나만 출력한다. 먼저 "groups" 키에 표별 묶음 제목을 판단해 {"대표 입력 위치ID":"공통 주제어"} 형태로 출력하고 이어서 위치별 속성을 출력한다.
여러 값을 따로 배치하는 표는 고정 라벨과 연결 항목을 함께 보고 원고 끝에 이들을 아우르는 짧은 제목이 붙을 수 있는지 판단한다. 같은 어근이 반복되면 개별 항목의 뒷말을 덜어 낸 공통 어근을 우선한다. 예를 들어 신청기간·신청방법·신청장소는 "신청". 대표 위치는 그 표의 첫 연결 값 칸이다. 단순 장식·제목·본문 표나 근거가 불충분한 표는 제외한다. 해당 표가 없으면 groups는 {}다.
나머지 키는 제공된 위치ID, 값은 {"key":"항목명","label":"hide","duplicate":"exclude","missing":"blank","size":"auto","next":"auto","wrap":"original"} 형식이다.
항목명은 ${keys.join(", ")} 또는 기존 사용자항목. 고정 라벨과 장식은 생략한다. 여러 문단에 걸친 제목과 본문은 중간 소제목까지 같은 항목으로 연결한다. 별도 온라인·지면 시점과 표의 직위·성명·연락처는 구분한다.
label은 값만 넣으면 hide, 항목명이 필요하면 show, 본문처럼 원고 그대로면 auto. 별도 표의 항목은 duplicate exclude, 본문에도 필요하면 keep. 값이 없으면 missing blank, 불필요한 선택 문단은 remove. 분량이 가변이면 size auto, 고정 칸은 fixed. 다음 문단과 함께 배치할 제목이나 바로 뒤 그림과 붙일 표는 next link, 나머지 auto. 표 전체에 같은 next 사용. wrap은 원래 기호를 유지하면 original, 제거하면 none.`;
export function suggestions(text:string,scan:Scan,existing:Record<string,string>={}):LayoutMap{
  const raw=JSON.parse(text.trim().replace(/^```(?:json)?\s*/i,"").replace(/\s*```$/,""));
  const slots:Record<string,string>={},properties:Rules={};
  for(const x of scan.items){
    if(Object.keys(existing).length&&!existing[x.id])continue;
    const v=raw?.[x.id], key=existing[x.id]||v?.key||v;
    if(!existing[x.id]&&!keys.includes(key))continue;
    slots[x.id]=key;
    if(!v||typeof v!=="object")continue;
    const r:Rule={};
    for(const k of Object.keys(options) as (keyof typeof options)[]){
      if(typeof v[k]==="string"&&Object.prototype.hasOwnProperty.call(options[k],v[k])&&v[k]!=="original")Object.assign(r,{[k]:v[k]});
    }
    if(v.wrap==="none"){r.prefix="";r.suffix="";}
    if(typeof v.headings==="string"&&/^[가-힣A-Za-z0-9 ,·]{1,80}$/.test(v.headings))r.headings=v.headings;
    if(Object.keys(r).length)properties[x.id]=r;
  }
  if(!Object.keys(slots).length || (Object.keys(existing).length&&!Object.keys(properties).length))throw Error("제안을 받지 못했습니다. 직접 지정할 수 있습니다.");
  // Only a mapped value in a multi-field table may own a group heading.
  for(const [id,topic] of Object.entries(raw?.groups??{})){
    if(typeof topic!=="string"||!/^[가-힣A-Za-z0-9· ]{2,24}$/.test(topic))continue;
    const table=scan.items.find(x=>x.id===id)?.location.match(/^구역 \d+ · 표 \d+ · /)?.[0];
    if(!table||!slots[id]||slots[id]==="비우기"||properties[id]?.duplicate==="keep")continue;
    const fields=new Set(scan.items.filter(x=>x.location.startsWith(table)).map(x=>slots[x.id]).filter(k=>k&&k!=="비우기"));
    if(fields.size<2)continue;
    const root=topic.trim().replace(/\s+정보$/,"");
    if(root.length>=2)properties[id]={...properties[id],headings:root+", "+root+" 정보"};
  }
  return {handle:scan.handle,sha256:scan.sha256,slots,properties};
}

// Keep a single model request bounded. A long local form can still be
// reviewed completely, including cells beyond the first group.
export function positionGroups(items:Position[], limit=256){
  const groups:Position[][]=[];
  let current:Position[]=[];
  for(let i=0;i<items.length;){
    const table=items[i].location.match(/^구역 \d+ · 표 \d+ · /)?.[0];
    let end=i+1;
    if(table)while(end<items.length && items[end].location.startsWith(table))end++;
    if(current.length && current.length+end-i>limit){groups.push(current);current=[];}
    while(i<end){
      if(current.length===limit){groups.push(current);current=[];}
      current.push(items[i++]);
    }
  }
  if(current.length)groups.push(current);
  return groups;
}

export function replacePositions<T>(before:Record<string,T>, items:Position[], next:Record<string,T>){
  const result={...before};
  for(const {id} of items){
    if(next[id]===undefined)delete result[id];
    else result[id]=next[id];
  }
  return result;
}

export function blankUnassigned(items:Position[],slots:Record<string,string>,rules:Rules={}){
  const next={...slots};
  const covered=repeatCoverage(items,rules);
  for(const x of items)if(x.length && !covered.has(x.id) && !slots[x.id]?.trim())next[x.id]="비우기";
  return next;
}

export type FrontChoice={through:number;lastIndex:number;sample:string;flattenField?:boolean;fieldEnd?:number};
type Source=Pick<Scan,"handle"|"sha256">;

export function checkSource(handle:string,source:Source,previous?:Source){
  if(!source.sha256||source.handle!==handle||previous&&(previous.handle!==handle||previous.sha256!==source.sha256))
    throw Error("서식 원본이 변경되었습니다. 위치 설정을 다시 열어 주세요.");
}

// Prefixes keep the source's paragraph IDs. Never treat a table cell index
// as a top-level cutoff, or infer a cutoff from a truncated list of choices.
export function lastLinked(choices:FrontChoice[],slots:LayoutMap["slots"],allowFieldCut=false){
  let last=-1;
  for(const [id,key] of Object.entries(slots)){
    if(!key.trim()||key.trim()==="비우기")continue;
    if(!/^P0_\d+$/.test(id))return;
    last=Math.max(last,Number(id.slice(3)));
  }
  return last<0?undefined:choices.find(row=>row.lastIndex>=last&&(allowFieldCut||!row.flattenField));
}

export function singleBodyId(slots:LayoutMap["slots"]){
  const bodies=Object.keys(slots).filter(id=>slots[id]==="본문");
  return bodies.length===1?bodies[0]:undefined;
}

export function canHangSubtitle(rule:Rule={}){
  return rule.size!=="fixed" && rule.prefix===undefined && rule.suffix===undefined && (!rule.label||rule.label==="auto");
}

// These are local, author-reviewed controls. A multi-paragraph cell has
// one owner in scan order. The server checks the actual table before filling.
export function pressFitOptions(items:Position[],slots:LayoutMap["slots"],rules:Rules){
  const result:{id:string;fit:NonNullable<Rule["pressFit"]>;label:string}[]=[];
  const group=(field:string)=>items.filter(p=>slots[p.id]?.trim()===field);
  const sameCell=(rows:Position[])=>rows.length>0 && rows.every(p=>
    p.location===rows[0].location && rules[p.id]?.size!=="fixed");
  const title=group("제목"),subtitle=group("부제");
  const table=title[0]?.location.match(/^(구역 \d+ · 표 \d+ · )1행 1열$/)?.[1];
  const titleRow=title[0]?.location.match(/^(구역 \d+ · 표 \d+ · \d+행 )1열$/)?.[1];
  // A separate row can span all columns below a grid. This is only a
  // candidate. The server also checks spans, locked cells and exact widths.
  const standalone=titleRow&&!subtitle.length&&items.every(p=>
    !p.location.startsWith(titleRow)||p.location===title[0].location);
  const box=table&&items.every(p=>!p.location.startsWith(table)||p.location===table+"1행 1열"||p.location===table+"2행 1열"||
      (p.location===table+"3행 1열"&&slots[p.id]==="비우기"&&!rules[p.id]));
  if((standalone||box) && sameCell(title) && (!subtitle.length || sameCell(subtitle))){
    result.push({id:title[0].id,fit:"title",label:"제목·부제 상자 높이를 원고에 맞추기"});
  }
  const times=group("보도시점");
  if(times.length===1 && inlineTime(times[0])){
    const r=rules[times[0].id];
    if(!r || (!r.size && !r.label && r.suffix===undefined && r.prefix===undefined)){
      result.push({id:times[0].id,fit:"inline",label:"한 문단에 온라인·지면 보도시점을 나란히 표시"});
    }
  }else if(sameCell(times) && /^구역 \d+ · 표 \d+ · \d+행 \d+열$/.test(times[0].location) &&
    times.every(p=>{
      const r=rules[p.id];
      return !r || (r.prefix===undefined&&r.suffix===undefined&&(!r.label||r.label==="auto"));
    })){
    result.push({id:times[0].id,fit:"release",label:"온라인·지면 보도시점을 원본 정렬로 두 줄 배치"});
  }
  return result;
}

// Keep out-of-scope edits in the open dialog only. A confirmed map and
// every model proposal use just the positions in the current scan.
export function activePositions(items:Position[],edits:LayoutMap["slots"],rules:Rules){
  const slots:LayoutMap["slots"]={},properties:Rules={};
  for(const {id} of items){
    const field=edits[id]?.trim();
    if(field)slots[id]=field;
  }
  const body=singleBodyId(slots);
  const fits=pressFitOptions(items,slots,rules);
  for(const [id,field] of Object.entries(slots)){
    if(rules[id]){
      const rule={...rules[id]};
      if(field!=="본문")delete rule.overflow;
      if((rule.indent==="none" && !["제목","부제","본문"].includes(field)) ||
        (rule.indent==="hanging" && (field!=="부제"||!canHangSubtitle(rule))))delete rule.indent;
      if(id!==body)delete rule.lead;
      else if(rule.lead==="hanging"&&(!canHangSubtitle(rule)||Object.values(slots).includes("부제")))rule.lead="marked";
      if(rule.pressFit&&!fits.some(f=>f.id===id&&f.fit===rule.pressFit))delete rule.pressFit;
      if(field==="비우기")delete rule.textStyle;
      if(Object.keys(rule).length)properties[id]=rule;
    }
  }
  return {slots,properties};
}

// The server supplies IDs only. Resolve them against the active, editable
// positions so a hint outside this scan cannot become an assignment.
export function guideRows(scan:Scan,slots:LayoutMap["slots"],rules:Rules={}){
  const covered=repeatCoverage(scan.items,rules);
  const positions=new Map(scan.items.map(p=>[p.id,p]));
  const assigned=Object.entries(slots).filter(([,value])=>value.trim()&&value.trim()!=="비우기");
  return (["title","body"] as const).map(key=>{
    const label=key==="title"?"제목":"본문";
    const matches=assigned.filter(([,value])=>value.replace(/\s/g,"")===label);
    const current=matches[0]?.[0];
    const reason=matches.length>1?"여러 곳에 연결돼 있습니다. 위치 목록에서 직접 조정하세요.":
      current&&!positions.has(current)?"기존 연결이 선택 범위 밖에 있습니다. 범위를 넓혀 검토하세요.":"";
    const candidates=(scan.guides?.[key]??[]).flatMap(id=>{
      const item=positions.get(id);
      if(!item||covered.has(id)||!(key==="title"?/^P0_\d+$/:/^P\d+_\d+$/).test(id))return [];
      const value=slots[id]?.trim();
      return [{item,taken:value&&value!=="비우기"?value:""}];
    });
    return {key,label,current,reason,candidates};
  });
}

export function connectGuides(scan:Scan,slots:LayoutMap["slots"],rules:Rules,picks:GuideSelection){
  const next={...slots},properties={...rules};
  const moved:string[]=[];
  const selected=Object.values(picks).filter(Boolean);
  if(!selected.length||new Set(selected).size!==selected.length)return;
  for(const {key,label,current,reason,candidates} of guideRows(scan,slots,rules)){
    const to=picks[key];
    if(!to)continue;
    if(reason||!candidates.some(({item,taken})=>item.id===to&&!taken))return;
    if(current){
      next[current]="비우기";
      delete properties[current];
      moved.push(label+" "+current+" → "+to);
    }
    next[to]=label;
    delete properties[to];
  }
  return {slots:next,properties,moved};
}

// Only the known label is copied. Do not carry over the sample date,
// distribution instructions or any other original free text.
function inlineTime(p:Position){
  return /^\s*보도\s*(시점|일시)\s*[:：]\s*\d/.test(p.sample) && / · 표 \d+ · /.test(p.location);
}

// Only propose connections within the reviewed range. A title's continuation
// and subtitle often occupy several paragraphs in the same table cell.
export function pressPlacement(items:Position[],slots:LayoutMap["slots"],rules:Rules){
  const fields=items.map(p=>slots[p.id]?.replace(/\s/g,"")??"");
  if(!fields.includes("제목")||!fields.includes("본문"))return;
  const changes:LayoutMap["slots"]={};
  const properties={...rules};
  const covered=repeatCoverage(items,rules);
  const free=(p:Position)=>!covered.has(p.id) && !Object.keys(rules[p.id]??{}).length && (!slots[p.id]?.trim()||slots[p.id].trim()==="비우기");
  const cell=(location:string)=>items.filter(p=>p.location===location);
  const title=items.filter(p=>slots[p.id]?.trim()==="제목");
  const match=title[0]?.location.match(/^(구역 \d+ · 표 \d+ · )(\d+)행 (\d+열)$/);
  if(match && title.every(p=>p.location===title[0].location)){
    const next=cell(match[1]+(Number(match[2])+1)+"행 "+match[3]);
    const lines=next.filter(p=>p.length);
    const row=cell(title[0].location);
    const candidate=(p:Position)=>p.hint==="불릿형"||p.dashBullet;
    const smaller=(p:Position)=>!!p.fontPt && !!title[0].fontPt && p.fontPt<title[0].fontPt;
    if(!fields.includes("부제")){
      // A dash can be a native list marker. For unmarked text require a
      // dedicated, already cleared, smaller centered row in a two-row box.
      const caption=lines.length>0 && title[0].centered && match[2]==="1" && match[3]==="1열" &&
        lines.every(p=>slots[p.id]==="비우기" && p.centered && smaller(p) && p.hint==="문자") &&
        items.every(p=>!p.location.startsWith(match[1]) || row.includes(p) || next.includes(p));
      if(lines.length && (candidate(lines[0])||caption) && next.every(free)){
        for(const p of lines)changes[p.id]="부제";
      }else if(!next.length){
        // Some templates place a smaller marked line above or below the title.
        const marked=row.filter(p=>free(p)&&slots[p.id]==="비우기"&&smaller(p)&&candidate(p));
        if(marked.length===1)changes[marked[0].id]="부제";
      }
    }
    if(row[0]===title[0] && (fields.includes("부제")||Object.values(changes).includes("부제"))){
      for(const p of row.slice(1)){
        if(changes[p.id]||slots[p.id]!=="비우기"||!free(p)||p.style!==row[0].style||
          p.hint!=="문자"||p.dashBullet)break;
        changes[p.id]="제목";
      }
    }
  }
  if(!fields.some(x=>/^(보도시점|보도일시|온라인|지면|인터넷)/.test(x))){
    const labels=items.filter(p=>p.hint==="보도시점"||/^보도\s*일시$/.test(p.sample?.trim()));
    const inline=items.filter(inlineTime);
    if(!labels.length && inline.length===1 && free(inline[0]) && cell(inline[0].location).length===1){
      changes[inline[0].id]="보도시점";
    }
    const label=labels.length===1 && labels[0].location.match(/^(구역 \d+ · 표 \d+ · )(\d+)행 (\d+)열$/);
    if(label){
      const row=Number(label[2]),col=Number(label[3])+1;
      const at=(r:number,c:number)=>cell(label[1]+r+"행 "+c+"열");
      const group=at(row,col),filled=group.filter(p=>p.length);
      const values=filled.length?filled:group,below=at(row+1,col),beside=at(row,col+1);
      // Respect separate online and print cells. Never borrow a distribution
      // field or overwrite a position with an existing choice.
      const online=values.length===1 && (values[0].hint==="온라인시점" || /^\(인터넷\)/.test(values[0].sample));
      const printedBelow=online && below.length===1 && below[0].hint==="지면시점";
      const printedBeside=values.length===1 && beside.length===1 &&
        /^\s*\d.*\d[:시]\d*/.test(values[0].sample) &&
        /^\(?\s*\d[^()\n]*(?:\([월화수목금토일]\))?\s*(?:조간|석간)\s*\)$/.test(beside[0].sample);
      const separate=printedBelow?below[0]:printedBeside?beside[0]:undefined;
      if(separate){
        if(group.every(free)&&free(separate)){
          changes[values[0].id]="온라인시점";
          changes[separate.id]="지면시점";
          if(printedBelow && values[0].hint!=="온라인시점")properties[values[0].id]={prefix:"(인터넷) "};
        }
      }else if(values.length && values.length<=2 && group.every(free) && values.every(p=>["문자","빈칸","온라인시점","지면시점"].includes(p.hint))){
        for(const p of values)changes[p.id]="보도시점";
      }
    }
  }
  const next={...slots,...changes};
  const flush=items.filter(p=>["제목","본문"].includes(next[p.id]) && rules[p.id]?.indent!=="none");
  for(const p of flush)properties[p.id]={...properties[p.id],indent:"none"};
  // A dash on the first line identifies the cell. A continuation may be
  // reused for a separate item even when the sample had no second dash.
  const subtitles=items.filter(p=>next[p.id]==="부제");
  const dashed=new Map<string,boolean>();
  let hanging=false;
  for(const p of subtitles){
    if(!dashed.has(p.location)&&p.length){
      dashed.set(p.location,p.hint==="불릿형"||/^\s*-\s/.test(p.sample));
    }
  }
  for(const p of subtitles){
    if(!p.centered&&!p.dashBullet&&dashed.get(p.location)&&canHangSubtitle(rules[p.id])&&rules[p.id]?.indent!=="hanging"){
      properties[p.id]={...properties[p.id],indent:"hanging"};
      hanging=true;
    }
  }
  const body=singleBodyId(next);
  const lead=subtitles.length?"marked":"hanging";
  const fallback=body && (lead==="hanging"
    ? canHangSubtitle(rules[body])&&rules[body]?.lead!==lead
    : !Object.values(next).some(v=>["보도시점","온라인시점","지면시점"].includes(v)) && !rules[body]?.lead);
  if(body && fallback)properties[body]={...properties[body],lead};
  const review=Object.entries(changes).map(([id,field])=>field+" "+id);
  for(const {id,fit,label} of pressFitOptions(items,next,properties)){
    if(properties[id]?.pressFit===fit)continue;
    properties[id]={...properties[id],pressFit:fit};
    review.push(label);
  }
  if(flush.length)review.push("제목·본문 들여쓰기와 내어쓰기 해제");
  if(hanging||(fallback&&lead==="hanging"))review.push("부제 내어쓰기 · 항목마다 - 뒤 첫 글자에 맞춤");
  if(fallback)review.push("미연결 부제와 보도시점은 본문 앞에 표시");
  if(review.length)return {slots:next,properties,review};
}

// Offer one reversible choice from the source only after an observed title overflow.
export function titleAlternative(scan:Scan,slots:LayoutMap["slots"],rules:Rules,
    warnings:{kind:string;id?:string}[]){
  const titles=scan.items.filter(p=>slots[p.id]==="제목");
  if(titles.length!==1)return;
  const {id,location,fontPt}=titles[0];
  if(!fontPt||!location.includes(" · 표 ")||rules[id]?.textStyle||rules[id]?.size==="fixed"||
      !warnings.some(w=>w.kind==="overflow"&&w.id===id))return;
  const style=scan.textStyles?.filter(s=>s.pt>=16&&s.pt<fontPt).sort((a,b)=>b.pt-a.pt)[0];
  if(!style)return;
  return {id,style:style.id,review:`표 안의 제목에 원본의 다른 글자 모양 사용 (${fontPt}pt → ${style.pt}pt). 글꼴과 굵기도 달라질 수 있습니다.`};
}

// Offer a reversible move only when a measured conflict involves the
// subtitle. A table body, fixed area or independent section is not a safe
// destination for the lead. Custom wrappers need the owner's own decision.
export function subtitleAlternative(items:Position[],slots:LayoutMap["slots"],rules:Rules,
    warnings:{kind:string;id?:string}[]){
  const dest=singleBodyId(slots);
  if(!dest||!canHangSubtitle(rules[dest])||slots[dest]!=="본문"||rules[dest]?.overflow)return;
  const body=items.find(x=>x.id===dest);
  if(!body||body.location.includes(" · 표 "))return;
  const from=items.filter(x=>slots[x.id]==="부제");
  if(!from.length||!warnings.some(w=>["overflow","overlap","missing"].includes(w.kind)&&from.some(x=>x.id===w.id)))return;
  if(from.some(x=>!x.location.includes(" · 표 ")||!canHangSubtitle(rules[x.id])||
      x.id.split("_")[0]!==dest.split("_")[0]||rules[x.id]?.missing==="original"))return;
  const fields={...slots},props={...rules,[dest]:{...rules[dest],lead:"hanging" as const}};
  for(const {id} of from){fields[id]="비우기";delete props[id];}
  return {slots:fields,properties:props,review:["부제 "+from.length+"곳을 비우고 본문 앞에 내어쓰기로 옮기기"]};
}

// Position IDs are local to a source. Match only unambiguous, complete
// samples or unchanged typed locations, never the old paragraph ID alone.
export function transferPositions(previous:LayoutMap,before:Scan,after:Scan){
  checkSource(previous.handle,before,previous);
  const slots:LayoutMap["slots"]={},properties:Rules={},unmatched:string[]=[];
  const signature=(x:Position)=>JSON.stringify([x.hint,x.sample,x.length,x.repeatTable?.headers]);
  const positions=new Map(before.items.map(x=>[x.id,x]));
  const candidates=new Map<string,Position[]>(), counts=new Map<string,number>();
  for(const x of before.items)counts.set(signature(x),(counts.get(signature(x))??0)+1);
  for(const x of after.items){
    const key=signature(x),values=candidates.get(key)??[];
    values.push(x);candidates.set(key,values);
  }
  for(const [id,label] of Object.entries(previous.slots)){
    const old=positions.get(id);
    const matches=old?candidates.get(signature(old)):undefined;
    const target=matches?.length===1?matches[0]:undefined;
    if(!old||!target||counts.get(signature(old))!==1||(!old.sample.trim()&&old.location!==target.location)
        ||(old.location!==target.location&&old.length>old.sample.length)){
      unmatched.push(label);continue;
    }
    slots[target.id]=label;
    const rule={...previous.properties?.[id]};
    // Style identifiers, old values and free text belong to the old file.
    for(const k of ["textStyle","prefix","suffix","headings","listLabel","endMark"] as const)delete rule[k];
    if(rule.missing==="original")rule.missing="blank";
    if(!target.canFlow)delete rule.overflow;
    properties[target.id]=rule;
  }
  return {...activePositions(after.items,slots,properties),unmatched};
}

// Compare only geometry, including the containing cell or page. Equal sizes
// do not prove pixel equality, and a source image may only be matched once.
export function samePictureBounds(warnings:number[][],original:number[][]){
  const remaining=original.slice();
  return warnings.length>0&&warnings.every(box=>{
    const i=remaining.findIndex(src=>src.length===8&&box.length===8&&
      src.every((v,j)=>Number.isFinite(v)&&Number.isFinite(box[j])&&Math.abs(v-box[j])<0.01));
    if(i<0)return false;
    remaining.splice(i,1);
    return true;
  });
}
