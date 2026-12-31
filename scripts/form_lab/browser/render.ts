import {inspectCopy} from "./pageReview";
import {singleLines,wmfLayers} from "./metafile";
// Runs inside the dedicated form worker. The owner of the worker controls its lifetime.
import {inspectTrials} from "../../../galpi/onedit/form_check.mjs";
import {inspectPage} from "../../../galpi/onedit/layout_preview.mjs";

type DocumentHandle = {free():void};
type Open = (bytes:Uint8Array)=>DocumentHandle;
let renderer:{js:string;wasm:string;ready:Promise<void>}|undefined;
let open:Open|undefined;
export let upgradeHwp:(bytes:Uint8Array)=>string;
type Scratch=DocumentHandle&{
  createBlankDocument():void;
  insertPicture(section:number,paragraph:number,at:number,path:string,data:Uint8Array,
    w:number,h:number,width:number,height:number,extension:string,description:string,x:number,y:number):unknown;
  renderPageSvg(page:number):string;
};
let empty:(()=>Scratch)|undefined;

// The editor converts print JPEGs to PNG before the browser sees them.
// Isolate one bounded image in a disposable document. Never render user XML here.
function picture(data:Uint8Array,width:number,height:number,format:string){
  if(!empty)throw Error("editor_weekly_runtime");
  const doc=empty();
  try{
    doc.createBlankDocument();
    doc.insertPicture(0,0,0,"[]",data,7200,7200,width,height,format,"",0,0);
    return doc.renderPageSvg(0);
  }finally{doc.free();}
}

export function printJpeg(data:Uint8Array,width:number,height:number){
  const encoded=picture(data,width,height,"jpg").match(/data:image\/png;base64,([A-Za-z0-9+/=]+)/)?.[1];
  if(!encoded)throw Error("editor_template");
  return new Blob([Uint8Array.from(atob(encoded),c=>c.charCodeAt(0))],{type:"image/png"});
}

// The engine supplies an embedded image. Never pass the page markup or a URL to the host.
export function metafile(data:Uint8Array,format:string){
  const match=picture(format==="emf"?singleLines(data):data,960,960,format).match(/data:image\/(svg\+xml|png);base64,([A-Za-z0-9+/=]+)/);
  if(!match||match[2].length>16*1024**2)throw Error("editor_template");
  const bytes=Uint8Array.from(atob(match[2]),c=>c.charCodeAt(0));
  if(match[1]==="png")return bytes;
  const decoded=new TextDecoder().decode(bytes);
  const svg=format==="wmf"?wmfLayers(data,decoded):decoded;
  const root=svg.match(/^<svg\s[^>]*>/)?.[0];
  const box=root?.match(/viewBox="([^"]+)"/)?.[1].trim().split(/[ ,]+/).map(Number);
  if(!root||!box||box.length!==4||!box.every(Number.isFinite)||box[2]<=0||box[3]<=0)
    throw Error("editor_template");
  const scale=Math.min(3,2400/Math.max(box[2],box[3]),Math.sqrt(3_900_000/(box[2]*box[3])));
  const width=Math.round(box[2]*scale),height=Math.round(box[3]*scale);
  if(!width||!height)throw Error("editor_template");
  const tag=root.replace(/\s(?:width|height)="[^"]*"/g,"").slice(0,-1);
  return new Blob([tag,' width="'+width+'" height="'+height+'">',svg.slice(root.length)],{type:"image/svg+xml"});
}

function base64(data:Uint8Array):string {
  if("toBase64" in data && typeof data.toBase64==="function")return data.toBase64();
  // Encode bounded blocks with no padding except at the very end.
  const block=3*8192;
  let result="";
  for(let i=0;i<data.length;i+=block)
    result+=btoa(String.fromCharCode(...data.subarray(i,i+block)));
  return result;
}

function pinned(url:string,pattern:RegExp){
  const asset=new URL(url);
  const match=pattern.exec(asset.pathname);
  if(!match || asset.origin!==location.origin || !/^https?:$/.test(asset.protocol) ||
     asset.username || asset.password || asset.search || asset.hash)throw Error("editor_weekly_runtime");
  return match[1];
}

