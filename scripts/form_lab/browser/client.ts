export type Packet={blocks:{label:string;kind:string}[];guide:string;reference:string;start:number;stop:number;whole?:boolean;failed?:boolean};
export type Opened={packet?:Packet;preview?:string;applied?:boolean;pictures?:{recommended:boolean;safe:boolean;label:string;count:number;kept:boolean}[];choices?:string[];handle:string;frontOnly?:boolean;converted?:number;reduced?:number;singleFace?:boolean;unconvertedVectors?:number};
type Job={resolve:(result:string)=>void;reject:(error:Error)=>void};
type Result={image?:Blob;port?:MessagePort;id:number;progress?:string;value?:string;failure?:string};
const stopped="이 기기에서 서식 처리를 마칠 수 없습니다. 파일을 다시 선택하세요.";
const abort=()=>new DOMException("처리를 취소했습니다.","AbortError");

// SVG is decoded only as an image. No markup insertion, scripts or external resources.
async function rasterize(svg:Blob,port:MessagePort){
  const image=new Image();
  const url=URL.createObjectURL(svg);
  let pixels:Uint8Array|null=null;
  try{
    image.src=url;
    await image.decode();
    const w=image.naturalWidth,h=image.naturalHeight;
    if(!w||!h||w*h>4_000_000||Math.max(w,h)>4096)return;
    const canvas=new OffscreenCanvas(w,h);
    const ctx=canvas.getContext("2d");
    if(!ctx)return;
    ctx.drawImage(image,0,0);
    const png=await canvas.convertToBlob();
    pixels=new Uint8Array(await png.arrayBuffer());
  }catch{ /* Leave the original available for local PNG replacement. */ }
  finally{
    URL.revokeObjectURL(url);
    port.postMessage(pixels,pixels?[pixels.buffer]:[]);
    port.close();
  }
}

// One owner, one document, no HTTP fallback. Closing drops the entire worker heap.
export class LocalForms {
  private original?:File;
  private jobs=new Map<number,Job>();
  private sequence=0;
  private worker?:Worker;
  private handle="";
  constructor(private progress:(message:string)=>void,private fatal?:(message:string)=>void){}

  async open(file:File,bounds?:number[],example=false):Promise<Opened>{
    if(this.sequence||!file.size||file.size>30*1024**2)throw Error("editor_size");
    this.progress("이 기기에서 서식 분석을 준비하고 있습니다.");
    this.startWorker();
    if(example){
      const encoded=await this.call("example",file);
      file=new File([Uint8Array.from(atob(encoded),c=>c.charCodeAt(0))],file.name);
    }
    const header=new Uint8Array(await file.slice(0,8).arrayBuffer());
    if(header.join()==="208,207,17,224,161,177,26,225"){
      this.progress("온편집으로 이 PC에서 HWPX 사본을 만드는 중입니다.");
      const encoded=await this.call("upgrade",file);
      if(!encoded)throw Error("lab_hwp");
      file=new File([Uint8Array.from(atob(encoded),c=>c.charCodeAt(0))],file.name.replace(/\.hwpx?$/i,".hwpx"));
    }
    this.original=file;
    if(bounds){
      const reply=JSON.parse(await this.call("reply-open",file,null,bounds));
      if(reply.detail)throw Error(reply.detail);
      this.handle=reply.handle;
      return reply;
    }
    return this.selectPictures();
  }

  get inputFile(){return this.original;}

  async packetCopy(file:File,packet:Packet){
    const answer=JSON.parse(await this.call("packet-copy",file,null,[packet.start,packet.stop]));
    if(!answer.file)throw Error("분리한 서식의 그림이나 구역을 원본과 안전하게 합칠 수 없습니다. 제출용 사본을 이용하세요.");
    return String(answer.file);
  }

  async openShared(file:File){
    if(this.sequence||!file.size||file.size>44*1024**2)throw Error("공유 파일은 44MB까지 열 수 있습니다.");
    this.startWorker();
    const reply=JSON.parse(await this.call("import",file));
    if(!reply.handle)throw Error("공유 서식을 확인할 수 없습니다. 제작자가 저장한 .galpi 파일을 선택하세요.");
    this.handle=reply.handle;
    return reply as {handle:string;name:string;press:boolean;mapping:import("../../../web/layoutProposal").LayoutMap;file:string};
  }
  async recipient(){
    const reply=JSON.parse(await this.call("recipient",JSON.stringify({handle:this.handle})));
    if(!reply.mapping)throw Error(reply.detail||"editor_template_positions");
    return reply as {mapping:import("../../../web/layoutProposal").LayoutMap;press:boolean;review:string[]};
  }
  async fields(mapping:import("../../../web/layoutProposal").LayoutMap){
    if(mapping.handle!==this.handle)throw Error("editor_template_gone");
    const {handle,through,flattenField}=mapping;
    const scan=JSON.parse(await this.call("template-scan",JSON.stringify({handle,through,flattenField})));
    if(!scan.items)throw Error(scan.detail||"editor_template_positions");
    return scan.items as import("../../../web/layoutProposal").Position[];
  }
  async reference(file:File){
    if(!this.handle||file.size>10*1024**2)throw Error("editor_size");
    const reply=JSON.parse(await this.call("extract",file));
    if(!reply.text?.trim())throw Error("editor_template");
    return reply as {text:string;truncated?:boolean};
  }
  private startWorker(){
    const worker=this.worker=new Worker(new URL("./worker.ts",import.meta.url),{type:"module",name:"form-lab"});
    worker.onerror=event=>{event.preventDefault();this.fail(stopped);};
    worker.onmessageerror=()=>this.fail(stopped);
    worker.onmessage=({data}:{data:Result})=>{
      if(data.image&&data.port){void rasterize(data.image,data.port);return;}
      if(data.failure){this.fail(data.failure);return;}
      const job=this.jobs.get(data.id);
      if(!job)return;
      if(data.progress!==undefined){this.progress(data.progress);return;}
      job.resolve(data.value!);
    };
  }

