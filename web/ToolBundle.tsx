import {ToolMark} from "./ToolMark";
import {useState} from "react";
import {Icon} from "./ui";
import {permissionHelp,pluginPermissions} from "./pluginPermissions";
import type {Kind,MarketItem} from "./ToolMarket";

export type Reference={kind:Exclude<Kind,"bundle"|"agent">;id:string};
export const labels={agent:"에이전트",skill:"스킬",plugin:"플러그인",connector:"커넥터",bundle:"묶음"};
export const identity=(it:{kind:Kind;id:string})=>it.kind+"/"+it.id;
export function Badge({kind,name,sourceGroup}:{kind:Kind;name?:string;sourceGroup?:string}){
  return <ToolMark kind={kind} name={name} group={sourceGroup} className="tm-icon"/>;
}

// Resolve against this viewer's current catalog. Unavailable entries never
// receive the source ID, name, credentials, personal work or a launch action.
type BundleProps={item:MarketItem;items:MarketItem[];busy:boolean;skills:boolean};
function members(item:MarketItem,items:MarketItem[]){
  const tools=new Map(items.map(it=>[identity(it),it]));
  return (item.members??[]).map(ref=>ref?tools.get(identity(ref)):undefined);
}
function canAdd(tool:MarketItem|undefined,skills:boolean):tool is MarketItem{
  return !!tool?.available&&(tool.kind==="connector"?!tool.pinned:
    !tool.installed&&!tool.owned&&(tool.kind!=="skill"||skills));
}
function status(tool:MarketItem,skills:boolean){
  if(tool.removed)return tool.kind==="plugin"?"내 도구 등록 필요":"내 스킬 등록 필요";
  if(tool.kind==="skill"&&!skills)return "현재 대화에서 사용 불가";
  if(tool.kind==="connector")return (tool.authLabel||"인증 방식 확인")+(tool.pinned?" · 고정됨":"");
  const extra=tool.requiresLogin?"인증 필요":"";
  if(tool.kind==="plugin"&&!tool.installed)return extra?"설치 필요 · "+extra:"설치 필요";
  if(tool.updatedEdition)return "새 버전 확인";
  if(tool.kind==="skill"&&!tool.installed&&!tool.owned)return "직접 사용 가능";
  return extra||"사용 가능";
}
export function BundleMembers({item,items,show,busy,skills,add,start}:BundleProps&{
  show:(tool:MarketItem)=>void;add:()=>void;start:(question:string)=>void;
}){
  const entries=members(item,items);
  const questions=item.questions?.length?item.questions:[item.name+" 업무를 시작하려고 합니다. 준비할 자료와 검토 순서를 알려 주세요."];
  const [index,choose]=useState(0);
  const question=questions[index]??questions[0];
  return <>
    <section className="tm-members" aria-label="구성 도구">
      <div className="tm-options"><h4>구성 도구 <small>{entries.length}</small></h4>
        {entries.some(t=>canAdd(t,skills))&&<button className="tm-link" disabled={busy} onClick={add}>선택해서 추가</button>}
      </div>
      {entries.map((tool,i)=>{
        if(!tool?.available)return <div key={i} className="tm-missing">
          <Icon name="shield" size={18}/>이용할 수 없는 도구
        </div>;
        const state=status(tool,skills);
        return <button key={identity(tool)} disabled={busy} aria-label={tool.name} aria-description={state} onClick={()=>show(tool)}>
          <Badge kind={tool.kind} name={tool.name} sourceGroup={tool.sourceGroup}/>
          <span className="tm-summary"><b>{tool.name}</b><small>{labels[tool.kind]} · {tool.author}</small></span>
          <span className={"tm-member-state"+(tool.requiresLogin||!tool.installed&&tool.kind==="plugin"?" tm-attention":"")}>{state}</span>
          <Icon name="right" size={16}/>
        </button>;
      })}
      <small>도구를 선택해 바로 사용하거나 설치하세요. 개별 인증은 실행할 때 진행합니다.</small>
    </section>
    <section className="tm-questions">
      <div className="tm-options"><b>예시 질문</b>
        {questions.length>1&&<select aria-label="질문 선택" value={index} onChange={e=>choose(Number(e.target.value))}>
          {questions.map((q,i)=><option key={i} value={i}>{i+1}. {q}</option>)}
        </select>}
      </div>
      <p>{question}</p>
      <div className="tm-options"><small>새 대화에 질문과 도구 바로가기를 준비합니다. 사용할 도구는 직접 선택하세요.</small>
        <button className="primary" disabled={busy} onClick={()=>start(question)}>대화 시작</button>
      </div>
    </section>
  </>;
}

