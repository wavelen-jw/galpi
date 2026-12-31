import {useEffect,useRef,useState} from "react";
import {traceNote,api,host,fromPacket,type Link,type Invitation,type PacketFile,type SubmissionState,type Receipt} from "./member";
import {clearSubmissionDraft} from "./submissionDraft";
import {decide} from "./decide";
import {hash} from "../../web/editorBinding";

export async function edit(file:File,title:string,link:Link,send:(file:File)=>Promise<boolean>){
  const {editSubmission}=await import("./submissionEditor");
  await editSubmission(file,title,link,send);
}
function receiptText(r:Receipt,title:string){
  const job=title.endsWith(" · "+r.organization)?title.slice(0,-r.organization.length-3):title;
  const time=new Date(r.time*1000).toLocaleString("ko-KR",{timeZone:"Asia/Seoul",hourCycle:"h23"});
  return "제출 완료 · "+r.number+"차"+(r.review?" · 담당자 확인 필요":"")+
    "\n취합명　"+job+"\n제출 기관·담당자　"+r.organization+
    "\n접수 시각　"+time+"\n파일명　"+r.filename+"\n접수번호　"+r.id;
}
export function ReceiptNote({text}:{text:string}){
  return <span style={{display:"flex",gap:16,flexWrap:"wrap",alignItems:"center",justifyContent:"space-between",
    whiteSpace:"pre-line",overflowWrap:"anywhere",textAlign:"left",borderRadius:12,padding:"12px 16px",
    background:"#eaf7f3",color:"#155c4b",margin:"10px 0"}}>
    <span role="status">{text}</span>{" "}
    <button type="button" className="secondary" onClick={()=>{
      const a=document.createElement("a");
      a.href=URL.createObjectURL(new Blob(["\ufeff",text],{type:"text/plain;charset=utf-8"}));
      a.download="제출 확인증.txt";a.click();setTimeout(()=>URL.revokeObjectURL(a.href),30000);
    }}>제출 확인증 저장</button>
  </span>;
}

