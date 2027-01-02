import {ServiceLabel} from "./ui";
import {useEffect,useState} from "react";
import {FormAgent} from "./FormAgent";
type Job={title:string;expires:number;id:string;targets:{doc:string;token?:string;name:string;number:number}[]};
type State={jobs:Job[];policy:{minutes:number;people:number;mib:number;model:string}};
export async function exercise(action:string,data:object={}){
  const r=await fetch("/work/guest/forms/trial/"+action,{method:"POST",redirect:"error",
    headers:data instanceof FormData?{}:{"Content-Type":"application/json"},body:data instanceof FormData?data:JSON.stringify(data)});
  if(!r.ok)throw Error("체험이 종료되었거나 이용할 수 없습니다. 기한과 허용 범위를 확인해 주세요.");
  return r.json();
}
export default function FormExercise({code}:{code?:string}){
  const [info,set]=useState<State>(),[message,say]=useState(""),[busy,lock]=useState(false);
  const [editing,edit]=useState(false),[manage,show]=useState(false);
  const [file,pick]=useState<File>(),[title,name]=useState(""),[names,write]=useState("");
  const [id,reset]=useState(()=>crypto.randomUUID());
  const [doc,token]=code?.split(".")??[];
  useEffect(()=>{void exercise("list").then(set,e=>say(e.message));},[]);
  const policy=info?.policy;
  async function change(op:string,data:object){
    if(busy)return;
    lock(true);say("");
    try{
      const result=await exercise(op,data);
      if(op==="download"){
        const el=document.createElement("a");
        el.href=URL.createObjectURL(new Blob([Uint8Array.from(atob(result.file),c=>c.charCodeAt(0))]));
        el.download="체험 제출본.hwpx";el.click();setTimeout(()=>URL.revokeObjectURL(el.href),30000);
      }else set(result);
      if(op==="create"){reset(crypto.randomUUID());pick(undefined);name("");write("");}
    }catch(e){say((e as Error).message);}finally{lock(false);}
  }
  function create(){
    if(!file||!policy)return;
    const unique=[...new Set(names.split(/[\n,]+/).map(n=>n.trim()).filter(Boolean))];
    if(!unique.length||unique.length>policy.people||file.size>policy.mib*1024**2)return say("인원과 파일 크기 한도를 확인하세요.");
    if(!confirm(title+" · "+unique.join(", ")+" 대상 임시 요청을 만들까요? 파일이 서버에 전송됩니다. 메일은 발송하지 않습니다."))return;
    const form=new FormData();form.set("file",file);form.set("link",JSON.stringify({request:id,title,names:unique}));
    void change("create",form);
  }
  return <main className="exercise">
    <a href="/"><ServiceLabel/></a><h1>{code?"제출자 실습":"문서 취합 · 서식 채우기 체험"}</h1>
    {message&&<p role="alert">{message}</p>}
    {policy&&<><p>가상 자료만 사용하세요. 체험 요청은 {policy.minutes}분 후 삭제됩니다. 최대 {policy.people}명 · 파일당 {policy.mib}MiB</p>
      {code?<button className="primary" onClick={()=>edit(true)}>제출 화면 열기</button>:<>
      <button className="primary" onClick={()=>{show(false);edit(true);}}>서식 채우기</button>
      <button className="secondary" onClick={()=>{show(true);edit(true);}}>서식 관리</button>
      <section><h2>임시 취합 요청 만들기</h2>
        <label>취합명<input value={title} onChange={e=>name(e.target.value)} maxLength={120}/></label>
        <label>원본 HWPX<input key={id} type="file" aria-label="원본 HWPX" accept=".hwpx" onChange={e=>pick(e.target.files?.[0])}/>{file?.name}</label>
        <label>대상 이름 (한 줄에 한 곳)<textarea value={names} onChange={e=>write(e.target.value)}/></label>
        <button className="primary" disabled={!title.trim()||!file||!names.trim()||busy} onClick={create}>임시 요청 만들기</button></section>
      <button className="secondary" onClick={()=>change("list",{})}>현황 새로고침</button>
      {info.jobs.map(job=><section key={job.id}><h2>{job.title}</h2>
        <p>만료 {new Date(job.expires*1000).toLocaleString("ko-KR",{timeZone:"Asia/Seoul"})}</p>
        {job.targets.map(t=><div key={t.doc}>{t.name} · {t.number?"제출 "+t.number+"차":"미제출"}
          {t.token&&<><button className="secondary" onClick={()=>navigator.clipboard.writeText(location.origin+"/#practice="+t.doc+"."+t.token).then(()=>say("개인 제출 링크 복사됨"))}>링크 복사</button>
          <button className="secondary" onClick={()=>confirm("이 링크를 회수할까요?")&&change("revoke",{job:job.id,target:t.doc})}>회수</button></>}
          {!!t.number&&<button className="secondary" onClick={()=>change("download",{job:job.id,target:t.doc})}>제출본 받기</button>}</div>)}
        <button className="secondary" onClick={()=>confirm("이 임시 요청과 제출본을 삭제할까요?")&&change("delete",{job:job.id})}>임시 요청 삭제</button>
      </section>)}</>}
      {editing&&<FormAgent initial={{account:"",guest:true,trial:true,manage,invitation:doc?{doc,token,password:""}:undefined}}
        client={{apiRoot:"",headers:{}}} model={policy.model} close={()=>edit(false)}
        collect={file=>{pick(file);edit(false);}} editor={async()=>{throw Error();}}/>}</>}
  </main>;
}
