// The sandboxed Node worker and the browser worker run the same layout checks.
const utf8=new TextEncoder();
const normalize=s=>s.replace(/\s+/gu,"").replace(/(\d)[년월일]/gu,"$1.");
const outside=(r,b)=>r.x<b.x-1 || r.y<b.y-1 || r.x+r.w>b.x+b.w+1 || r.y+r.h>b.y+b.h+1;

function inspect(doc,trial,probes,expectedImages,bodyId,base64){
  const {issues}=trial;
  const warn=(kind,message,id,page,notice=false)=>{
    if(issues.length<16 && !issues.some(i=>i.kind===kind && i.id===id && i.page===page))
      issues.push({kind,message,id,page,...(notice?{notice}: {})});
  };
  trial.count=doc.pageCount();
  if(!trial.count)throw Error("empty");
  const image=utf8.encode(doc.renderPageSvg(0));
  if(image.length<=6*1024*1024)trial.svg=base64(image);
  else warn("review","첫 쪽 그림이 커서 미리보기를 생략했습니다. 온편집에서 확인하세요.");
  // Bound all previews together. Inspect text on up to twelve pages
  // without forcing a second model call or rendering a whole long file.
  trial.more=[];
  let remaining=6*1024*1024-image.length;
  for(let i=1;i<Math.min(trial.count,3)&&remaining>0;i++){
    const page=utf8.encode(doc.renderPageSvg(i));
    if(page.length>remaining)break;
    remaining-=page.length;
    trial.more.push(base64(page));
  }
  const pages=[],floating=[];
  let visibleImages=0;
  let text="";
  for(let i=0;i<Math.min(trial.count,12);i++){
    const tree=JSON.parse(doc.getPageRenderTree(i,true));
    const runs=[],edges=[];
    let pictureArea=0,bodyTable=false;
    const inspectObjects=(node,cell,peripheral=false)=>{
      peripheral ||= node.type==="Header" || node.type==="Footer" || node.type==="PageBg";
      const b=node.bbox;
      if(!peripheral && node.type==="Table" && b?.w>0 && b?.h>0 && !outside(b,tree.bbox))bodyTable=true;
      if(node.type==="Image" && b?.w>0 && b?.h>0){
        visibleImages++;
        if(!peripheral && !outside(b,tree.bbox))pictureArea=Math.max(pictureArea,b.w*b.h/(tree.bbox.w*tree.bbox.h));
      }
      if(b && (node.type==="Image" || node.type==="Table") &&
         (outside(b,tree.bbox) || (cell && outside(b,cell)))){
        if(node.type==="Image"){
          warn("picture","그림이 쪽이나 표 칸을 벗어납니다. 원본과 비교해 그림 크기를 확인하세요.",undefined,i+1);
          const byPage=trial.pictureBounds??={};
          const boxes=byPage[i]??=[];
          // Never report a complete match for a truncated list.
          if(boxes.length<=64)boxes.push([b,cell??tree.bbox].flatMap(r=>[r.x,r.y,r.w,r.h]));
        }
        else warn("table","표가 쪽이나 상위 칸을 벗어납니다. 열 너비를 줄이거나 긴 본문을 표 밖에 연결하세요.",bodyId,i+1);
      }
      for(const child of node.children??[])inspectObjects(child,node.type==="Cell"?b:cell,peripheral);
    };
    inspectObjects(tree);
    // Inspect the actual visible body tree. Headers and automatic page
    // numbers should neither hide a blank body nor break a split paragraph.
    const visit=(node,cell)=>{
      const b=node.bbox;
      if(node.type==="Cell")cell=b;
      if(node.type==="TextRun" && node.text){
        const value=normalize(node.text);
        if(value){
          runs.push({...b,cell,start:text.length,end:text.length+value.length});
          text+=value;
        }
      }
      // The renderer reports the stroke box, including its thickness.
      if(node.type==="Line" && b.w>8 && b.w>8*b.h)edges.push({x:b.x,y:b.y+b.h/2,w:b.w});
      for(const child of node.children??[])visit(child,cell);
    };
    for(const child of tree.children??[]){
      if(child.type==="Body")visit(child);
      // Anchored tables can be siblings of Body. Inspect their actual cells
      // without interrupting paragraph matches across consecutive pages.
      if(["Table","Rect","TextBox","Group"].includes(child.type))floating.push(()=>visit(child));
    }
    pages.push({runs,edges,bounds:tree.bbox,pictureArea,bodyTable});
    trial.checked++;
  }
  for(const inspectTable of floating){
    text+="\n"; // keep matches inside a single independent table
    inspectTable();
  }
  for(const [i,page] of pages.entries()){
    if(!page.runs.length){
      // A small logo or a footer strip alone is still a page to review.
      if(page.pictureArea>=0.03)warn("illustration","본문 글자 없이 그림이 있는 쪽입니다. 그림과 쪽 구성을 확인하세요.",undefined,i+1,true);
      else if(page.pictureArea>0)warn("smallPicture","작은 그림만 보입니다. 로고가 별도 쪽으로 밀렸는지 확인하세요.",undefined,i+1);
      else if(page.bodyTable)warn("tableOnly","글자가 없는 표가 있는 쪽입니다. 빈 양식으로 남길지 확인하세요.",undefined,i+1,true);
      else warn("blank","본문 글자나 큰 그림이 감지되지 않았습니다. 빈 쪽인지 확인하세요.",undefined,i+1);
    }
  }
  trial.images=visibleImages;
  if(trial.checked===trial.count && expectedImages>visibleImages)
    warn("picture","원본보다 표시된 그림 수가 적습니다. 원본과 비교해 로고와 표 안의 그림을 확인하세요.");
  if(trial.checked<trial.count)warn("review","앞 12쪽만 검사했습니다. 뒤쪽은 온편집에서 확인하세요.",undefined,undefined,true);
  // A paragraph can move, split onto the next page or acquire a new XML
  // index after filling. Match the probes, never the old paragraph number.
  text=text.replace(/(\d)[년월일]/gu,"$1."); // A digit and its date unit may come from different runs.
  const spans=[];
  for(const [id,value] of probes){
    const key=normalize(value),start=text.indexOf(key);
    if(start<0){
      if(trial.checked===trial.count)warn("missing","시험 문구가 화면에 모두 보이지 않습니다. 연결과 줄바꿈을 확인하세요.",id);
    }else{
      spans.push({id,start,end:start+key.length});
      if(text.indexOf(key,start+key.length)>=0)
        warn("review","시험 문구가 반복됩니다. 전체 원고와 개별 항목이 중복 연결됐는지 확인하세요.",id);
    }
  }
  if(!spans.length)warn("review","시험 문구의 표시 위치를 확인할 수 없습니다. 연결을 검토하세요.");
  for(const [i,{runs,edges,bounds}] of pages.entries()){
    // Compare only nearby runs. Cap work even for heavily overlaid drawings.
    let budget=200000;
    runs.sort((a,b)=>a.y-b.y);
    for(const r of runs){
      r.id=spans.find(s=>s.start<r.end && s.end>r.start)?.id;
      if(!r.id)continue;
      if(outside(r,bounds) || (r.cell && outside(r,r.cell)))
        warn("overflow","시험 문구가 셀 또는 쪽 경계를 벗어납니다. 위치와 크기를 확인하세요.",r.id,i+1);
      for(const line of edges){
        if(--budget<0)break;
        if(line.y>r.y+1 && line.y<r.y+r.h-1 && line.x<r.x+r.w-2 && line.x+line.w>r.x+2){
          warn("overlap","표의 가로선과 시험 문구가 겹칩니다. 칸 너비와 줄 수를 확인하세요.",r.id,i+1);
          break;
        }
      }
    }
    for(let j=0;j<runs.length && budget>0;j++){
      const a=runs[j];
      for(let k=j+1;k<runs.length && runs[k].y<a.y+a.h;k++){
        if(--budget<0)break;
        const b=runs[k],id=a.id??b.id;
        if(id && a.x<b.x+b.w-2 && b.x<a.x+a.w-2 && a.y+a.h-b.y>Math.min(a.h,b.h)*0.35)
          warn("overlap","시험 문구와 다른 글자가 겹칩니다. 문단 배치를 확인하세요.",id,i+1);
      }
    }
    if(budget<=0)warn("review","배치가 복잡해 겹침 검사를 마치지 못했습니다.",undefined,i+1);
  }
}