// Retain only an attempt identifier for an uncertain acknowledgement, never bytes or credentials.
const attempts=new Map<string,string>();
const pending=new Set<string>();
export async function deliver(link:Link,file:File,title:string){
  if(pending.has(link.version))return;
  pending.add(link.version);
  try{
    const bodyText=file.name+"\n"+(host.trial?"수정 제출하면 이전 체험 사본은 교체됩니다.":
      "확인한 사본만 전달합니다. 이전 제출본은 이력에 남으며 공동편집 원본은 바뀌지 않습니다.");
    if(!await decide(title+"에 제출할까요?",bodyText,"제출"))return;
    const sha=await hash(await file.arrayBuffer());
    const key=link.version+"."+sha;
    const attempt=attempts.get(key)??crypto.randomUUID().replaceAll("-","");
    if(attempts.size>=8&&!attempts.has(key))attempts.delete(attempts.keys().next().value!);
    attempts.set(key,attempt);
    const proof={...link,attempt};
    let response:Response|undefined;
    const status=async():Promise<SubmissionState>=>{
      try{return await api("/status",proof);}
      catch(e){
        const {status:code,trace=""}=e as {status?:number;trace?:string};
        if(code===410||code===423)throw Object.assign(Error("링크가 회수되었거나 취합이 마감됐습니다. 작성본을 보관하고 담당자에게 접수 여부를 확인하세요."+trace),{status:code});
        if(code===401||code===403)throw Object.assign(Error("제출 권한을 확인할 수 없습니다. 현재 사본을 보관하고 계정과 입장 암호를 확인하세요."+trace),{status:code});
        if(code)throw e;
        throw Error("서버 접수 상태를 확인하지 못했습니다. 연결을 확인하고 같은 사본으로 다시 시도하세요. 전송 전에 먼저 접수 여부를 확인합니다."+traceNote(response));
      }
    };
    const verified=(state:SubmissionState)=>{
      if(state.latest?.confirmed&&state.latest.hash===sha&&state.latest.receipt)return state.latest.receipt;
      if(state.version!==link.version)throw Object.assign(Error("판본이나 제출 상태가 변경됐습니다. 현재 사본을 내려받은 뒤 링크를 다시 여세요."),{status:409});
    };
    const done=async(r:Receipt)=>{
      attempts.delete(key);
      const notice=await clearSubmissionDraft(link);
      return receiptText(r,title)+(notice?"\n"+notice:"");
    };
    const old=verified(await status());
    if(old)return await done(old);
    const body=new FormData();body.set("link",JSON.stringify(proof));body.set("file",file);
    try{
      response=await host.api("/submit",{method:"POST",body});
      if(response.ok){
        const result=await response.json();
        if(result.receipt)return await done(result.receipt);
      }
    }catch{/* Reconcile once through a read, never replay the upload automatically. */}
    const receipt=verified(await status());
    if(receipt)return await done(receipt);
    if(response?.status===429)throw Error("다른 제출 문서를 처리하고 있습니다. 잠시 후 같은 사본으로 다시 시도하세요. 먼저 접수 여부를 확인합니다."+traceNote(response));
    if(response?.status===413||response?.status===422)throw Error("파일 용량과 HWPX 형식을 확인해 주세요. 제출되지 않았습니다."+traceNote(response));
    throw Error("제출이 확인되지 않았습니다. 같은 사본으로 다시 시도하면 먼저 접수 여부를 확인합니다."+traceNote(response));
  }finally{pending.delete(link.version);}
}
export function Delivery({auth,receive}:{auth:Invitation;receive:(file:File,link:Link,label:string)=>void}){
  const [data,set]=useState<PacketFile>(),[error,fail]=useState(""),[busy,wait]=useState(false);
  const [message,note]=useState(""),[file,pick]=useState<File>();
  const input=useRef<HTMLInputElement>(null);
  async function load(){
    try{
      const result=await api("/receive",auth);
      set(result);host.invitation={...auth,version:result.version} as Link;if(host.guest)host.model=result.model||"";
    }catch{fail("작성 링크, 암호와 제출 기한을 확인해 주세요.");}
  }
  useEffect(()=>{void load();},[]);
  if(!data)return <p role="status">{error||"서식과 제출 상태를 확인하는 중…"}</p>;
  const link={...auth,version:data.version},title=data.title+" · "+data.name;
  const source=fromPacket(data);
  const receipt=message||(data.latest?.receipt?receiptText(data.latest.receipt,title):"");
  const raw=data.portable?new File([Uint8Array.from(atob(JSON.parse(data.file).document),c=>c.charCodeAt(0))],"배포 서식.hwpx"):source;
  async function send(value:File){
    wait(true);fail("");
    try{
      const receipt=await deliver(link,value,title);
      if(!receipt)return false;
      note(receipt);pick(undefined);if(input.current)input.current.value="";
      await load();return true;
    }catch(e){fail((e as Error).message);throw e;}finally{wait(false);}
  }
  return <section className="intro"><h1>{title}</h1>
    <p>{data.previous?"이미 제출한 문서가 있습니다. 다시 제출하면 새 차수로 접수됩니다.":"제출 대기"} {data.replaced&&"배포 서식이 교체됐습니다. 새 서식을 사용하세요."}</p>
    <div className="delivery">
      {!data.uploadOnly&&<article><h2>웹에서 작성</h2><p>입력한 내용을 검토하고 제출하세요. 공용 PC에서는 이 기기에 초안을 보관하지 마세요.</p>
        <div className="actions"><button className="primary" disabled={busy} onClick={()=>receive(source,link,title)}>바로 작성</button>
        <button className="secondary" disabled={busy} onClick={()=>edit(raw,title,link,send)}>온편집에서 열기</button></div></article>}
      <article><h2>PC 한/글 파일 제출</h2><button className="secondary" onClick={()=>{
        const a=document.createElement("a");a.href=URL.createObjectURL(raw);a.download=raw.name;a.click();setTimeout(()=>URL.revokeObjectURL(a.href),30000);
      }}>배포 서식 받기</button>
      <p><input disabled={busy} ref={input} aria-label="제출할 HWPX" type="file" accept=".hwpx" onChange={e=>pick(e.target.files?.[0])}/></p>
      <button className="primary" disabled={!file||busy} onClick={()=>file&&send(file).catch(()=>{})}>{data.previous?"수정 제출":"파일 제출"}</button></article>
    </div>{file&&receipt&&<strong>이전 제출 내역 · 새로 선택한 파일의 접수는 아직 확인되지 않았습니다.</strong>}{receipt&&<ReceiptNote text={receipt}/>}{error&&<p role="alert">{error}</p>}
  </section>;
}