export function BundleAdd({item,items,busy,skills,submit}:BundleProps&{submit:(choices:object[])=>void}){
  const [checked,select]=useState<string[]>([]);
  const offers=members(item,items).filter(t=>canAdd(t,skills));
  const chosen=offers.filter(tool=>checked.includes(identity(tool)));
  return <form className="tm-stack" onSubmit={e=>{
    e.preventDefault();
    if(!busy&&chosen.length)submit(chosen.map(({kind,id,version,revision,permissions,requiresLogin})=>
      ({kind,id,version,revision,permissions,requiresLogin,confirm:true})));
  }}>
    <h3>{item.name}</h3>
    <p>각 도구의 권한을 확인하고 추가에 동의하는 항목만 선택하세요. 기존 설치와 로그인 상태는 그대로 유지됩니다.</p>
    <div className="tm-bulk">
      {offers.map(tool=>{
        const key=identity(tool),active=checked.includes(key);
        return <label key={key}>
          <input type="checkbox" aria-label={tool.name} disabled={busy} checked={active}
            onChange={()=>select(active?checked.filter(k=>k!==key):[...checked,key])}/>
          <span><b>{tool.name}</b>
            <small>{labels[tool.kind]} · {tool.author} · 버전 {tool.version.slice(0,10)}</small>
            {tool.kind==="skill"&&<small>추가하면 관련 질문에 자동으로 선택될 수 있습니다.</small>}
            {tool.kind==="connector"&&<small>내 도구에 고정합니다. 조회 권한은 그대로 유지됩니다.</small>}
            {tool.requiresLogin&&<small>실행 시 본인 인증 필요</small>}
            {tool.conditions.map((text,i)=><small key={i}>{text}</small>)}
            {tool.materials.length>0&&<small>포함 자료 · {tool.materials.join(" · ")}</small>}
            <strong>필요 권한</strong>
            {tool.permissions.length?tool.permissions.map(p=><small key={p}>
              {tool.kind==="plugin"&&Object.hasOwn(pluginPermissions,p)?pluginPermissions[p]+" · "+permissionHelp[p]:p}
            </small>):<small>별도 권한 없음</small>}
          </span>
        </label>;
      })}
    </div>
    <div className="tm-options"><b>{chosen.length}개 선택</b>
      <button className="primary" disabled={busy||!chosen.length}>선택한 도구 추가</button>
    </div>
  </form>;
}