  // Keep at most four pages in this workbench. Only identical immutable File objects share work.
  private previews:{file:File;page:number;until:number;task:Promise<string>}[]=[];
  async preview(file:File,page:number,signal:AbortSignal){
    if(!this.worker)this.startWorker();
    if(signal.aborted)throw abort();
    this.previews=this.previews.filter(p=>p.until>Date.now());
    let pending=this.previews.find(p=>p.file===file&&p.page===page);
    if(!pending){
      const task=this.call("copy-preview",file,null,[page]);
      pending={file,page,until:Date.now()+30000,task};
      this.previews=[pending,...this.previews.slice(0,3)];
      const remove=()=>{this.previews=this.previews.filter(p=>p.task!==task);};
      task.then(data=>{if(data==="{}"||data.length>2000000)remove();},remove);
    }
    const value=await pending.task;
    if(signal.aborted)throw abort();
    return JSON.parse(value) as import("./pageReview").Preview;
  }

  async selectPictures(keep?:number[]):Promise<Opened>{
    if(!this.original)throw abort();
    const reply=JSON.parse(await this.call("open",this.original,null,keep));
    if(reply.detail)throw Error(reply.detail);
    this.handle=reply.handle;
    return reply;
  }

  previewPicture(index:number,large:boolean){
    return this.call("picture",JSON.stringify({index,large}));
  }

  async replace(name:string,file:Blob):Promise<Opened>{
    if(file.size>16*1024**2)throw Error("PNG 파일은 16MiB 이하로 선택하세요.");
    const png=await new Promise<string>((resolve,reject)=>{
      const reader=new FileReader();
      reader.onerror=()=>reject(Error("PNG를 읽지 못했습니다."));
      reader.onload=()=>resolve(String(reader.result).split(",")[1]);
      reader.readAsDataURL(file);
    });
    const reply=JSON.parse(await this.call("replace",JSON.stringify({handle:this.handle,name,png})));
    if(reply.detail)throw Error(reply.detail);
    this.handle=reply.handle;
    return reply;
  }

  private fail(reason:string){
    const active=!!this.handle;
    this.close(Error(reason));
    if(active)this.fatal?.(reason);
  }

  close(error:Error=abort()){
    this.previews=[];
    this.worker?.terminate();
    this.worker=undefined;
    this.original=undefined;
    this.handle="";
    for(const job of this.jobs.values())job.reject(error);
    this.jobs.clear();
  }

  private call(op:string,body:string|File,signal?:AbortSignal|null,keep?:number[]){
    return new Promise<string>((resolve,reject)=>{
      const worker=this.worker;
      if(!worker||signal?.aborted)return reject(abort());
      if(this.jobs.size>=6)return reject(Error("서식 처리 대기 중입니다. 진행 중인 작업이 끝난 후 다시 시도하세요."));
      const id=++this.sequence;
      const timer=setTimeout(()=>this.fail("처리 시간이 길어 작업을 종료했습니다. 서식 범위나 용량을 줄여 다시 여세요."),90000);
      const done=()=>{
        clearTimeout(timer);
        this.jobs.delete(id);
        signal?.removeEventListener("abort",cancel);
        if(!this.jobs.size)this.progress("");
      };
      const cancel=()=>{done();reject(abort());};
      this.jobs.set(id,{resolve:result=>{done();resolve(result);},reject:err=>{done();reject(err);}});
      signal?.addEventListener("abort",cancel,{once:true});
      try{worker.postMessage({id,op,body,keep});}
      catch{done();reject(Error(stopped));}
    });
  }

  request:typeof fetch=async(input,init)=>{
    const op=typeof input==="string"?input.split("/").pop():"";
    if(!op||!["template-front","template-scan","template-suggest","template-preview","template-check","texts","fill","export"].includes(op)
       ||init?.method!=="POST"||typeof init.body!=="string"||!this.handle||
       new Headers(init.headers).get("X-Source")!==this.handle)throw Error("editor_template_gone");
    const value=await this.call(op,init.body,init.signal);
    // Only small error responses carry a status. Avoid parsing multi-MB previews twice.
    const status=Number(/^\{"status":\s*(\d{3})\b/.exec(value)?.[1]??200);
    return new Response(value,{status,headers:{"Content-Type":"application/json","Cache-Control":"no-store"}});
  };
}
