import {useEffect,useRef,useState} from "react";

import {request,type TeamClient} from "./Teams";
import {failure,agency,type Recipient} from "./CollectionMail";
import type {Doc} from "./chatTypes";

// Match collection_roster.parts for free text. Only the server knows which
// spreadsheet cells contain recipients rather than notes or contact details.
const brackets=new Map([["(",")"],["（","）"],["[","]"],["【","】"]]);
const closing=new Set(brackets.values());
export function bracketError(text:string){
  const lines=text.split(/\r\n?|\n/);
  const header=lines.find(line=>line.trim())??"";
  if(text.includes("\t")||header.includes(",")&&header.split(",").some(cell=>
    /^(?:기관명?|대상기관명?|제출기관명?|수신기관|부서명?|소속기관|수신처|수신자|담당자|이메일)$/.test(cell.replace(/[\s"]/g,""))
  ))return "";
  for(const [index,line] of lines.entries()){
    const stack:string[]=[];
    for(const char of line){
      const end=brackets.get(char);
      if(end)stack.push(end);
      else if(closing.has(char)&&stack.pop()!==char)
        return `${index+1}번째 줄의 닫는 괄호 ‘${char}’가 맞지 않습니다.`;
    }
    if(stack.length)return `${index+1}번째 줄에 닫는 괄호 ‘${stack[stack.length-1]}’가 필요합니다.`;
  }
  return "";
}

export type PriorForm={id:string;file:string;title:string};
type Job={id:string;title:string;deadline:string;total:number};
export type Source="previous"|"document"|{paste:string;typed?:boolean};
type Result={rows:Recipient[];previous?:PriorForm};
type Props={
  client:TeamClient;existing:Set<string>;files:Doc[];source:Source;excluded:Set<string>;hasForm:boolean;
  close:()=>void;apply:(result:Result)=>void;
};

export function RosterPicker({client,existing,files,source,excluded,hasForm,apply,close}:Props){
  const [jobs,setJobs]=useState<Job[]>();
  const [result,show]=useState<Result>();
  const [loading,lock]=useState(false);
  const [error,fail]=useState("");
  const [keep,setKeep]=useState(true);
  const file=useRef<HTMLInputElement>(null);
  useEffect(()=>{
    let active=true;
    async function load(){
      if(source==="document")return;
      try{
        if(source==="previous"){
          const list=await request(client,"/collections");
          if(active)setJobs(list);
        }else{
          const issue=bracketError(source.paste);
          if(issue){fail(issue+" 명단을 고친 뒤 다시 붙여 넣으세요.");return;}
          const form=new FormData();
          form.set("text",source.paste);
          const rows=await request(client,"/collections/roster","POST",form);
          if(active)show({rows});
        }
      }catch(e){if(active)fail(failure(e));}
    }
    void load();
    return ()=>{active=false;};
  },[client,source]);
  async function choose(item:Job|File|Doc){
    lock(true);fail("");show(undefined);
    try{
      if("total" in item){
        const old=await request(client,"/collections/"+item.id+"/roster");
        const rows=old.names.flatMap((name:string)=>(Object.hasOwn(old.contacts,name)?old.contacts[name]:[""]).map((email:string)=>({name,email})));
        show({rows,previous:{id:item.id,title:item.title,file:old.file}});
      }else{
        const form=new FormData();
        if(item instanceof File)form.set("file",item);
        else form.set("source",item.id);
        show({rows:await request(client,"/collections/roster","POST",form)});
      }
    }catch(e){fail(failure(e));}
    finally{lock(false);}
  }
  const rows=result?.rows.filter(r=>!excluded.has(agency(r.name)))??[];
  const groups=new Map<string,Set<string>>();
  const duplicates=new Set<string>();
  for(const row of rows){
    const name=agency(row.name);
    if(existing.has(name)||groups.has(name))duplicates.add(name);
    if(!groups.has(name))groups.set(name,new Set());
    if(row.email)groups.get(name)!.add(row.email);
  }
  const typed=typeof source==="object"&&source.typed;
  const addresses=rows.filter(r=>r.email);
  const previous=result?.previous;
  function accept(original?:PriorForm){
    apply({rows:keep?rows:rows.map(({name})=>({name,email:""})),previous:original});
  }
  return <div className="panel-body roster-picker" role="region" aria-label={source==="previous"?"이전 취합에서 가져오기":"대상 기관 확인"} onKeyDown={event=>{
      if(event.key==="Escape"){event.preventDefault();event.stopPropagation();close();}
    }}>
      <button type="button" autoFocus className="secondary" onClick={close}>취합 작성으로 돌아가기</button>
      <h3>{source==="previous"?"이전 취합에서 가져오기":"대상 기관 확인"}</h3>
      {source==="previous"&&!result&&<>
        <p>{hasForm?"기관 명단만 추가하고 현재 서식은 유지합니다.":"명단만 가져오거나 이전 원본 서식까지 함께 가져올 수 있습니다."} 새 업무에는 제출본과 작성 링크가 복사되지 않습니다.</p>
        {jobs?.map(job=><button className="collection-job" key={job.id} disabled={loading} onClick={()=>void choose(job)}>
          <span><strong>{job.title}</strong><small>{job.total}곳 · 기한 {job.deadline}</small></span>
        </button>)}
        {jobs?.length===0&&<p>이전에 시작한 취합이 없습니다. 공문을 선택하거나 엑셀 명단을 붙여 넣으세요.</p>}
      </>}
      {source==="document"&&<>
        <p>공문의 ‘수신’ 또는 ‘수신처’와 표의 ‘기관명’ 열을 찾습니다. 작성 서식은 그대로 유지됩니다.</p>
        {files.map(doc=><button className="collection-job" key={doc.id} disabled={loading} onClick={()=>void choose(doc)}>
          대화 첨부 · {doc.name}</button>)}
        <input type="file" aria-label="공문·명단 HWPX 선택" ref={file} hidden accept=".hwpx" onChange={e=>{
          const selected=e.target.files?.[0];e.target.value="";if(selected)void choose(selected);
        }}/>
        <button className="secondary" disabled={loading} onClick={()=>file.current?.click()}>공문·명단 HWPX 선택</button>
      </>}
      {(loading||!error&&!result&&(source==="previous"?!jobs:typeof source==="object"))&&<p role="status">명단을 읽고 있습니다.</p>}
      {error&&<p role="alert">{error}</p>}
      {result&&<>
        {previous&&<strong>{previous.title}</strong>}
        {rows.length?<><b>대상 {groups.size}곳</b>
          {!!duplicates.size&&<small role="status">중복 기관은 한 곳으로 합칩니다 · {[...duplicates].join(", ")}</small>}
          <ul>{[...groups].map(([name,emails])=><li key={name}>{name} {!!emails.size&&<small>{[...emails].join(", ")}</small>}</li>)}</ul>
          {!!addresses.length&&<label><input type="checkbox" checked={keep} onChange={e=>setKeep(e.target.checked)}/>
            메일 주소도 저장해 작성 링크와 함께 복사</label>}
          <small>{typed?"입력한 내용을 위 명단으로 정리합니다.":"기존 명단에 추가합니다."} 시작 전에 기관명을 수정할 수 있습니다.</small>
          <button className="primary" onClick={()=>accept(previous)}>
            {typed?"확인 후 반영":previous&&!hasForm?"명단과 원본 서식 가져오기":"명단 가져오기"}</button>
          {previous&&!hasForm&&<button className="secondary" onClick={()=>accept()}>명단만 가져오기</button>}
        </>:<p role="alert">가져올 기관이 없습니다. 기관명 열을 복사해 대상 기관에 붙여 넣으세요.</p>}
        {result.rows.length>rows.length&&<small>대화에서 제외한 기관은 가져오지 않습니다.</small>}
        {previous&&<button className="collection-more" onClick={()=>show(undefined)}>다른 취합 선택</button>}
      </>}
    </div>;
}
