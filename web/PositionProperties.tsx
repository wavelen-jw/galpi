import {options,repeatRule,type Position,type Rule} from "./layoutProposal";

export function RepeatTableOption({item,rule,change,disabled,toggle}:{
  item:Position;rule?:Rule;change:(r:Rule)=>void;disabled:boolean;toggle:(item:Position)=>void;
}){
  const table=item.repeatTable;
  if(!table)return null;
  const active=rule?.tableRows==="repeat";
  return <div className="position-repeat">
    <label><input type="checkbox" checked={active} disabled={disabled} onChange={()=>toggle(item)}/>원고 표에 맞춰 행 반복</label>
    <small>머리글 유지 · {table.headers.join(" / ")}</small>
    <small>기존 데이터 {table.rows}행을 모두 원고의 마크다운(GFM) 표로 교체합니다. 머리글 이름이 모두 같은 표가 한 개 있어야 합니다. 띄어쓰기와 열 순서는 달라도 됩니다.</small>
    {active&&<>
      <label><input type="checkbox" checked={rule.rowNumber==="circled"} disabled={disabled}
        onChange={e=>change(repeatRule(e.target.checked))}/>첫 열에 순번 자동 부여</label>
      <small>①, ②, … 순서로 번호를 붙이고 맨 앞에 중복된 머리행을 제외합니다.</small>
    </>}
  </div>;
}

const titles={repeated:"제목 앞 같은 항목",indent:"항목 정렬",label:"항목명",duplicate:"본문 중복",missing:"값이 없을 때",size:"영역 크기",next:"다음 영역"};
export function PositionProperties({rule,change}:{rule:Rule;change:(r:Rule)=>void}){
  function patch(values:Rule){
    const next={...rule,...values};
    for(const k of Object.keys(next) as (keyof Rule)[])if(next[k]===undefined)delete next[k];
    change(next);
  }
  return <div className="position-props">
    {(Object.keys(options) as (keyof typeof options)[]).map(k=>
      <label key={k}>{titles[k]}
        <select aria-label={titles[k]} value={rule[k]??Object.keys(options[k])[0]} onChange={e=>patch({[k]:e.target.value})}>
          {Object.entries(options[k]).map(([v,t])=><option key={v} value={v}>{t}</option>)}
        </select>
      </label>)}
    {(["prefix","suffix"] as const).map(k=><label key={k}>{k==="prefix"?"접두어":"접미어"}
      <span><input type="checkbox" aria-label={(k==="prefix"?"접두어":"접미어")+" 직접 지정"} checked={rule[k]!==undefined}
        onChange={e=>patch({[k]:e.target.checked?"":undefined})}/>
      <input disabled={rule[k]===undefined} value={rule[k]??""} maxLength={32} placeholder={rule[k]===undefined?"자동":"없음"}
        aria-label={k==="prefix"?"앞에 넣을 글자":"뒤에 넣을 글자"} onChange={e=>patch({[k]:e.target.value})}/></span>
    </label>)}
    {rule.duplicate!=="keep"&&<label>묶음 제목<input maxLength={80} placeholder="쉼표로 구분" value={rule.headings??""}
      onChange={e=>patch({headings:e.target.value||undefined})}/></label>}
    <small>묶음 제목은 본문 끝에 별도 배치한 항목들 바로 앞에서만 제외합니다. 표의 다음 영역 설정은 표 전체에 적용됩니다.</small>
    {rule.indent==="outline"&&<small>가변 본문에서 번호와 기호 뒤에 이어지는 줄을 내용 시작점에 맞춥니다. 표의 셀과 고정 문단은 원본 정렬을 유지합니다.</small>}
    {rule.indent==="outline"&&rule.size!=="fixed"&&<>
      <label>말미 목록명<input maxLength={32} placeholder="선택" value={rule.listLabel??""}
        onChange={e=>patch({listLabel:e.target.value||undefined})}/></label>
      <label>맺음 표시<input maxLength={32} placeholder="선택" value={rule.endMark??""}
        onChange={e=>patch({endMark:e.target.value||undefined})}/></label>
      <small>원고에 있는 목록 번호를 정렬하고 맺음 표시 앞을 두 칸 띄웁니다. 없는 문구는 추가하지 않습니다.</small>
    </>}
    {rule.missing==="original"&&<strong>원고에 값이 없으면 이전 문서의 정보가 남습니다.</strong>}
    {rule.size==="fixed"&&<small>넘치는 문단은 마지막 칸에 이어 씁니다. 글자 수와 쪽수는 달라질 수 있습니다.</small>}
  </div>;
}
