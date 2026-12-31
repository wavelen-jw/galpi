export type Link={doc:string;token:string;password:string;version:string}
export type Receipt={filename:string;organization:string;id:string;time:number;number:number;review:boolean};
export type SubmissionState={version:string;latest?:{hash:string;number:number;confirmed?:boolean;receipt?:Receipt}};
export type PacketFile=SubmissionState&{file:string;portable:boolean;title:string;name:string;previous:boolean;model?:string;replaced?:boolean;uploadOnly?:boolean}
export type Invitation=Omit<Link,"version">;
export type Launch={requestLeave?:()=>void;account?:string;cases?:boolean;editing:(active:boolean)=>void;trial?:boolean;guest?:boolean;manage?:boolean;invitation?:Invitation;file?:File;refs?:File[];author?:boolean;model:string;close:()=>void;
  collect:(file:File,manifest:string)=>void;editor:(file:File)=>Promise<void>;
  api:(path:string,init?:RequestInit)=>Promise<Response>};
export let host:Launch;
export function bind(value:Launch){host=value;}
export function traceNote(response?:Response){
  const id=response?.headers.get("X-Galpi-Trace")??"";
  return /^[0-9a-f]{24}$/.test(id)?" (작업번호 "+id+")":"";
}
export async function api(path:string,data?:unknown){
  const res=await host.api(path,data===undefined?{}:{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)});
  if(!res.ok)throw Object.assign(Error((res.status===429?"다른 서식을 저장하고 있습니다. 잠시 뒤 다시 시도하세요.":res.status===409?"자료가 변경되었습니다. 다시 열어 주세요.":res.status===413?"저장 한도를 확인하세요.":"이용 권한과 입력 내용을 확인하세요.")+traceNote(res)),{status:res.status,trace:traceNote(res)});
  // Responses come from the parent window. Recreate records in the SDK realm for canonical digests.
  return JSON.parse(await res.text());
}
export function fromPacket(p:PacketFile){
  return new File([p.portable?p.file:Uint8Array.from(atob(p.file),c=>c.charCodeAt(0))],p.title+(p.portable?".galpi":".hwpx"));
}
export function collect(file:string){
  const {document,...manifest}=JSON.parse(file);
  host.collect(new File([Uint8Array.from(atob(document),c=>c.charCodeAt(0))],manifest.title+".hwpx"),JSON.stringify(manifest));
}