// Read and release copies sequentially. A fields-only form can produce two
// identical files. Only reuse a completed inspection with identical probes.
export async function inspectTrials(cases,{read,open,digest,base64}){
  const inspected=new Map(),results=[];
  for(const [i,{name,probes,issues,images,body}] of cases.entries()){
    const trial={name,issues:[...issues],checked:0,count:0,svg:""};
    results.push(trial);
    let doc;
    try{
      const data=read(i);
      if(!data)continue;
      const key=digest?JSON.stringify([await digest(data),probes,issues,images,body]):i;
      if(inspected.has(key)){
        results[i]={...inspected.get(key),name};
        continue;
      }
      doc=open(data);
      inspect(doc,trial,probes,images,body,base64);
      inspected.set(key,trial);
    }catch{
      // Never expose the renderer exception or the source file's private text.
      trial.issues.push({kind:"review",message:"온편집에서 전체 배치를 확인할 수 없습니다. 문서 범위를 줄여 다시 시험하세요."});
    }finally{
      doc?.free();
    }
  }
  return results;
}

// The existing server copies only this module and its verified engine into
// each private job directory. Never resolve Node dependencies in the browser.
async function run(){
  const {existsSync,readFileSync,writeFileSync}=process.getBuiltinModule("node:fs");
  const {createHash}=process.getBuiltinModule("node:crypto");
  const engine="./engine.mjs";
  const {HwpDocument,initSync}=await import(/* @vite-ignore */ engine);
  initSync({module:readFileSync("engine.wasm")});
  const cases=JSON.parse(readFileSync("cases.json","utf8"));
  const results=await inspectTrials(cases,{
    read:i=>existsSync(i+".hwpx")?readFileSync(i+".hwpx"):null,
    open:data=>HwpDocument.openExternalDocument(data,"hwpx"),
    digest:data=>createHash("sha256").update(data).digest("hex"),
    base64:bytes=>Buffer.from(bytes.buffer,bytes.byteOffset,bytes.byteLength).toString("base64")
  });
  writeFileSync("result.json",JSON.stringify(results));
}

if(import.meta.env?.SSR!==false && typeof process!=="undefined" && process.argv?.[1] && import.meta.url.startsWith("file:")
   && process.getBuiltinModule("node:url").pathToFileURL(process.argv[1]).href===import.meta.url)run();
