import {upgradeHwp,measureAppendix,checkTrials,initRenderer,previewPage,printJpeg,metafile} from "./render";

import {samePictureBounds} from "../../../web/layoutProposal";

declare const __FORM_RUNTIME__:{stamp:string;js:string;wasm:string};
type RequestItem={keep?:number[];id:number;op:string;body:File|string};
type Python={
  FS:{readFile:(name:string)=>Uint8Array;analyzePath:(name:string)=>{exists:boolean}};
  unpackArchive:(data:ArrayBuffer,format:string,options:{extractDir:string})=>void;
  runPython:(src:string)=>void;
  runPythonAsync:(src:string)=>Promise<string>;
  globals:{set:(name:string,value:unknown)=>void;get:(name:string)=> ((...args:unknown[])=>string)&{destroy:()=>void}};
};

const assets=__FORM_RUNTIME__;
const base=new URL("../local/"+assets.stamp+"/",location.href).href;
const send=(data:object)=>self.postMessage(data);
const report=(id:number,progress:string)=>send({id,progress});
const decoder=new TextDecoder();
let python:Python;
let received:File|undefined;
let dispatch:ReturnType<Python["globals"]["get"]>;
let clearJob:typeof dispatch;

// Decode locally with the same browser JPEG codec that displays the original.
async function jpeg(data:Uint8Array,width:number,height:number,printColor:boolean){
  const source=printColor?printJpeg(data,width,height):new Blob([data.slice()],{type:"image/jpeg"});
  const bitmap=await createImageBitmap(source,{colorSpaceConversion:"none"});
  try{
    if(bitmap.width!==width||bitmap.height!==height)return null;
    const canvas=new OffscreenCanvas(width,height);
    const ctx=canvas.getContext("2d");
    if(!ctx)return null;
    ctx.drawImage(bitmap,0,0);
    return new Uint8Array(ctx.getImageData(0,0,width,height).data.buffer);
  }finally{bitmap.close();}
}

async function artwork(data:Uint8Array,format:string,w?:number,h?:number,limit?:number){
  if(w&&h&&(format==="jpeg"||format==="png")){
    const scale=limit?Math.min(1,limit/Math.max(w,h)):Math.min(2048/Math.max(w,h),Math.sqrt(3_900_000/(w*h)));
    const width=Math.max(1,Math.round(w*scale)),height=Math.max(1,Math.round(h*scale));
    const bitmap=await createImageBitmap(new Blob([data.slice()],{type:"image/"+format}),
      {resizeWidth:width,resizeHeight:height,resizeQuality:"high"});
    try{
      const canvas=new OffscreenCanvas(width,height);
      const ctx=canvas.getContext("2d");
      if(!ctx)return null;
      ctx.drawImage(bitmap,0,0);
      return new Uint8Array(await (await canvas.convertToBlob()).arrayBuffer());
    }finally{bitmap.close();}
  }
  const image=metafile(data,format);
  if(image instanceof Uint8Array)return image;
  // Desktop Chrome decodes SVG in an HTMLImageElement, outside the worker.
  const {port1,port2}=new MessageChannel();
  try{
    return await new Promise<Uint8Array|null>(resolve=>{
      const timer=setTimeout(()=>resolve(null),12000);
      port1.onmessage=e=>{clearTimeout(timer);resolve(e.data);};
      self.postMessage({image,port:port2},{transfer:[port2]});
    });
  }finally{port1.close();}
}

