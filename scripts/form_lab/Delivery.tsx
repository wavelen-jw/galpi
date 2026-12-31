import {useEffect,useRef,useState} from "react";
import {traceNote,api,host,fromPacket,submissionDecision,submissionJournal,recoverReceipt,submissionStatus,
  type Link,type Invitation,type PacketFile,type Receipt} from "./member";
import {draftScope} from "./draftVault";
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
  return <section className="form-receipt" aria-label="접수 내역">
    <span role="status">{text}</span>
    <div><button type="button" className="secondary" onClick={()=>{
      const a=document.createElement("a");
      a.href=URL.createObjectURL(new Blob(["\ufeff",text],{type:"text/plain;charset=utf-8"}));
      a.download="제출 확인증.txt";a.click();setTimeout(()=>URL.revokeObjectURL(a.href),30000);
    }}>제출 확인증 저장</button>
      <small>접수 내역 · TXT</small>
    </div>
  </section>;
}

// Retain only an attempt identifier for an uncertain acknowledgement, never bytes or credentials.
const scope=(link:Link)=>draftScope(link,host.account||"",!!host.trial);
const pending=new Set<string>();
export async function deliver(link:Link,file:File,title:string){
  if(pending.has(link.version))return;
  pending.add(link.version);
  try{
    const bodyText=file.name+"\n"+(host.trial?"수정 제출하면 이전 체험 사본은 교체됩니다.":
      "확인한 사본만 전달합니다. 이전 제출본은 이력에 남으며 공동편집 원본은 바뀌지 않습니다.");
    if(!await decide(title+"에 제출할까요?",bodyText,"제출"))return;
    const sha=await hash(await file.arrayBuffer());
    const journal=submissionJournal(await scope(link));
    const previous=journal.read();
    const attempt=previous?.version===link.version?previous.attempt:crypto.randomUUID().replaceAll("-","");
    const proof={...link,attempt};
    const done=async(r:Receipt)=>{
      journal.forget(attempt);
      const notice=await clearSubmissionDraft(link);
      return receiptText(r,title)+(notice?"\n"+notice:"");
    };
    const first=submissionDecision(await submissionStatus(proof),link.version,sha);
    if(first.receipt)return await done(first.receipt);
    if(first.repeat&&!await decide("같은 파일을 다시 제출할까요?",
      "같은 내용의 파일이 이미 접수됐습니다. 접수를 확인하려면 취소하세요. 다시 제출하면 차수가 추가됩니다.","새 차수로 제출"))return;
    const body=new FormData();body.set("link",JSON.stringify(proof));body.set("file",file);
    journal.remember(link.version,attempt);
    let response:Response|undefined;
    try{
      response=await host.api("/submit",{method:"POST",body});
      if(response.ok){
        const result=await response.json();
        if(result.receipt)return await done(result.receipt);
      }
    }catch{/* Reconcile once through a read, never replay the upload automatically. */}
    const {receipt}=submissionDecision(await submissionStatus(proof,response),link.version,sha);
    if(receipt)return await done(receipt);
    if(response?.status===429)throw Error("다른 제출 문서를 처리하고 있습니다. 잠시 후 같은 사본으로 다시 시도하세요. 먼저 접수 여부를 확인합니다."+traceNote(response));
    if(response?.status===413||response?.status===422)throw Error("파일 용량과 HWPX 형식을 확인해 주세요. 제출되지 않았습니다."+traceNote(response));
    throw Error("제출이 확인되지 않았습니다. 같은 사본으로 다시 시도하면 먼저 접수 여부를 확인합니다."+traceNote(response));
  }finally{pending.delete(link.version);}
}
export function Delivery({auth,receive}:{auth:Invitation;receive:(file:File,link:Link,label:string)=>void}){
  const [data,set]=useState<PacketFile>(),[error,fail]=useState(""),[busy,wait]=useState(false);
  const [message,note]=useState(""),[file,pick]=useState<File>();
  const [recovered,markRecovered]=useState(false);
  const input=useRef<HTMLInputElement>(null);
  const loading=useRef(false);
  function clearFile(){
    pick(undefined);
    if(input.current)input.current.value="";
  }
  async function load(){
    if(loading.current)return;
    loading.current=true;wait(true);fail("");
    try{
      const result:PacketFile=await api("/receive",auth);
      const current={...auth,version:result.version};
      const prior=await recoverReceipt(current,await scope(current));
      // A correction can be selected before a lost acknowledgement is recovered.
      const selected=input.current?.files?.[0];
      if(prior&&selected&&selected.size<=30*1024*1024&&result.latest?.receipt?.id===prior.id){
        const digest=await selected.arrayBuffer().then(hash).catch(()=>null);
        if(digest===result.latest.hash&&selected===input.current?.files?.[0])clearFile();
      }
      markRecovered(!!prior);
      note(prior?receiptText(prior,result.title):"");
      set(result);host.invitation=current;if(host.guest)host.model=result.model||"";
    }catch(e){
      const code=(e as {status?:number}).status;
      if(code&&[401,403,404,410,423].includes(code)){
        set(undefined);note("");markRecovered(false);
        fail("작성 링크가 만료되었거나 권한이 변경됐습니다. 암호와 제출 기한을 확인해 주세요.");
      }else fail("접수 상태를 확인하지 못했습니다. 연결을 확인한 뒤 다시 확인하세요.");
    }finally{loading.current=false;wait(false);}
  }
  useEffect(()=>{void load();},[]);
  useEffect(()=>{
    if(!error||busy)return;
    const retry=()=>void load();
    window.addEventListener("online",retry);
    return ()=>window.removeEventListener("online",retry);
  },[error,busy]);
  const retry=error&&<div className="delivery-error" role="alert">{error}{" "}<button disabled={busy} className="secondary"
    onClick={load}>접수 상태 다시 확인</button></div>;
  if(!data)return retry||<p role="status">서식과 제출 상태를 확인하는 중…</p>;
  const link={...auth,version:data.version},title=data.title+" · "+data.name;
  const source=fromPacket(data);
  const receipt=message||(data.latest?.receipt?receiptText(data.latest.receipt,title):"");
  const raw=data.portable?new File([Uint8Array.from(atob(JSON.parse(data.file).document),c=>c.charCodeAt(0))],"배포 서식.hwpx"):source;
  async function send(value:File){
    wait(true);fail("");markRecovered(false);
    try{
      const receipt=await deliver(link,value,title);
      if(!receipt)return false;
      note(receipt);clearFile();
      await load();return true;
    }catch(e){
      const code=(e as {status?:number}).status;
      if(code&&[401,403,404,410,423].includes(code)){set(undefined);note("");}
      fail((e as Error).message);throw e;
    }finally{wait(false);}
  }
  const accepted=!!receipt||data.previous;
  return <section className="intro delivery-page"><h1>{title}</h1>
    {recovered&&<strong role="status">이전 제출의 접수를 확인했습니다.</strong>}
    {receipt&&<ReceiptNote text={receipt}/>}
    {accepted?<p>{!receipt&&"이미 제출한 문서가 있습니다. "}
      {host.trial?"수정 제출하면 이전 체험 사본이 교체됩니다.":"정정하려면 수정한 문서를 다시 제출하세요. 새 차수로 접수됩니다."}</p>:
      <p><b>제출 대기</b> · {data.uploadOnly?"작성한 HWPX 파일을 제출하세요.":"웹에서 작성하거나 PC에서 작성한 파일을 제출하세요."}</p>}
    {data.replaced&&<p className="warn">배포 서식이 교체됐습니다. 새 서식을 사용하세요.</p>}
    <div className="delivery">
      {!data.uploadOnly&&<article><h2>웹에서 작성</h2>
        <p>‘바로 작성’에서 항목을 채우고 미리보기를 확인한 뒤 ‘이 사본 제출’을 누르세요.</p>
        <small>문서에 직접 입력하려면 온편집을 이용하세요. 공용 PC에서는 이 기기에 초안을 보관하지 마세요.</small>
        <div className="actions"><button className="primary" disabled={busy} onClick={()=>receive(source,link,title)}>바로 작성</button>
        <button className="secondary" disabled={busy} onClick={()=>edit(raw,title,link,send)}>온편집에서 열기</button></div></article>}
      <article><h2>PC 한/글 파일 제출</h2>
        <p>배포 서식을 내려받아 작성한 뒤, 아래에서 작성본을 선택하세요.</p>
        <button className="secondary" onClick={()=>{
          const a=document.createElement("a");a.href=URL.createObjectURL(raw);a.download=raw.name;a.click();setTimeout(()=>URL.revokeObjectURL(a.href),30000);
        }}>배포 서식 받기</button>
        <div className="actions">
          <button type="button" className="secondary" disabled={busy} onClick={()=>input.current?.click()}>{file?"파일 변경":"작성본 선택"}</button>
          <input hidden disabled={busy} ref={input} aria-label="제출할 HWPX" type="file" accept=".hwpx" onChange={e=>{pick(e.target.files?.[0]);markRecovered(false);}}/>
          <button className="primary" disabled={!file||busy} onClick={()=>file&&send(file).catch(()=>{})}>{data.previous?"수정 제출":"파일 제출"}</button>
        </div>
        {file&&<small role="status">{file.name}{!busy&&!error&&" · 아직 제출되지 않았습니다."}</small>}
      </article>
    </div>
    {busy&&<p role="status">접수 상태를 확인하고 있습니다.</p>}
    {retry}
  </section>;
}
