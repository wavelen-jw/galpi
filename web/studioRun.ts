import type {Chat} from "./chatTypes";
import {checkResponse, type HostAccess} from "./onedit";
import type {TrialAnswer} from "./SkillTrial";
import {postTurn, readReply, responseNotice} from "./turnStream";

export async function getStudioData<T>({apiRoot,headers}:HostAccess,path:string):Promise<T> {
  const response=await checkResponse(await fetch(apiRoot+path,{headers,cache:"no-store",redirect:"error"}));
  return response.json();
}

export async function studioRun(auth:HostAccess, model:string, workspace:string,
    text:string, files:string[], writing:object, cancel:AbortSignal, connector?:string):Promise<TrialAnswer> {
  const {apiRoot,headers}=auth;
  const stream=await postTurn(apiRoot+"/skill-studio/run",headers,{
    approve:true,auto_tools:true,use_attached:true,model,workspace,text,files,connector,onedit:{mode:"compose",writing}
  },{preview:false,common:true});
  return readIsolatedReply(auth,stream,cancel);
}

export async function readIsolatedReply(auth:HostAccess, stream:Awaited<ReturnType<typeof postTurn>>,
    cancel:AbortSignal):Promise<TrialAnswer> {
  const {apiRoot,headers}=auth;
  // Wait for admission before cancelling, even if Stop was pressed while the
  // request was in flight. Abandoning the reader alone leaves a job running.
  const chat=stream.headers.get("X-Galpi-Chat");
  const action=(id:string,verb:string)=>fetch(apiRoot+"/runs/"+encodeURIComponent(id)+"/"+verb,
    {method:"POST",headers}).catch(()=>{});
  const done=await readReply(stream.body,{
    start:id=>{
      const stop=()=>void action(id,"stop");
      if(cancel.aborted)stop();
      else cancel.addEventListener("abort",stop,{once:true});
    },
    text:()=>{},progress:()=>{},
  });
  void action(done.turn,"seen");
  if(cancel.aborted || done.status==="cancelled")throw Error("실행을 중지했습니다.");
  if(!chat || done.status!=="completed")throw Error(responseNotice(done.error??""));
  const data=await getStudioData<Chat>(auth,"/chats/"+encodeURIComponent(chat));
  const turn=data.turns.find(t=>t.id===done.turn && t.status==="completed");
  if(!turn?.answer)throw Error("완료된 답변을 불러오지 못했습니다.");
  return {turn,chat};
}
