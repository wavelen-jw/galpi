import {useTextLimit} from "./useTextLimit";
import {useEffect, useState} from "react";
import type {Chat} from "./chatTypes";
import {hostApi, type HostAccess} from "./onedit";
import type {Fields,Skill} from "./PersonalSkills";
import {cleanQuote, differences, exactSpan, fieldNames, initial, labels, rule, ruleText, setEvidence, withAvailable,
  type Draft, type Origin, type Rule} from "./skillDraft";
import {sourceLocation} from "./citationDisplay";
import "./skillReview.css";
import type {SelectedTurn} from "./SkillSources";
import {getStudioData} from "./studioRun";
import {Icon} from "./ui";

export type TurnPin=Pick<SelectedTurn,"chat"|"id"|"role">;

export function selectedPart(chat:Chat,pin:TurnPin):SelectedTurn {
  const t=chat.turns.find(t=>t.id===pin.id && t.status==="completed");
  if(!t)throw Error("editor_skill_draft_missing");
  const role={both:"문답",request:"최초 요청",revision:"수정 요청",final:"최종 채택 답변"}[pin.role];
  return {...pin,label:chat.title+" · "+role,question:pin.role==="final"?"":t.question,
    answer:pin.role==="both"||pin.role==="final"?t.answer:""};
}

export function SkillIdentity({draft,change}:{draft:Draft;change:(patch:Partial<Draft>)=>void}){
  const limit=useTextLimit(draft.title,80);
  return <>
    <label>스킬 이름 *<input required value={draft.title} {...limit.input} onChange={e=>change({title:e.target.value})}
      placeholder="예) 현장 점검 결과 정리"/></label>
    {limit.hint}
    <label>사용 시점<input value={draft.description} maxLength={240} onChange={e=>change({description:e.target.value})}
      placeholder="자동 선택에 쓸 업무나 요청을 간단히 적으세요"/></label>
    {(draft.title.length>80 || draft.description.length>240) && <small role="alert">이름은 80자, 사용 시점은 240자 이내로 줄여 주세요.</small>}
  </>;
}

