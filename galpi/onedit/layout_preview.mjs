// The caller owns the document and releases it even when a page is invalid.
export function inspectPage(doc,items,page,{includeEmpty,pictureBounds,base64}){
  const count = doc.pageCount();
  if (!(page >= 0 && page < count)) throw Error("page");
  const {width,height} = JSON.parse(doc.getPageInfo(page));
  const positions = new Map(items.map(
    ([address,id,text])=>[JSON.stringify(address), {id,text}]));
  const lines = [];
  const anchors=new Set();
  for (const run of JSON.parse(doc.getPageTextLayout(page)).runs) {
    const {secIdx, parentParaIdx, paraIdx, cellPath, x,y,w,h,text} = run;
    if (parentParaIdx != null && !cellPath?.length) continue;
    const path = (cellPath??[]).map(c=>[c.controlIndex,c.cellIndex,c.cellParaIndex]);
    const pos = positions.get(JSON.stringify([secIdx,parentParaIdx??paraIdx,...path]));
    if (pos && includeEmpty)anchors.add(pos.id);
    if (!pos || (includeEmpty&&!pos.text.trim()) || !(w>0 && h>0) || x<0 || y<0 || x>=width || y>=height) continue;
    // An address match is required even when two cells contain identical text.
    if (text ? !pos.text.includes(text) : pos.text) continue;
    const line = lines.at(-1);
    if (line?.id===pos.id && Math.abs(line.y-y)<Math.min(line.h,h)*0.5 &&
        x>=line.x-1 && x<=line.x+line.w+3) {
      line.w = Math.max(line.w, x+w-line.x);
      line.h = Math.max(line.y+line.h,y+h)-Math.min(line.y,y);
      line.y = Math.min(line.y,y);
    } else lines.push({id:pos.id,x,y,w:Math.min(w,width-x),h:Math.min(h,height-y)});
  }
  // Empty paragraphs have no glyph run. Ask the editor for the exact caret,
  // never interpolate between adjoining tables or borrow another page.
  if(includeEmpty){
    // A cursor may snap to a neighbour in a hidden row or split table.
    // Accept only a reverse hit on the same section and complete cell path.
    function verified(rect){
      try{
        const hit=JSON.parse(doc.hitTest(page,rect.x+rect.w/2,rect.y+rect.h/2));
        if(hit.cursorRect?.pageIndex!==page)return false;
        const path=(hit.cellPath??[]).map(c=>[c.controlIndex,c.cellIndex,c.cellParaIndex]);
        const key=JSON.stringify([hit.sectionIndex,hit.parentParaIndex??hit.paragraphIndex,...path]);
        return positions.get(key)?.id===rect.id;
      }catch{return false;}
    }
    const blanks=[];
    // Prioritize zero-width runs actually seen on the requested page, then
    // nearby addresses. A long appendix must not exhaust the budget on page 1.
    const entries=[...positions.entries()];
    const first=entries.findIndex(([,pos])=>anchors.has(pos.id));
    const distance=([,pos],i)=>anchors.has(pos.id)?-1:Math.abs(i-first);
    const candidates=entries.map((entry,i)=>({entry,rank:distance(entry,i)}))
      .filter(({entry})=>!entry[1].text.trim()).sort((a,b)=>a.rank-b.rank).slice(0,512);
    for(const {entry:[address,{id}]} of candidates){
      const [s,p,...cells]=JSON.parse(address);
      try{
        const caret=JSON.parse(!cells.length?doc.getCursorRect(s,p,0):
          cells.length===1?doc.getCursorRectInCell(s,p,...cells[0],0):
          doc.getCursorRectByPath(s,p,JSON.stringify(cells.map(([controlIndex,cellIndex,cellParaIndex])=>
            ({controlIndex,cellIndex,cellParaIndex}))),0));
        if(caret.pageIndex!==page || caret.cellOverflowed)continue;
        const b=caret.cellBounds;
        if(cells.length&&!b)continue;
        const x=Math.max(0,b?b.x+2:caret.x),y=Math.max(0,caret.y,b?.y??0);
        const h=Math.min(height-y,caret.height,b?b.y+b.h-y:height);
        const w=Math.min(width-x,b?b.x+b.w-x-2:100);
        if(!(h>2&&w>4))continue;
        const rect={id,x,y,w,h,blank:true};
        if(b&&b.h>5)rect.cell={x,y:Math.max(0,b.y+2),w,h:Math.min(height,b.y+b.h-2)-Math.max(0,b.y+2)};
        blanks.push(rect);
      }catch{ /* Omit unsupported paths. The list remains accessible. */ }
    }
    const overlaps=(a,b)=>a.x<b.x+b.w-1&&a.x+a.w>b.x+1&&a.y<b.y+b.h-1&&a.y+a.h>b.y+1;
    for(const {cell,...line} of blanks){
      const free=b=>!lines.some(a=>overlaps(a,b))&&!blanks.some(a=>a.id!==line.id&&overlaps(a,b));
      const full=cell&&{...line,...cell};
      if(full&&full.h>2&&free(full)&&verified(full))lines.push(full);
      else if(free(line)&&verified(line))lines.push(line);
    }
  }
  const svg = new TextEncoder().encode(doc.renderPageSvg(page));
  if (svg.length>12*1024*1024 || lines.length>4096) throw Error("size");
  const result={page,count,width,height,lines,svg:base64(svg)};
  // Reuse the requested page. Do not open or render the original during an ordinary trial.
  if(pictureBounds){
    try{
      const tree=JSON.parse(doc.getPageRenderTree(page,true)),bounds=[];
      const visit=(node,cell)=>{
        const b=node.bbox;
        if(node.type==="Image" && b && bounds.length<64)
          bounds.push([b,cell??tree.bbox].flatMap(r=>[r.x,r.y,r.w,r.h]));
        for(const child of node.children??[])visit(child,node.type==="Cell"?b:cell);
      };
      visit(tree);
      result.pictureBounds=bounds;
    }catch{ /* An unavailable tree must not prevent visual comparison. */ }
  }
  return result;
}

// Keep the isolated single-file Node entry point separate from browser imports.
async function run(){
  const {readFileSync,writeFileSync}=process.getBuiltinModule("node:fs");
  const engine="./engine.mjs";
  const {HwpDocument,initSync}=await import(/* @vite-ignore */ engine);
  initSync({module:readFileSync("engine.wasm")});
  const doc=HwpDocument.openExternalDocument(readFileSync("input.hwpx"),"hwpx");
  try{
    const result=inspectPage(doc,JSON.parse(readFileSync("positions.json")),Number(process.argv[2]),{
      includeEmpty:process.argv.includes("empty"),pictureBounds:process.argv[3]==="pictures",
      base64:bytes=>Buffer.from(bytes.buffer,bytes.byteOffset,bytes.byteLength).toString("base64")
    });
    writeFileSync("result.json",JSON.stringify(result));
  }finally{
    doc.free();
  }
}

if(import.meta.env?.SSR!==false && typeof process!=="undefined" && process.argv?.[1] && import.meta.url.startsWith("file:")
   && process.getBuiltinModule("node:url").pathToFileURL(process.argv[1]).href===import.meta.url)run();
