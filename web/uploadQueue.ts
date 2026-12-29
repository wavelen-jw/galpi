// Version numbers are assigned at ingestion. Serialize equal filenames but
// allow independent files to overlap. Never sort attachments by response time.
import type {Doc} from "./chatTypes";
type Receipt={id:string;doc?:Doc;added?:boolean};
export type UploadItem = Partial<Receipt> & {file:File; error?:string; progress?:number};
export type Transfer = (file:File, progress:(percent:number)=>void) => Promise<Receipt>;

export async function uploadFiles(files:File[], send:Transfer, update:(items:UploadItem[])=>void) {
  const items:UploadItem[] = files.map(file=>({file}));
  const groups = new Map<string,number[]>();
  files.forEach((file,i)=>{
    const name = file.name.normalize();
    const group = groups.get(name) ?? [];
    group.push(i);
    groups.set(name,group);
  });
  const queue = groups.values();
  function set(i:number, state:Partial<UploadItem>) {
    items[i] = {file:files[i],...state};
    update(items.slice());
  }
  async function worker() {
    for (const group of queue) {
      for (const i of group) {
        set(i,{progress:0});
        try {
          const file = await send(files[i],progress=>set(i,{progress}));
          set(i,typeof file==="string"?{id:file}:file);
        } catch (err) {
          set(i,{error:err instanceof Error ? err.message : String(err)});
        }
      }
    }
  }
  await Promise.all(Array.from({length:Math.min(3,groups.size)},worker));
  return items;
}

// Upload completion and successful document extraction are separate events.
export function transfer(url:string, headers:Record<string,string>, limit?:number):Transfer {
  const send=(file:File,progress:(percent:number)=>void,retry:boolean):Promise<Receipt>=>new Promise<Receipt>((resolve,reject)=>{
    const req = new XMLHttpRequest();
    req.open("POST",url);
    for (const [name,value] of Object.entries(headers)) req.setRequestHeader(name,value);
    req.setRequestHeader("X-Filename",encodeURIComponent(file.name));
    req.setRequestHeader("X-Reuse-Identical","1");
    req.responseType="json";
    req.upload.onprogress=e=>{
      if (e.lengthComputable && e.total) progress(Math.floor(e.loaded*100/e.total));
    };
    req.onerror=req.onabort=()=>reject(Error("연결을 확인한 뒤 다시 시도하세요."));
    req.onload=()=>{
      if (req.status>=200 && req.status<300 && typeof req.response?.id==="string") resolve(req.response);
      else if (req.status===503 && req.response?.detail==="attachment_storage_unavailable")
        reject(Error("첨부 저장소에 연결할 수 없습니다. 잠시 후 다시 시도하세요."));
      // A busy extractor rejected the file before storing it. Only retry this
      // explicit response, never a lost connection or an uncertain write.
      else if(req.status===503&&req.response?.detail==="office_extraction_busy"){
        const seconds=Number(req.getResponseHeader("Retry-After"));
        if(retry&&Number.isFinite(seconds)&&seconds>0){
          window.setTimeout(()=>resolve(send(file,progress,false)),seconds*1000);
        }else reject(Error("다른 문서를 읽고 있습니다. 잠시 후 다시 시도하세요."));
      }
      else if (req.status===409 && req.response?.detail==="history_draft") reject(Error("온편집 임시본을 먼저 저장해 주세요."));
      else if (req.status===409 && headers["X-Version-Base"]) reject(Error("버전이 변경되었습니다. 업무공간을 다시 열고 등록해 주세요."));
      else if (req.status===413) reject(Error(limit ? "문서 처리 한도("+limit/1048576+"MiB)를 초과했습니다." : "파일 크기 제한을 초과했습니다."));
      else reject(Error("파일 형식과 내용을 확인해 주세요 ("+req.status+")."));
    };
    req.send(file);
  });
  return (file,progress)=>send(file,progress,true);
}
