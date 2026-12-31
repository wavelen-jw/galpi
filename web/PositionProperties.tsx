import {canHangSubtitle,type TextStyle,options,repeatRule,type Position,type Rule} from "./layoutProposal";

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
export function PositionProperties({rule,change,styles,canFlow,field}:{rule:Rule;field?:string;canFlow?:boolean;styles?:TextStyle[];change:(r:Rule)=>void}){
  function patch(values:Rule){
    const next={...rule,...values};
    for(const k of Object.keys(next) as (keyof Rule)[])if(next[k]===undefined)delete next[k];
    change(next);
  }
  return <div className="position-props">
    {(Object.keys(options) as (keyof typeof options)[]).filter(k=>k!=="indent"||field!=="부제").map(k=>
      <label key={k}>{titles[k]}
        <select aria-label={titles[k]} disabled={k==="size"&&!!rule.overflow} value={rule[k]??Object.keys(options[k])[0]} onChange={e=>patch({[k]:e.target.value})}>
          {k==="indent"&&(field==="본문"||field==="제목")&&<option value="none">일반 문단 들여쓰기 없음</option>}
          {Object.entries(options[k]).map(([v,t])=><option key={v} value={v}>{t}</option>)}
        </select>
      </label>)}
    {field==="부제" && <label>부제 들여쓰기
      <select aria-label="부제 들여쓰기" value={rule.indent==="hanging"&&!canHangSubtitle(rule)?"":rule.indent??""}
        onChange={e=>patch({indent:(e.target.value||undefined) as Rule["indent"]})}>
        <option value="">원본 유지</option>
        <option value="none">일반 문단 들여쓰기 없음</option>
        <option value="outline">항목별 내어쓰기</option>
        <option value="hanging" disabled={!canHangSubtitle(rule)}>내어쓰기 · 항목마다 - 뒤 첫 글자에 맞춤</option>
      </select>
      {!canHangSubtitle(rule)&&<small>문단 수와 항목명은 자동으로 설정하고 접두어·접미어 직접 지정을 해제하면 내어쓰기를 선택할 수 있습니다.</small>}
    </label>}
    {(canFlow||rule.overflow) && <label>
      <input type="checkbox" checked={!!rule.overflow} onChange={e=>patch(e.target.checked?
        {overflow:"afterTable",size:"auto"}:{overflow:undefined})}/>
      첫 문단만 표에 넣고 나머지는 표 뒤에 이어 쓰기
      <small>본문을 표 안 한 곳에 연결할 때 사용합니다. 첫 문단이 길면 셀에 들어가는지 확인하세요.</small>
    </label>}
    {!!styles?.length && <label>글자 모양
      <select aria-label="글자 모양" value={rule.textStyle??""} onChange={e=>patch({textStyle:e.target.value||undefined})}>
        <option value="">기존 위치의 글자 모양 유지</option>
        {styles.map(s=><option value={s.id} key={s.id}>서식의 {s.pt}pt 일반 글자 · {s.id}번</option>)}
      </select>
    </label>}
    {(["prefix","suffix"] as const).map(k=><label key={k}>{k==="prefix"?"접두어":"접미어"}
      <span><input type="checkbox" aria-label={(k==="prefix"?"접두어":"접미어")+" 직접 지정"} checked={rule[k]!==undefined}
        onChange={e=>patch({[k]:e.target.checked?"":undefined})}/>
      <input disabled={rule[k]===undefined} value={rule[k]??""} maxLength={32} placeholder={rule[k]===undefined?"자동":"없음"}
        aria-label={k==="prefix"?"앞에 넣을 글자":"뒤에 넣을 글자"} onChange={e=>patch({[k]:e.target.value})}/></span>
    </label>)}
    {rule.duplicate!=="keep"&&<label>묶음 제목<input maxLength={80} placeholder="쉼표로 구분" value={rule.headings??""}
      onChange={e=>patch({headings:e.target.value||undefined})}/></label>}
    <small>묶음 제목은 본문 끝에 별도 배치한 항목들 바로 앞에서만 제외합니다. 표의 다음 영역 설정은 표 전체에 적용됩니다.</small>
    {rule.indent==="outline"&&<small>글머리표의 내어쓰기는 기본으로 적용합니다. 가변 본문에서는 목록의 단계와 말미 항목도 맞춥니다.</small>}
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