const normalize=(value:string)=>value.normalize("NFKC").toLowerCase().replace(/\s/g,"");
export function BundleEditor({item,items,busy,submit}:{
  item?:MarketItem;items:MarketItem[];busy:boolean;submit:(data:Record<string,unknown>)=>void;
}){
  const [name,title]=useState(item?.name??"");
  const [description,describe]=useState(item?.description??"");
  const [examples,write]=useState(item?.questions?.join("\n")??"");
  const questions=examples.split("\n").map(s=>s.trim()).filter(Boolean);
  const invalid=questions.length>5||questions.some(q=>Array.from(q).length>300);
  const [term,search]=useState("");
  const [only,limit]=useState(false);
  const tools=items.filter(it=>it.kind!=="bundle"&&it.kind!=="agent"&&it.available);
  const lookup=new Map(tools.map(it=>[identity(it),it]));
  const [chosen,select]=useState(()=>item?.members?.flatMap(r=>r&&lookup.has(identity(r))?[identity(r)]:[])??[]);
  const [removed]=useState((item?.members?.length??0)-chosen.length);
  const [confirmed,confirm]=useState(false);
  const visible=only?chosen.map(key=>lookup.get(key)!):tools.filter(it=>
    normalize([it.name,it.author,labels[it.kind],it.description,...it.tags].join(" ")).includes(normalize(term)));
  const valid=name.trim()&&description.trim()&&chosen.length&&!invalid&&(!removed||confirmed);
  function move(i:number,direction:number){
    const next=[...chosen];
    next.splice(i+direction,0,...next.splice(i,1));
    select(next);
  }
  return <form className="tm-stack tm-bundle-editor" onSubmit={e=>{
    e.preventDefault();
    if(!valid||busy)return;
    const members=chosen.map(key=>{
      const {kind,id}=lookup.get(key)!;
      return {kind,id};
    });
    submit({action:item?"market.bundle.update":"market.bundle.create",name:name.trim(),description:description.trim(),questions,members});
  }}>
    <label className="tm-field">업무 이름
      <input required maxLength={80} placeholder="예산 집행 검토" value={name} onChange={e=>title(e.target.value)}/>
    </label>
    <label className="tm-field">사용 설명
      <textarea aria-label="사용 설명" rows={3} required maxLength={2000} placeholder="어떤 도구로 자료를 확인하고 어떻게 작업하는지 적어 주세요."
        value={description} onChange={e=>describe(e.target.value)}/>
    </label>
    <label className="tm-field">예시 질문
      <textarea aria-label="예시 질문" value={examples} rows={2} placeholder="배정액과 집행 내역을 대조해 검토할 항목을 정리해 주세요."
        onChange={e=>write(e.target.value)}/>
    </label>
    <small role={invalid?"alert":undefined}>선택 사항 · 한 줄에 한 질문씩, 각 300자 이내로 5개까지 입력하세요.
      이름·설명·질문은 공유되므로 개인 정보나 내부 자료를 적지 마세요.</small>
    <div className="tm-options">
      <b>구성 도구 · {chosen.length}개 선택</b>
      <button type="button" aria-pressed={only} onClick={()=>{search("");limit(!only);}}>{only?"전체 보기":"선택한 도구만 보기"}</button>
    </div>
    {!only&&chosen.length>1&&<small>순서를 바꾸려면 ‘선택한 도구만 보기’를 누르세요.</small>}
    {only?<small>위아래 화살표로 구성 도구의 순서를 바꾸세요.</small>:<label className="tm-search"><Icon name="search" size={18}/>
      <input aria-label="구성 도구 검색" placeholder="도구 이름, 등록자, 유형 검색" type="search"
        value={term} onChange={e=>search(e.target.value)}/>
    </label>}
    <div className="tm-choices">
      {visible.map((tool,i)=>{
        const key=identity(tool),checked=chosen.includes(key);
        return <div key={key}><label>
          <input type="checkbox" aria-label={tool.name} checked={checked} disabled={!checked&&chosen.length>=100}
            onChange={()=>select(checked?chosen.filter(k=>k!==key):[...chosen,key])}/>
          <Badge kind={tool.kind} name={tool.name} sourceGroup={tool.sourceGroup}/>
          <span className="tm-summary"><b>{tool.name}</b><small>{labels[tool.kind]} · {tool.author}</small></span>
        </label>
          {only&&<>
            <button type="button" disabled={!i} aria-label={tool.name+" 위로"} onClick={()=>move(i,-1)}>↑</button>
            <button type="button" disabled={i===chosen.length-1} aria-label={tool.name+" 아래로"} onClick={()=>move(i,1)}>↓</button>
          </>}
        </div>;
      })}
      {!visible.length&&<p>해당하는 도구가 없습니다.</p>}
    </div>
    {chosen.length===100&&<small>한 묶음에는 도구 100개까지 담을 수 있습니다.</small>}
    <p className="tm-help">각 도구의 이용 권한은 그대로 유지됩니다. 받는 사람에게 권한이 없는 도구는 이름도 보이지 않습니다. 개인 작업과 인증정보는 포함되지 않습니다.</p>
    {item&&<small>직접 공유 대상에게는 수정 내용이 바로 보입니다. 마켓 게시본과 제출한 심사본은 그대로 유지됩니다.</small>}
    {removed>0&&<label className="tm-check"><input type="checkbox" checked={confirmed} onChange={e=>confirm(e.target.checked)}/>
      <span>이용할 수 없는 도구 {removed}개를 제외하고 저장합니다.</span>
    </label>}
    <div className="tm-actions"><button className="primary" disabled={busy||!valid}>묶음 저장</button></div>
  </form>;
}