export function SkillReview({auth,draft,fields,original,available,baseline,change}:{
  auth:HostAccess;draft:Draft;fields:Fields & Pick<Skill,"documentStyle">;original?:Skill;available?:Draft["sources"];baseline?:Draft;change:(patch:Partial<Draft>)=>void;
}) {
  const {rules,sources}=draft;
  const pool=available?withAvailable(sources,available):sources;
  const base=baseline??initial(original);
  const cited=new Set(rules.flatMap(r=>r.refs));
  const unused=Object.entries(sources).filter(([id])=>!cited.has(id));
  const changed=fieldNames.filter(k=>original && original[k]!==fields[k].trim());
  // Keep provenance on untouched lines when undoing a block of changes.
  function restore(k:keyof Fields,value:string) {
    if(k!=="prompt"){change({[k]:value});return;}
    if(original && value===original.prompt){change({rules:base.rules,sources:base.sources});return;}
    const lines=value.split("\n"),before=rules.map(ruleText);
    let head=0,tail=0;
    while(head<lines.length && before[head]===lines[head])head++;
    while(tail<Math.min(lines.length,rules.length)-head && before.at(-1-tail)===lines.at(-1-tail))tail++;
    change({rules:[...rules.slice(0,head),...lines.slice(head,lines.length-tail).map(t=>rule(t)),...rules.slice(rules.length-tail)]});
  }
  return <>
    {!!unused.length && <details className="proof-unused">
      <summary>근거로 연결되지 않은 자료 {unused.length}건</summary>
      <small>필요한 조건이 빠졌는지 확인하세요. 지침에서 근거를 연결하거나 그대로 둘 수 있습니다.</small>
      {unused.map(([id,o])=><p key={id}>{id} · {name(o)}{o.type==="direct"?" · "+o.text:""}</p>)}
    </details>}
    {rules.map((r,i)=>{
      const section=fields.documentStyle && r.text.match(/^## (1차 집필|2차 편집|출력 서식|한 쪽 분량|작성 방법)\n/);
      const prefix=section?section[0]:"";
      return <div className="studio-rule" key={i}>
      <div className="studio-line">
        <b>{section?section[1]:fields.documentStyle==="press"&&i===0?"기본 원칙":"지침 "+(i+1)}</b>
        {!section&&<button className="icon-btn" type="button" aria-label={"지침 "+(i+1)+" 삭제"}
          onClick={()=>change({rules:rules.filter((_,n)=>i!==n)})}><Icon name="trash" size={16}/></button>}
      </div>
      <textarea aria-label={section?section[1]:"지침 "+(i+1)} value={r.text.slice(prefix.length)} rows={Math.min(7,Math.max(2,Math.ceil(r.text.length/35)))}
        placeholder="반복할 절차, 판단 기준, 출력 형식 등"
        onChange={e=>change({rules:rules.map((v,n)=>i===n?{...v,text:prefix+e.target.value,status:v.refs.length?"pending":undefined}:v)})}/>
      {!!r.text && <Proof auth={auth} sources={sources} pool={pool} item={r} update={(next,extra)=>
        change({rules:rules.map((v,n)=>i===n?next:v),sources:extra?{...sources,...extra}:sources})}/>}
    </div>;})}
    <div className="studio-line">
      {fields.documentStyle!=="public-report"&&<button className="secondary" type="button" onClick={()=>change({rules:[...rules,rule()]})}>지침 추가</button>}
      <small>{fields.prompt.length>4000?"본문을 줄여 주세요. ":""}{fields.prompt.length.toLocaleString()} / 4,000</small>
    </div>
    {original && <div className="studio-changes">
      <div className="studio-line"><b>변경 비교</b>
        <button className="secondary" disabled={!changed.length && JSON.stringify(base.rules)===JSON.stringify(rules)} onClick={()=>change(base)}>기존 스킬로 되돌리기</button>
      </div>
      {!changed.length && <small>저장된 스킬과 같은 내용입니다.</small>}
      {changed.map(k=><div key={k}><h4>{labels[k]}</h4>
        {differences(original[k],fields[k].trim()).map((part,i)=><div key={i}>
          <div className="skill-compare">
            <div><small>변경 전</small>{part.before || "없음"}</div>
            <div><small>변경 후</small>{part.after || "없음"}</div>
          </div>
          <button className="writing-back" onClick={()=>restore(k,part.restore())}>이 변경 취소</button>
        </div>)}
      </div>)}
    </div>}
  </>;
}

type Passage={loc:string;body:string;n?:number};
type Reading={rows:Passage[];more?:boolean;label?:string};
const roleLabel={both:"문답",request:"최초 요청",revision:"수정 요청",final:"최종 채택 답변"};
const name=(o:Origin)=>o.type==="file"?o.name:o.type==="skill"?o.title:o.type==="turn"?
  "선택한 대화 · "+roleLabel[o.role]:"직접 입력";

// Resolve saved references with the current owner's grants. Display only
// fetched source text, never a cached model quotation as a substitute.
async function read(auth:HostAccess,origin:Origin,quote:string,start=1):Promise<Reading>{
  if(origin.type==="direct")return {rows:[{loc:"",body:origin.text}]};
  if(origin.type==="turn"){
    const chat=await getStudioData<Chat>(auth,"/chats/"+encodeURIComponent(origin.chat));
    const part=selectedPart(chat,origin);
    return {label:part.label,rows:[{loc:"요청",body:part.question},{loc:"답변",body:part.answer}].filter(p=>p.body)};
  }
  if(origin.type==="skill"){
    if(!origin.key.startsWith("personal-")){
      const catalog=await hostApi<{key:string;sha256:string;method:string}[]>(auth,"writing-skills",{});
      const item=catalog.find(s=>s.key===origin.key && s.sha256===origin.sha256);
      if(!item)throw Error();
      return {rows:[{loc:"작성법",body:item.method}]};
    }
    const skill=origin.prior??await hostApi<Skill>(auth,"personal-get",{key:origin.key});
    if("sha256" in skill && skill.sha256!==origin.sha256)throw Error();
    return {label:origin.prior?"저장 전 지침":"",rows:[{loc:"이름",body:skill.title},{loc:"사용 시점",body:skill.description},{loc:"지침",body:skill.prompt}]};
  }
  if(quote) {
    const result=await hostApi<{rows:Passage[];matched:boolean}>(auth,"studio-excerpt",{id:origin.id,quote});
    if(result.matched && result.rows.length)return {rows:result.rows};
  }
  const rows=await getStudioData<Passage[]>(auth,"/files/"+encodeURIComponent(origin.id)+"/passages?start="+start);
  return {rows,more:rows.length===100};
}

type Resolved=Reading & {matches:{row:Passage;start:number;end:number}[]};
async function resolve(auth:HostAccess,origin:Origin,quote:string,start=1):Promise<Resolved|null>{
  try{
    const reading=await read(auth,origin,quote,start);
    const matches=reading.rows.flatMap(row=>{
      const span=exactSpan(row.body,quote);
      return span?[{row,...span}]:[];
    });
    return {...reading,matches};
  }catch{return null;}
}

function Excerpts({result,quote,pick}:{result?:Resolved|null;quote:string;pick?:(text:string)=>void}) {
  if(result===undefined)return <p role="status">원문 확인 중…</p>;
  if(!result?.rows.length)return <p role="alert">원문을 열 수 없습니다. 자료와 권한을 확인하세요.</p>;
  const select=(node:HTMLElement)=>{
    const range=window.getSelection();
    if(range?.rangeCount && node.contains(range.getRangeAt(0).commonAncestorContainer)){
      const text=cleanQuote(range.toString());
      if(text && text.length<=200)pick?.(text);
    }
  };
  if(result.matches.length)return <>
    <small className="match-label">원문 일치</small>
    {result.matches.map(({row,start,end},i)=><div key={i}>
      <small>{result.label} {sourceLocation(row.loc)}</small>
      <p onMouseUp={e=>select(e.currentTarget)} onTouchEnd={e=>select(e.currentTarget)}>
        {start>100?"…":""}{row.body.slice(Math.max(0,start-100),start)}
        <mark>{row.body.slice(start,end)}</mark>
        {row.body.slice(end,end+100)}{row.body.length>end+100?"…":""}
      </p>
    </div>)}
  </>;
  return <>
    {quote?<small role="alert">원문에 일치하는 구간이 없습니다.</small>:
      !pick && <small>구간이 지정되지 않았습니다. 근거 변경에서 원문을 선택하세요.</small>}
    {result.label && <small>{result.label}</small>}
    <div className="proof-pages">
      {result.rows.map((p,i)=><div key={i}>
        <small>{sourceLocation(p.loc)}</small>
        <p onMouseUp={e=>select(e.currentTarget)} onTouchEnd={e=>select(e.currentTarget)}>{p.body}</p>
      </div>)}
    </div>
  </>;
}

function LinkEditor({auth,pool,previous,quote,done,cancel}:{
  auth:HostAccess;pool:Draft["sources"];previous?:string;quote:string;
  done:(id:string,quote:string)=>void;cancel:()=>void;
}) {
  const [id,choose]=useState(previous??Object.keys(pool)[0]);
  const [term,search]=useState(quote);
  const [start,page]=useState(1);
  const [result,show]=useState<Resolved|null>();
  const source=pool[id];
  const query=cleanQuote(term);
  useEffect(()=>{
    let active=true;
    show(undefined);
    const timer=window.setTimeout(()=>{
      void resolve(auth,source,query,start).then(r=>{if(active)show(r);});
    },query?250:0);
    return ()=>{active=false;window.clearTimeout(timer);};
  },[auth,source,query,start]);
  function edit(text:string){search(text);page(1);}
  return <div className="proof-editor">
    <label>근거 자료
      <select value={id} onChange={e=>{choose(e.target.value);edit("");}}>
        {Object.entries(pool).map(([key,origin])=><option key={key} value={key}>{key} · {name(origin)}</option>)}
      </select>
    </label>
    <label>원문 구간
      <input maxLength={200} autoComplete="off" value={term} placeholder="원문에서 선택하거나 그대로 입력하세요"
        onChange={e=>edit(e.target.value)}/>
    </label>
    <small>아래 원문에서 200자 이내로 선택하세요. 문서 전체에서 입력한 구절을 찾습니다.</small>
    <Excerpts result={result} quote={query} pick={edit}/>
    {(result?.more || start>1) && <div className="proof-actions">
      <button className="secondary" disabled={start===1} onClick={()=>page(start-100)}>이전 구간</button>
      <button className="secondary" disabled={!result?.more} onClick={()=>page(start+100)}>다음 구간</button>
    </div>}
    <div className="proof-actions">
      <button className="secondary" onClick={cancel}>취소</button>
      <button className="primary" disabled={!result?.matches.length || !query || !source}
        onClick={()=>done(id,query)}>{previous?"변경 적용":"근거 추가"}</button>
    </div>
  </div>;
}

function Proof({auth,sources,pool,item,update}:{
  auth:HostAccess;sources:Draft["sources"];pool:Draft["sources"];item:Rule;
  update:(next:Rule,extra?:Draft["sources"])=>void;
}) {
  const [open,set]=useState(false);
  const [editing,edit]=useState<string>();
  const [results,show]=useState<Record<string,Resolved|null>>({});
  const {refs,quotes,status}=item;
  useEffect(()=>{
    let active=true;
    if(open)show({});
    if(open)for(const id of refs){
      void resolve(auth,sources[id],quotes?.[id]??"").then(result=>{
        if(active)show(prev=>({...prev,[id]:result}));
      });
    }
    return ()=>{active=false;};
  },[auth,sources,refs,quotes,open]);
  const checked=refs.every(id=>results[id]?.matches.length);
  const unavailable=refs.some(id=>{
    const origin=sources[id],quote=quotes?.[id];
    if(!origin || !quote || (origin.type==="direct" && !exactSpan(origin.text,quote)))return true;
    return Object.hasOwn(results,id) && !results[id]?.matches.length;
  });
  const options=Object.fromEntries(Object.entries(pool).filter(([id])=>!refs.includes(id)||id===editing));
  const add=!refs.length || editing==="";
  const saved=editing && results[editing]?.matches.length ? quotes?.[editing] : "";
  return <details className="proof-list" onToggle={e=>{set(e.currentTarget.open);edit(undefined);}}>
    <summary>{refs.length?"근거 보기 · "+refs.length+"건":"근거 연결"}
      {refs.length>0 && <small>{unavailable?"원문 확인 필요":status==="confirmed"?"확인함":
        status==="pending"?"다시 확인 필요":"AI 제안"}</small>}
    </summary>
    {open && <>
      {refs.map(id=><div className="rule-proof" key={id}>
        <b>{id} · {sources[id]?name(sources[id]):"원본 없음"}</b>
        <Excerpts result={results[id]} quote={quotes?.[id]??""}/>
        <div className="proof-actions">
          <button className="secondary" disabled={editing!==undefined} onClick={()=>edit(id)}>근거 변경</button>
          <button className="secondary" disabled={editing!==undefined}
            onClick={()=>update(setEvidence(item,id))}>근거 해제</button>
        </div>
      </div>)}
      {(editing!==undefined || add) && (Object.keys(options).length?
        <LinkEditor auth={auth} previous={editing||undefined} pool={options} quote={saved??""}
          cancel={()=>edit(undefined)} done={(id,q)=>{
            update(setEvidence(item,editing,id,q),{[id]:pool[id]});edit(undefined);
          }}/> : <small>초안 자료에 근거로 쓸 대화, 문서 또는 지침을 추가하세요.</small>)}
      {refs.length>0 && editing===undefined && <div className="proof-actions">
        {!!Object.keys(options).length && <button className="secondary" onClick={()=>edit("")}>다른 근거 연결</button>}
        <button className="secondary" disabled={!checked || status==="confirmed"}
          onClick={()=>update({...item,status:"confirmed"})}>근거 확인</button>
      </div>}
    </>}
  </details>;
}
