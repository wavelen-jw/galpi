import {OneditHostClient,openApprovalDigest,type Binding} from "onedit-ai-host-sdk";
import {hash,requireSame} from "../../web/editorBinding";
import {exportBoundDocument} from "../../web/editorSave";
import {releaseHandle} from "../../web/checkpoint";
import {api,host as container,type Link} from "./member";
import {decide} from "./decide";
type Plan={editorOrigin:string;ticket:string;sessionId:string;sessionProof:string;
  permissions:Parameters<typeof OneditHostClient.connect>[2]["permissions"];
  file:Parameters<typeof openApprovalDigest>[3];expiresAt:number;operationId:string};
type Grant=Pick<Plan,"sessionId"|"sessionProof">;
const host=(action:string,data:object)=>api("/editor/"+action,data);

export async function editSubmission(input:File,title:string,link:Link,send:(f:File)=>Promise<boolean>){
  const dialog=document.createElement("dialog");
  dialog.className="lab-submission";dialog.setAttribute("aria-label","제출 문서 편집");
  dialog.innerHTML=`<header><button class="secondary">← 돌아가기</button><b></b>
    <span role="status"></span><button class="secondary" disabled>HWPX 저장</button>
    <button class="primary" disabled>작성본 제출하기</button></header>
    <iframe title="제출용 웹 편집기" referrerpolicy="no-referrer" style="visibility:hidden" inert></iframe>`;
  const [back,save,submit]=Array.from(dialog.querySelectorAll("button"));
  const status=dialog.querySelector("span")!,frame=dialog.querySelector("iframe")!;
  dialog.querySelector("b")!.textContent=title;
  let client:OneditHostClient|undefined,grant:Grant|undefined,opened:Binding|undefined,busy=false;
  let blocked=false;
  const originalUrl=location.href;
  function alive(){return dialog.open&&location.href===originalUrl;}
  function close(){
    window.removeEventListener("pagehide",close);
    client?.close();
    if(grant)void host("close",grant).catch(()=>{});
    dialog.close();dialog.remove();container.editing(false);
  }
  async function leave(){
    if(!busy&&(!opened||await decide("편집을 끝낼까요?","제출하지 않은 편집 내용은 사라집니다. 필요한 경우 HWPX를 먼저 저장하세요.","돌아가기")))close();
  }
  back.onclick=leave;
  dialog.oncancel=e=>{e.preventDefault();void leave();};
  window.addEventListener("pagehide",close);
  document.body.append(dialog);dialog.showModal();container.editing(true);
  status.textContent="편집기를 여는 중…";
  async function perform(deliver:boolean){
    if(!alive()||busy||!client||!opened)return;
    busy=true;
    const editor=client;
    submit.disabled=save.disabled=back.disabled=frame.inert=true;
    status.textContent="현재 편집본 확인 중…";
    try{
      const sync=()=>editor.request("getState",{});
      const result=await exportBoundDocument(editor,opened,"snapshot",sync,
        ref=>releaseHandle(editor,ref.binding,ref.exportId));
      try{
        requireSame(result.binding,(await sync()).binding);
        if(!alive())return;
        const file=new File([result.bytes],"작성본.hwpx",{type:"application/hwp+zip"});
        if(!deliver){
          const a=document.createElement("a");
          a.href=URL.createObjectURL(file);a.download=file.name;a.click();
          setTimeout(()=>URL.revokeObjectURL(a.href),30000);
          status.textContent="사본을 내려받았습니다. 제출하려면 ‘작성본 제출하기’를 누르세요.";
          return;
        }
        status.textContent="제출 확인 중…";
        const receipt=await send(file);
        if(!receipt){status.textContent="제출을 취소했습니다. 계속 수정할 수 있습니다.";return;}
        if(alive()){close();}
      }finally{
        if(alive())await releaseHandle(editor,result.binding,result.exportId);
      }
    }catch(e){
      if(deliver&&[409,410].includes((e as {status?:number})?.status??0))blocked=true;
      const text=e instanceof Error?e.message:"";
      status.textContent=/[가-힣]/.test(text)?text:"편집본을 확인하지 못했습니다. 입력을 마치고 다시 시도하세요. 제출 상태는 제출 대기에서 확인할 수 있습니다.";
    }finally{
      busy=false;
      save.disabled=back.disabled=frame.inert=false;
      submit.disabled=blocked;
    }
  }
  save.onclick=()=>perform(false);
  submit.onclick=()=>perform(true);
  try{
    const bytes=await input.arrayBuffer();
    const plan:Plan=await host("start",{size:bytes.byteLength,sha256:await hash(bytes),
      link});
    grant={sessionId:plan.sessionId,sessionProof:plan.sessionProof};
    if(!alive()){close();return;}
    await new Promise<void>((resolve,reject)=>{
      const finish=(err?:Error)=>{
        clearTimeout(timer);window.removeEventListener("message",ready);
        err?reject(err):resolve();
      };
      const timer=setTimeout(()=>finish(Error("load")),45000);
      function ready(e:MessageEvent){
        if(e.origin!==plan.editorOrigin||e.source!==frame.contentWindow||!alive())return;
        if(e.data?.type==="galpi-pending"&&plan.ticket){
          frame.contentWindow!.postMessage({type:"galpi-admit",ticket:plan.ticket},plan.editorOrigin);
          plan.ticket="";
        }else if(e.data?.type==="galpi-ready")finish();
        else if(e.data?.type==="galpi-denied")finish(Error("denied"));
      }
      window.addEventListener("message",ready);
      frame.src=plan.editorOrigin+"/galpi-connect";
    });
    if(!alive())return;
    const connection=await OneditHostClient.connect(frame,plan.editorOrigin,
      {...grant,permissions:plan.permissions,checkedOpen:true});
    client=connection.client;
    if(!alive()){client.close();return;}
    const {binding}=await client.request("getState",{});
    const digest=await openApprovalDigest(plan.sessionId,plan.operationId,binding,plan.file,plan.expiresAt);
    const approval=await host("approve",{...grant,binding,digest});
    await client.request("openDocument",{...plan.file,bytes,approval},{binding,operationId:plan.operationId});
    const current=(await client.request("getState",{})).binding;
    requireSame(current,{...current,...plan.file.destination});
    opened=current;
    frame.style.visibility='visible';frame.inert=false;
    submit.disabled=save.disabled=false;
    status.textContent="수정 후 바로 제출할 수 있습니다.";
    frame.focus();
  }catch{
    client?.close();
    if(grant){void host("close",grant).catch(()=>{});grant=undefined;}
    status.textContent="편집기를 열지 못했습니다. 제출 화면에서 최신 서식을 확인하거나 PC에서 작성한 파일을 올리세요.";
  }
}