async function prepare(id:number){
  report(id,"문서 처리 도구를 불러오고 있습니다.");
  const [{loadPyodide},code]=await Promise.all([
    import(/* @vite-ignore */ base+"pyodide.mjs"),
    fetch(base+"forms.zip",{mode:"same-origin",redirect:"error",credentials:"omit"}).then(response=>{
      if(!response.ok)throw Error("forms");
      return response.arrayBuffer();
    }),
    initRenderer(base+assets.js,base+assets.wasm)
  ]);
  // Package resolution stays on the same, pinned path even if a wheel is missing.
  report(id,"한글 문서 분석 환경을 준비하고 있습니다.");
  const runtime:Python=await loadPyodide({indexURL:base,packageBaseUrl:base,packages:["lxml","pillow"],
    stdout:()=>{},stderr:()=>{},jsglobals:Object.create(null)});
  runtime.unpackArchive(code,"zip",{extractDir:"/lab"});
  runtime.runPython("import sys\nsys.path.insert(0, '/lab')\nfrom scripts.form_lab.local_document import open_source, packet_copy, dispatch, clear_job, prime, convert_artwork, preview_picture, import_form, extract, example_source");
  runtime.globals.set("decode_jpeg",jpeg);
  runtime.globals.set("decode_artwork",artwork);
  runtime.globals.set("measure_appendix",measureAppendix);
  runtime.runPython("from scripts.form_lab import local_document\nlocal_document.measure_appendix = measure_appendix");
  dispatch=runtime.globals.get("dispatch");
  clearJob=runtime.globals.get("clear_job");
  python=runtime;
}

