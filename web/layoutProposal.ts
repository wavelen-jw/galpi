export type Position={id:string;location:string;sample:string;length:number;hint:string;style:string};
export type Scan={handle:string;sha256:string;items:Position[]};
export type LayoutMap=Omit<Scan,"items">&{slots:Record<string,string>};
export const keys=["제목","부제","본문","전체","발표 기관","보도시점","온라인시점","지면시점","배포일","담당부서","담당자","연락처","비우기"];
export function proposalRequest(items:Position[]){
  // Only server-generated structural hints. Never include preview text, file names or IDs of stored files.
  return "이 문서의 입력 위치를 제안해 줘. 각 행은 위치ID, 위치, 유형, 글자수, 글자모양 번호다.\n"+
    JSON.stringify(items.map(x=>[x.id,x.location,x.hint,x.length,/^\d+$/.test(x.style)?x.style:""]));
}
export const proposalGuide="문서의 구조에 따라 각 입력 위치를 새 원고의 항목에 연결한다. JSON 객체 하나만 출력한다. 키는 제공된 위치ID, 값은 다음 중 하나다. "+keys.join(", ")+
  ". 고정 라벨과 장식은 생략한다. 같은 제목 또는 본문이 여러 문단이면 해당 위치마다 같은 항목명을 지정한다. 본문 중간 소제목도 본문에 포함한다. 별도 온라인·지면 시점은 각각 연결한다. 담당 부서명과 담당자 이름·연락처는 해당 항목에, 교체할 정보가 없는 이전 담당 정보는 비우기에 연결한다. 기존 원고 문장이 남지 않도록 한다.";
export function suggestions(text:string,scan:Scan):LayoutMap{
  const raw=JSON.parse(text.trim().replace(/^```(?:json)?\s*/i,"").replace(/\s*```$/,""));
  const slots:Record<string,string>={};
  for(const x of scan.items)if(keys.includes(raw?.[x.id]))slots[x.id]=raw[x.id];
  if(!Object.keys(slots).length)throw Error("입력 위치를 제안받지 못했습니다. 직접 지정할 수 있습니다.");
  return {handle:scan.handle,sha256:scan.sha256,slots};
}