async function load(js:string,wasm:string){
  // The host supplies a fixed pair of hash-named assets, never document-provided URLs.
  pinned(js,/\/([a-f0-9]{64})-rhwp\.js$/);
  const hash=pinned(wasm,/\/([a-f0-9]{64})-rhwp_bg\.wasm$/);
  const digest=Uint8Array.from(hash.match(/../g)!,part=>parseInt(part,16));
  const [engine,module]=await Promise.all([
    import(/* @vite-ignore */ js),
    WebAssembly.compileStreaming(fetch(wasm,{
      mode:"same-origin",credentials:"omit",redirect:"error",integrity:"sha256-"+base64(digest)
    }))
  ]);
  engine.initSync({module});
  upgradeHwp=bytes=>{
    const doc=engine.HwpDocument.openExternalDocument(bytes,"hwp");
    try{
      const result=doc.exportHwpx();
      if(!result.length||result.length>30*1024**2)throw Error("editor_size");
      return base64(result);
    }finally{doc.free();}
  };
  empty=()=>engine.HwpDocument.createEmpty();
  open=bytes=>engine.HwpDocument.openExternalDocument(bytes,"hwpx");
}

export async function initRenderer(engineURL:string,wasmURL:string):Promise<void>{
  if(!renderer)renderer={js:engineURL,wasm:wasmURL,ready:load(engineURL,wasmURL)};
  if(renderer.js!==engineURL || renderer.wasm!==wasmURL)throw Error("editor_changed");
  return renderer.ready;
}

export function previewPage(data:Uint8Array,positions:unknown[],page:number,pictureBounds:boolean,review=false){
  if(!open)throw Error("editor_weekly_runtime");
  if(!Number.isInteger(page) || page<0)throw Error("editor_input");
  const doc=open(data);
  try{
    const preview=inspectPage(doc,positions,page,{includeEmpty:true,pictureBounds,base64});
    if(review){
      try{
        const report=inspectCopy(JSON.parse((doc as DocumentHandle&{getPageRenderTree:(page:number,detail:boolean)=>string}).getPageRenderTree(page,true)));
        return {...preview,review:report};
      }catch{ /* Retain the preview even if the renderer cannot supply comparison bounds. */ }
    }
    return {...preview,review:undefined};
  }finally{
    doc.free();
  }
}

// Reading on demand avoids a second, simultaneous copy of every HWPX file
// already in the worker's memory filesystem.
type TrialInput = Uint8Array|null;
export async function checkTrials(cases:unknown[],files:TrialInput[]|((index:number)=>TrialInput)){
  if(!open)throw Error("editor_weekly_runtime");
  if(cases.length!==3 || (Array.isArray(files) && files.length!==cases.length))throw Error("editor_input");
  return inspectTrials(cases,{
    read:typeof files==="function"?files:(i:number)=>files[i],open,base64,
    digest:crypto.subtle
      ?async (data:Uint8Array<ArrayBuffer>)=>base64(new Uint8Array(await crypto.subtle.digest("SHA-256",data)))
      :undefined
  });
}

// Only the last page can contain the final appended picture. Match the
// paragraph index as well as the page boundary before accepting a move.
type Box = {x:number;y:number;w:number;h:number};
type RenderNode = {type:string;bbox?:Box;pi?:number;children?:RenderNode[]};
export function measureAppendix(data:{toJs:()=>Uint8Array},expected:number){
  if(!open)return -1;
  const doc=open(data.toJs()) as DocumentHandle & {pageCount():number;getPageRenderTree(page:number,full:boolean):string};
  try{
    const count=doc.pageCount();
    if(!count || (expected>=0 && count<2))return -1;
    const tree:RenderNode=JSON.parse(doc.getPageRenderTree(count-1,true));
    const page=tree.bbox;
    if(!page)return -1;
    let found=-1;
    function visit(n:RenderNode,bounds:Box){
      if(["Header","Footer","PageBg","Cell","Table"].includes(n.type))return;
      const b=n.bbox;
      if(n.type==="Image" && b && b.w>0 && b.h>0 && n.pi!==undefined &&
         b.x>=bounds.x-1 && b.x+b.w<=bounds.x+bounds.w+1 && b.y>=bounds.y-1){
        const clipped=b.y+b.h>bounds.y+bounds.h+1;
        if(expected<0 ? clipped : n.pi===expected && !clipped)found=n.pi;
      }
      n.children?.forEach(child=>visit(child,bounds));
    }
    visit(tree,page);
    return found;
  }finally{doc.free();}
}
