import {useEffect, useState} from "react";
import type {Chat} from "./chatTypes";
import {hostApi, type HostAccess} from "./onedit";
import type {Fields,Skill} from "./PersonalSkills";
import {differences, fieldNames, initial, labels, rule, ruleText, type Draft, type Origin} from "./skillDraft";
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

function Evidence({auth,origin}:{auth:HostAccess;origin:Origin}) {
  const [text,show]=useState("");
  const [more,next]=useState(0);
  const [failed,fail]=useState(false);
  const [start,load]=useState(1);
  useEffect(()=>{
    let active=true;
    async function read() {
      if(origin.type==="direct")return origin.text;
      if(origin.type==="turn"){
        const chat=await getStudioData<Chat>(auth,"/chats/"+encodeURIComponent(origin.chat));
        const part=selectedPart(chat,origin);
        return [part.label,part.question,part.answer].filter(Boolean).join("\n");
      }
      if(origin.type==="skill"){
        if(!origin.key.startsWith("personal-")){
          const catalog=await hostApi<{key:string;sha256:string;method:string}[]>(auth,"writing-skills",{});
          const item=catalog.find(s=>s.key===origin.key && s.sha256===origin.sha256);
          if(!item)throw Error();
          return item.method;
        }
        const skill=await hostApi<Skill>(auth,"personal-get",{key:origin.key});
        if(skill.sha256!==origin.sha256)throw Error();
        return skill.prompt;
      }
      const rows=await getStudioData<{loc:string;body:string}[]>(auth,
        "/files/"+encodeURIComponent(origin.id)+"/passages?start="+start);
      if(active)next(rows.length===100?start+100:0);
      return rows.map(r=>r.loc+" · "+r.body).join("\n");
    }
    read().then(body=>{if(active)show(old=>start===1?body:old+"\n"+body);})
      .catch(()=>{if(active)fail(true);});
    return ()=>{active=false;};
  },[auth,origin,start]);
  return <div className="rule-proof">
    <b>{origin.type==="file"?origin.name:origin.type==="skill"?origin.title:origin.type==="turn"?"선택한 대화":"직접 입력"}</b>
    <p>{failed?"자료가 변경되었거나 접근할 수 없습니다.":text||"자료 확인 중…"}</p>
    {!!more && more>start && <button className="secondary" onClick={()=>load(more)}>다음 구간 보기</button>}
  </div>;
}

function Proof({auth,sources,ids}:{auth:HostAccess;sources:Draft["sources"];ids:string[]}) {
  const [open,set]=useState(false);
  return <details onToggle={e=>set(e.currentTarget.open)}>
    <summary>근거 보기 · {ids.length}건</summary>
    {open && ids.map(id=><Evidence key={id+JSON.stringify(sources[id])} origin={sources[id]} auth={auth}/>)}
  </details>;
}

export function SkillReview({auth,draft,fields,original,change}:{
  auth:HostAccess;draft:Draft;fields:Fields;original?:Skill;change:(patch:Partial<Draft>)=>void;
}) {
  const {rules,sources}=draft;
  const changed=fieldNames.filter(k=>original && original[k]!==fields[k].trim());
  // Keep provenance on untouched lines when undoing a block of changes.
  function restore(k:keyof Fields,value:string) {
    if(k!=="prompt"){change({[k]:value});return;}
    const lines=value.split("\n"),before=rules.map(ruleText);
    let head=0,tail=0;
    while(head<lines.length && before[head]===lines[head])head++;
    while(tail<Math.min(lines.length,rules.length)-head && before.at(-1-tail)===lines.at(-1-tail))tail++;
    change({rules:[...rules.slice(0,head),...lines.slice(head,lines.length-tail).map(t=>rule(t)),...rules.slice(rules.length-tail)]});
  }
  return <>
    <label>스킬 이름<input value={draft.title} maxLength={80} onChange={e=>change({title:e.target.value})}
      placeholder="예) 현장 점검 결과 정리"/></label>
    <label>사용 시점<input value={draft.description} maxLength={240} onChange={e=>change({description:e.target.value})}
      placeholder="자동 선택에 쓸 업무나 요청을 간단히 적으세요"/></label>
    {(draft.title.length>80 || draft.description.length>240) && <small role="alert">이름은 80자, 사용 시점은 240자 이내로 줄여 주세요.</small>}
    {rules.map((r,i)=><div className="studio-rule" key={i}>
      <div className="studio-line">
        <b>지침 {i+1}</b>
        <button className="icon-btn" aria-label={"지침 "+(i+1)+" 삭제"}
          onClick={()=>change({rules:rules.filter((_,n)=>i!==n)})}><Icon name="trash" size={16}/></button>
      </div>
      <textarea aria-label={"지침 "+(i+1)} value={r.text} rows={Math.min(7,Math.max(2,Math.ceil(r.text.length/35)))}
        placeholder="반복할 절차, 판단 기준, 출력 형식 등"
        onChange={e=>change({rules:rules.map((v,n)=>i===n?{...v,text:e.target.value}:v)})}/>
      {r.refs.length ? <Proof auth={auth} sources={sources} ids={r.refs}/> :
        r.text && !!Object.keys(sources).length && <small>연결된 근거가 없습니다. 직접 확인하세요.</small>}
    </div>)}
    <div className="studio-line">
      <button className="secondary" onClick={()=>change({rules:[...rules,rule()]})}>지침 추가</button>
      <small>{fields.prompt.length>4000?"본문을 줄여 주세요. ":""}{fields.prompt.length.toLocaleString()} / 4,000</small>
    </div>
    {original && <div className="studio-changes">
      <div className="studio-line"><b>변경 비교</b>
        <button className="secondary" disabled={!changed.length} onClick={()=>change(initial(original))}>기존 스킬로 되돌리기</button>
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