async function run({id,op,body,keep}:RequestItem){
  if(op==="upgrade"&&body instanceof File){
    try{
      await initRenderer(base+assets.js,base+assets.wasm);
      return upgradeHwp(new Uint8Array(await body.arrayBuffer()));
    }catch{return "";}
  }
  if(op==="example"&&body instanceof File){
    if(!python)await prepare(id);
    report(id,"예시 서식을 열고 있습니다.");
    const fn=python.globals.get("example_source");
    try{return fn(new Uint8Array(await body.arrayBuffer()),body.name.replace(/\.hwpx$/i,""));}
    finally{fn.destroy();}
  }
  if(op==="copy-preview"&&body instanceof File){
    try{
      await initRenderer(base+assets.js,base+assets.wasm);
      const {svg,count,review}=previewPage(new Uint8Array(await body.arrayBuffer()),[],keep?.[0]??0,false,true);
      return JSON.stringify({svg,count,review});
    }catch{return "{}";}
  }
  if((op==="import"||op==="extract")&&body instanceof File){
    if(!python)await prepare(id);
    report(id,op==="import"?"공유 서식과 입력 위치를 확인하고 있습니다.":"참고자료에서 글자를 읽고 있습니다.");
    const fn=python.globals.get(op==="import"?"import_form":"extract");
    try{return fn(new Uint8Array(await body.arrayBuffer()));}
    finally{fn.destroy();}
  }
  if(op==="packet-copy"&&body instanceof File&&received&&keep){
    const fn=python.globals.get("packet_copy");
    try{return fn(new Uint8Array(await received.arrayBuffer()),new Uint8Array(await body.arrayBuffer()),...keep);}
    finally{fn.destroy();}
  }
  if(op==="reply-open"&&body instanceof File)received=body;
  if((op==="open"||op==="reply-open")&&body instanceof File){
    if(!python)await prepare(id);
    report(id,"선택한 서식의 표와 그림을 확인합니다.");
    const result=python.globals.get("open_source")(new Uint8Array(await body.arrayBuffer()),JSON.stringify(op==="reply-open"?{bounds:keep}:keep??null));
    const opened=JSON.parse(result);
    if(opened.handle){
      report(id,"이 기기에서 벡터 그림과 대형 이미지를 확인합니다.");
      python.globals.set("opened_json",result);
      return python.runPythonAsync("await convert_artwork(opened_json, decode_artwork, await prime(decode_jpeg))");
    }
    return result;
  }
  if(typeof body!=="string")throw Error("request");
  if(op==="picture"){
    try{
      const {index,large}=JSON.parse(body);
      python.globals.set("picture_index",index);
      python.globals.set("picture_large",large);
      return await python.runPythonAsync("await preview_picture(picture_index, picture_large, decode_artwork, decode_jpeg)");
    }catch{return "";}
  }
  report(id,op==="recipient"?"제목과 표에서 작성할 칸을 찾고 있습니다.":op==="template-check"?"이 기기에서 시험 사본 3종을 검사합니다.":op==="fill"?
    "이 기기에서 사본을 만듭니다.":"이 기기에서 문서 위치를 확인합니다.");
  const result=dispatch(op,body);
  if(op!=="template-check"&&op!=="template-preview")return result;
  const {root,review,resized}=JSON.parse(result);
  if(!root)return result;
  const read=(file:string)=>python.FS.readFile(root+"/"+file);
  const json=(file:string)=>JSON.parse(decoder.decode(read(file)));
  try{
    if(op==="template-preview"){
      const {page,pictureBounds}=JSON.parse(body);
      return JSON.stringify({...previewPage(read("input.hwpx"),json("positions.json"),page,pictureBounds===true),resized});
    }
    const trials=await checkTrials(json("cases.json"),(i:number)=>
      python.FS.analyzePath(root+"/"+i+".hwpx").exists?read(i+".hwpx"):null);
    if(review?.appendedPictures){
      const manual=JSON.parse(body).mapping.labAppendPage===true;
      for(const [i,trial] of trials.entries())for(const issue of trial.issues){
        if(!manual && !review.movedPictures?.includes(i))continue;
        if(issue.kind==="smallPicture" && issue.page===trial.count && trial.count>1){
          issue.notice=true;
          issue.message=manual?"새 쪽 시작을 선택해 마지막 쪽에 작은 그림이 있습니다. 선택한 그림인지 확인하세요.":"잘리는 그림을 다음 쪽으로 옮겼습니다. 그림을 확인하세요.";
        }
      }
    }
    // Only inspect an original page when a rendered trial crossed an image
    // boundary. Keep the warning on any mismatch, missing tree or truncation.
    const page=0;
    if(trials.some(t=>t.pictureBounds?.[page]?.length)){
      try{
        const {handle,sha256,through,flattenField}=JSON.parse(body).mapping;
        const preview=JSON.parse(dispatch("template-preview",JSON.stringify({handle,sha256,through,flattenField,page})));
        if(preview.root){
          const input=python.FS.readFile(preview.root+"/input.hwpx");
          const original=previewPage(input,[],page,true);
          const bounds=(original as typeof original & {pictureBounds?: number[][]}).pictureBounds;
          if(bounds && bounds.length<64)for(const t of trials){
            const boxes=t.pictureBounds?.[page];
            if(!boxes || boxes.some(([x,y,w,h]:number[])=>x<0||y<0||x+w>original.width||y+h>original.height)
                || !samePictureBounds(boxes,bounds))continue;
            for(const issue of t.issues)if(issue.kind==="picture" && issue.page===page+1){
              issue.notice=true;
              issue.message="그림이 원본과 같은 위치에서 같은 경계를 넘습니다. 그림의 잘림과 표시 상태를 대조하세요.";
            }
          }
        }
      }catch{ /* Failure to compare is not evidence of a match. */ }
    }
    return JSON.stringify({trials,review});
  }catch{
    // An unsupported page can still be mapped from the position list.
    const detail=op==="template-preview"?
      "이 쪽의 미리보기를 열 수 없습니다. 전체 목록에서 위치를 선택하세요.":
      "시험 사본 검사를 마치지 못했습니다. 사용 범위를 줄여 다시 검사하세요.";
    return JSON.stringify({status:422,detail});
  }finally{
    clearJob();
  }
}

// The memory filesystem belongs to this worker only. Never interleave two render workspaces.
let jobs=Promise.resolve();
self.onmessage=({data}:MessageEvent<RequestItem>)=>{
  jobs=jobs.then(async()=>{
    try{send({id:data.id,value:await run(data)});}
    catch{
      send({id:data.id,failure:!python?
        "서식 도구를 불러오지 못했습니다. 새로고침 후에도 오류가 계속되면 관리자에게 서식 실행 파일 점검을 요청하세요.":
        "이 기기에서 작업을 계속할 수 없습니다. 원본은 변경되지 않았습니다."});
    }
  });
};
