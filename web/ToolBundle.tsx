import {useState} from "react";
import {Icon,type SymbolName} from "./ui";
import type {Kind,MarketItem} from "./ToolMarket";

export type Reference={kind:Exclude<Kind,"bundle">;id:string};
export const labels={skill:"스킬",plugin:"플러그인",connector:"커넥터",bundle:"묶음"};
const icons:Record<Kind,SymbolName>={skill:"book",plugin:"panel",connector:"report",bundle:"folder"};
export const identity=(it:{kind:Kind;id:string})=>it.kind+"/"+it.id;
export function Badge({kind}:{kind:Kind}){
  return <span className={"tm-icon tm-"+kind}><Icon name={icons[kind]} size={22}/></span>;
}

// Resolve against this viewer's current catalog. Unavailable entries never
// receive the source ID, name, credentials, personal work or a launch action.
export function BundleMembers({item,items,show,busy}:{
  item:MarketItem;items:MarketItem[];show:(tool:MarketItem)=>void;busy:boolean;
}){
  const tools=new Map(items.map(it=>[identity(it),it]));
  return <section className="tm-members" aria-label="구성 도구">
    <h4>구성 도구 <small>{item.members?.length}</small></h4>
    {item.members?.map((ref,i)=>{
      const tool=ref&&tools.get(identity(ref));
      if(!tool||!tool.available)return <div key={i} className="tm-missing">
        <Icon name="shield" size={18}/>이용할 수 없는 도구
      </div>;
      return <button key={identity(tool)} disabled={busy} aria-label={tool.name} onClick={()=>show(tool)}>
        <Badge kind={tool.kind}/>
        <span className="tm-summary"><b>{tool.name}</b>
          <small>{labels[tool.kind]} · {tool.author}{tool.installed?" · 추가됨":""}</small></span>
        <span className="tm-member-action">{tool.kind==="connector"?"자료 조회":tool.installed||tool.owned||tool.builtin?"사용하기":"권한 확인"}</span>
        <Icon name="right" size={16}/>
      </button>;
    })}
    <small>도구를 선택해 권한을 확인하고 사용하세요. 설치·로그인은 도구마다 별도로 진행합니다.</small>
  </section>;
}

const normalize=(value:string)=>value.normalize("NFKC").toLowerCase().replace(/\s/g,"");
export function BundleEditor({item,items,busy,submit}:{
  item?:MarketItem;items:MarketItem[];busy:boolean;submit:(data:Record<string,unknown>)=>void;
}){
  const [name,title]=useState(item?.name??"");
  const [description,describe]=useState(item?.description??"");
  const [term,search]=useState("");
  const [only,limit]=useState(false);
  const tools=items.filter(it=>it.kind!=="bundle"&&it.available);
  const lookup=new Map(tools.map(it=>[identity(it),it]));
  const [chosen,select]=useState(()=>item?.members?.flatMap(r=>r&&lookup.has(identity(r))?[identity(r)]:[])??[]);
  const [removed]=useState((item?.members?.length??0)-chosen.length);
  const [confirmed,confirm]=useState(false);
  const requiresCheck=removed>0||!!item?.published||item?.status==="pending";
  const visible=tools.filter(it=>(!only||chosen.includes(identity(it)))&&
    normalize([it.name,it.author,labels[it.kind],it.description,...it.tags].join(" ")).includes(normalize(term)));
  const valid=name.trim()&&description.trim()&&chosen.length&&(!requiresCheck||confirmed);
  return <form className="tm-stack tm-bundle-editor" onSubmit={e=>{
    e.preventDefault();
    if(!valid||busy)return;
    const members=chosen.map(key=>{
      const {kind,id}=lookup.get(key)!;
      return {kind,id};
    });
    submit({action:item?"market.bundle.update":"market.bundle.create",name:name.trim(),description:description.trim(),members});
  }}>
    <label className="tm-field">업무 이름
      <input required maxLength={80} placeholder="예산 집행 검토" value={name} onChange={e=>title(e.target.value)}/>
    </label>
    <label className="tm-field">사용 설명
      <textarea rows={3} required maxLength={2000} placeholder="어떤 도구로 자료를 확인하고 어떻게 작업하는지 적어 주세요."
        value={description} onChange={e=>describe(e.target.value)}/>
    </label>
    <small>공유할 때는 이름과 설명이 그대로 보입니다. 내부 자료나 개인 정보는 적지 마세요.</small>
    <div className="tm-options">
      <b>구성 도구 · {chosen.length}개 선택</b>
      <button type="button" aria-pressed={only} onClick={()=>{search("");limit(!only);}}>{only?"전체 보기":"선택한 도구만 보기"}</button>
    </div>
    <label className="tm-search"><Icon name="search" size={18}/>
      <input aria-label="구성 도구 검색" placeholder="도구 이름, 등록자, 유형 검색" type="search"
        value={term} onChange={e=>search(e.target.value)}/>
    </label>
    <div className="tm-choices">
      {visible.map(tool=>{
        const key=identity(tool),checked=chosen.includes(key);
        return <label key={key}>
          <input type="checkbox" aria-label={tool.name} checked={checked} disabled={!checked&&chosen.length>=100}
            onChange={()=>select(checked?chosen.filter(k=>k!==key):[...chosen,key])}/>
          <Badge kind={tool.kind}/>
          <span className="tm-summary"><b>{tool.name}</b><small>{labels[tool.kind]} · {tool.author}</small></span>
        </label>;
      })}
      {!visible.length&&<p>해당하는 도구가 없습니다.</p>}
    </div>
    {chosen.length===100&&<small>한 묶음에는 도구 100개까지 담을 수 있습니다.</small>}
    <p className="tm-help">각 도구의 이용 권한은 그대로 유지됩니다. 받는 사람에게 권한이 없는 도구는 이름도 보이지 않습니다. 개인 작업과 인증정보는 포함되지 않습니다.</p>
    {requiresCheck&&<label className="tm-check"><input type="checkbox" checked={confirmed} onChange={e=>confirm(e.target.checked)}/>
      <span>{removed>0&&"이용할 수 없는 도구 "+removed+"개는 빠집니다. "}
        {(item?.published||item?.status==="pending")&&"저장하면 기존 게시나 승인 요청이 중지됩니다. 다시 게시하려면 새 판본을 신청하세요. "}
        변경 사항을 확인했습니다.</span>
    </label>}
    <div className="tm-actions"><button className="primary" disabled={busy||!valid}>묶음 저장</button></div>
  </form>;
}
