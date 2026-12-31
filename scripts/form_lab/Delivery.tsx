import {useEffect,useRef,useState} from "react";
import {api,host,fromPacket,type Link,type Invitation,type PacketFile} from "./member";
import {decide} from "./decide";
import {hash} from "../../web/editorBinding";

export async function edit(file:File,title:string,link:Link,send:(file:File)=>Promise<boolean>){
  const {editSubmission}=await import("./submissionEditor");
  await editSubmission(file,title,link,send);
}
const pending=new Set<string>();
export async function deliver(link:Link,file:File,title:string){
  if(pending.has(link.version))return;
  pending.add(link.version);
  try{
    if(!await decide(title+"에 제출할까요?","확인한 사본만 전달합니다. 이전 제출본은 이력에 남으며 공동편집 원본은 바뀌지 않습니다.","제출"))return;
    const sha=await hash(await file.arrayBuffer());
    const status=async():Promise<PacketFile>=>api("/receive",link);
    const current=await status();
    const changed=()=>Object.assign(Error("판본이나 제출 상태가 변경됐습니다. 현재 사본을 내려받은 뒤 링크를 다시 여세요."),{status:409});
    if(current.version!==link.version)throw changed();
    const body=new FormData();body.set("link",JSON.stringify(link));body.set("file",file);
    try{
      const res=await host.api("/submit",{method:"POST",body});
      if(!res.ok)throw Error();
      const r=await res.json();
      return "제출 완료 · "+r.number+"차"+(r.review?" · 담당자 확인 필요":"");
    }catch{
      const fresh=await status();
      if(fresh.version!==link.version){
        if(fresh.latest?.hash===sha&&fresh.latest.number>(current.latest?.number??0))return "제출 완료 · 파일 일치 확인";
        throw changed();
      }
      throw Error("제출이 확인되지 않았습니다. 파일 형식과 크기를 확인한 뒤 다시 시도하세요.");
    }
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
    <p>{data.previous?"이미 제출한 문서가 있습니다. 수정 제출하면 새 차수로 보관됩니다.":"제출 대기"} {data.replaced&&"배포 서식이 교체됐습니다. 새 서식을 사용하세요."}</p>
    <div className="delivery">
      {!data.uploadOnly&&<article><h2>웹에서 작성</h2><p>입력한 내용을 검토하고 제출하세요. 다른 사람의 작성 내용은 보이지 않습니다.</p>
        <div className="actions"><button className="primary" disabled={busy} onClick={()=>receive(source,link,title)}>바로 작성</button>
        <button className="secondary" disabled={busy} onClick={()=>edit(raw,title,link,send)}>온편집에서 열기</button></div></article>}
      <article><h2>PC 한/글 파일 제출</h2><button className="secondary" onClick={()=>{
        const a=document.createElement("a");a.href=URL.createObjectURL(raw);a.download=raw.name;a.click();setTimeout(()=>URL.revokeObjectURL(a.href),30000);
      }}>배포 서식 받기</button>
      <p><input ref={input} aria-label="제출할 HWPX" type="file" accept=".hwpx" onChange={e=>pick(e.target.files?.[0])}/></p>
      <button className="primary" disabled={!file||busy} onClick={()=>file&&send(file).catch(()=>{})}>{data.previous?"수정 제출":"파일 제출"}</button></article>
    </div>{message&&<p role="status">{message}</p>}{error&&<p role="alert">{error}</p>}
  </section>;
}
