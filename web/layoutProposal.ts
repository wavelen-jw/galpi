export type Position={id:string;location:string;sample:string;length:number;hint:string;style:string;shape?:string};
export type Scan={handle:string;sha256:string;items:Position[]};
export const options={
  label:{auto:"원고대로",hide:"생략",show:"표시"},
  duplicate:{exclude:"별도 배치 시 제외",keep:"본문에도 유지"},
  missing:{blank:"비우기",remove:"문단 삭제",original:"원문 유지"},
  size:{auto:"자동 조정",fixed:"문단 수 고정"},
  next:{auto:"자동",link:"함께 배치",split:"연결 해제"}
};
export type Rule={[K in keyof typeof options]?:keyof typeof options[K]} & {prefix?:string;suffix?:string;headings?:string};
export type Rules=Record<string,Rule>;
export type LayoutMap=Omit<Scan,"items">&{slots:Record<string,string>;properties?:Rules};
export const keys=["제목","부제","본문","전체","발표 기관","보도시점","온라인시점","지면시점","배포일","담당부서","담당자","연락처","실국","책임자","책임자 직위","책임자 연락처","담당자 직위","일시","장소","사업명","기간","대상","주소","신청기간","비우기"];
export function proposalRequest(items:Position[],slots:Record<string,string>={}){
  // Free-form field names, preview text and filenames stay local.
  return "이 문서의 입력 위치와 속성을 제안해 줘. 각 행은 위치ID, 위치, 유형, 글자수, 글자모양 번호, 모양 단서, 기존 연결이다. 기존 연결이 있으면 해당 위치의 속성만 제안한다.\n"+
    JSON.stringify(items.map(x=>[x.id,x.location,x.hint,x.length,/^\d+$/.test(x.style)?x.style:"",x.shape||"",slots[x.id]?(keys.includes(slots[x.id])?slots[x.id]:"사용자항목"):""]));
}
export const proposalGuide=`문서 구조에 따라 입력 위치와 속성을 제안한다. JSON 객체 하나만 출력한다. 키는 제공된 위치ID, 값은 {"key":"항목명","label":"hide","duplicate":"exclude","missing":"blank","size":"auto","next":"auto","wrap":"original"} 형식이다.
항목명은 ${keys.join(", ")} 또는 기존 사용자항목. 고정 라벨과 장식은 생략한다. 여러 문단에 걸친 제목과 본문은 중간 소제목까지 같은 항목으로 연결한다. 별도 온라인·지면 시점과 표의 직위·성명·연락처는 구분한다.
label은 값만 넣으면 hide, 항목명이 필요하면 show, 본문처럼 원고 그대로면 auto. 별도 표의 항목은 duplicate exclude, 본문에도 필요하면 keep. 별도 표 직전 원고에 붙을 수 있는 묶음 제목은 표의 고정 라벨을 참고해 headings에 쉼표로 구분해 제안한다. 예시 "신청,신청 정보". 값이 없으면 missing blank, 불필요한 선택 문단은 remove. 분량이 가변이면 size auto, 고정 칸은 fixed. 다음 문단과 함께 배치할 제목이나 바로 뒤 그림과 붙일 표는 next link, 나머지 auto. 표 전체에 같은 next 사용. wrap은 원래 기호를 유지하면 original, 제거하면 none.`;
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
  return {handle:scan.handle,sha256:scan.sha256,slots,properties};
}
