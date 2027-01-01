// Run once, off the request thread, inside a private directory. engine.mjs and
// engine.wasm are the verified pair already bound to the host's Onedit build.
import {readFileSync, writeFileSync} from "node:fs";
import {createHash} from "node:crypto";
import {HwpDocument, initSync} from "./engine.mjs";

initSync({module: readFileSync("engine.wasm")});
const open = bytes => HwpDocument.openExternalDocument(bytes, "hwpx");
const hash = data => createHash("sha256").update(data).digest("hex");
const layout = d => JSON.parse(d.getPageDef(0));
// In either merge path subtracting preceding page heights can change the
// last bits of the serialized y coordinate. Compare vertical positions at SVG
// float precision. Keep text, paths and every other attribute byte-exact.
const preview = process.argv[3] === "collection-cover-preview";
const dividers = process.argv[4] === "picture-dividers";
const pictures = dividers || process.argv[4] === "pictures";
const separate = pictures || process.argv[3] === "collection-sections";
const collection = preview || process.argv[3] === "collection-sections" || process.argv[3] === "collection" || process.argv[3] === "collection-cover";
function signature(svg) {
  return hash(svg.replace(/<[^>]+>/g, tag => tag.replace(/(\sy[12]?=")(-?[0-9.]+)"/g,
    (_, key, value) => key + Math.fround(Number(value)) + '"')));
}
function page(d,i) {
  const svg=d.renderPageSvg(i);
  const y=svg.match(/<text\b[^>]*\sy="(-?[0-9.]+)"/)?.[1];
  return {hash:signature(svg),firstTextY:y===undefined ? null : Number(y)};
}
const files = [], originals = [], spacing = [];
const reference = new Map();
const cover = preview || process.argv[3] === "cover" || process.argv[3] === "collection-cover";
// Diagnostics for public-report-v1, never formatting instructions. Comparing
// submissions to one another cannot detect a shared, overly tight template.
const standardBefore = new Map([["□",15],["○",10],["-",5],["※",3]]);

// A matching page image alone cannot prove that a paragraph property survived
// (e.g. space above the first paragraph on a page). Ignore remapped style IDs.
function paragraph(d, i, signature, section=0) {
  const p = JSON.parse(d.getParaPropertiesAt(section,i));
  signature.update(JSON.stringify([p.spacingUnitScale,p.spacingBeforeUnits,p.spacingAfterUnits,
    p.lineSpacingType,p.lineSpacingUnits,p.lineSpacing]));
  return p;
}

function inspect(d, row) {
  const issues = new Set(), body = new Set(), formats = new Map();
  const signature = createHash("sha256"), narrow = new Map();
  let family = "", run = 0, bullets = 0, heading = false;
  if (row.pages !== 1) issues.add("pages");
  for (let i=0; i<row.paragraphs; i++) {
    const para = paragraph(d,i,signature);
    if (row.cover || collection) continue;
    const len = d.getParagraphLength(0, i);
    const text = d.getTextRange(0, i, 0, len).trim();
    if (!text) { run=0; continue; }
    const mark = /^[□ㅁ○ㅇ•※-]\s/.test(text) ? text[0].replace(/[ㅁ]/,"□").replace(/[ㅇ]/,"○").replace(/•/,"-") : "";
    const kind = mark || (i===0 ? "title" : "body");
    const ch = JSON.parse(d.getCharPropertiesAt(0,i,0));
    const minimum = standardBefore.get(mark);
    if (minimum && para.spacingUnitScale>0 && Number.isFinite(para.spacingBeforeUnits)) {
      const pt = para.spacingBeforeUnits/(100*para.spacingUnitScale);
      if (pt < (narrow.get(mark) ?? minimum)) narrow.set(mark,pt);
    }
    const style = JSON.stringify([ch.fontFamily,ch.fontSize,para.lineSpacingType,para.lineSpacing,
      para.alignment,para.marginLeftUnits,Math.sign(para.indentUnits),para.spacingAfterUnits,para.spacingBeforeUnits]);
    if (!formats.has(kind)) formats.set(kind,new Set());
    formats.get(kind).add(style);
    if (mark==="□") heading = true;
    if (mark==="○" || mark==="-") {
      bullets++;
      run = family===mark ? run+1 : 1;
      if (run>3) issues.add("sequence");
      if (JSON.parse(d.getLineInfo(0,i,0)).lineCount>2) issues.add("lines");
      body.add(ch.fontFamily+" "+ch.fontSize/100+"pt · "+
        para.lineSpacing+(para.lineSpacingType==="Percent" ? "%" : " ("+para.lineSpacingType+")"));
      if (ch.fontSize!==1500 || para.lineSpacingType!=="Percent" || para.lineSpacing!==160)
        issues.add("body");
    } else run=0;
    family=mark;
  }
  spacing.push(signature.digest("hex"));
  if (row.cover || collection) return;
  if (narrow.size) {
    issues.add("before");
    row.before = [...narrow].map(([mark,pt])=>({mark,pt,standard:standardBefore.get(mark)}));
  }
  if (!heading || !bullets) issues.add("outline");
  for (const [kind,styles] of formats) {
    if (styles.size>1 || (reference.has(kind) && [...styles].some(s=>!reference.get(kind).has(s))))
      issues.add("style");
    if (files.length===(cover ? 2 : 1)) reference.set(kind,styles);
  }
  row.body = [...body].slice(0,3);
  row.issues = [...issues];
}

let current=0, reason="open", difference;
async function compile() {
  const count = Number(process.argv[2]);
  let dest;
  const checked = pictures && !dividers && count >= 2;
  const inputs = [];
  let paper;
  const sectionSizes=[],positions=[];
  for (current=0;current<count;current++) {
    reason="open";
    const raw=readFileSync(String(current)+".hwpx");
    const doc=open(raw);
    let adjusted=false;
    if (doc.getSectionCount()!==1) throw Error();
    if (cover && current===0) {
      reason="cover";
      if (doc.pageCount()!==1) throw Error();
      // The summary may use the editor's default paper. Match it to the
      // submissions, never the reverse. Check page count again after layout.
      const first=open(readFileSync("1.hwpx"));
      const paper=JSON.stringify(layout(first));
      first.free();
      if (JSON.stringify(layout(doc))!==paper) {
        doc.setPageDef(0,paper);
        adjusted=true;
        if (JSON.stringify(layout(doc))!==paper) throw Error();
      }
      // Measure with the very same paper as the combined download. No
      // document is exported during the report worker's preflight.
      if (preview) {
        const coverPages=doc.pageCount();
        doc.free();
        return {coverPages};
      }
      if (doc.pageCount()!==1) throw Error();
    }
    const row={pages:doc.pageCount(), start:originals.length+1, paragraphs:doc.getParagraphCount(0)};
    if (!row.pages || !row.paragraphs) throw Error();
    // Only generated divider pages can share the previous submission's section.
    // Insert each on a new page without consuming another editor section.
    const newSection=separate && !(dividers && current%2===0);
    if (!current || newSection) sectionSizes.push(0);
    positions.push([sectionSizes.length-1,sectionSizes.at(-1)]);
    sectionSizes[sectionSizes.length-1]+=row.paragraphs;
    files.push(row);
    if (cover && current===0) row.cover=true;
    inspect(doc,row);
    for (let p=0;p<row.pages;p++) originals.push({source:current, localPage:p+1, ...page(doc,p)});
    if (checked) {
      reason="paper";
      paper ??= JSON.stringify(layout(doc));
      if (JSON.stringify(layout(doc))!==paper) throw Error();
      reason="export";
      inputs.push(adjusted ? doc.exportHwpx() : raw);
      doc.free();
      continue;
    }
    if (separate && !pictures) { doc.free(); continue; }
    if (!dest) { dest=doc; continue; }
    reason="paper";
    if (JSON.stringify(layout(doc))!==JSON.stringify(layout(dest))) throw Error();
    reason="structure";
    const targetSection=dest.getSectionCount()-1;
    if (newSection) {
      // Compact guides still keep every submission in an independent section.
      const request={sourceSection:0,sourceStart:0,sourceEnd:row.paragraphs,
        targetSection,insertBefore:dest.getParagraphCount(targetSection),count:1};
      dest.importParagraphBlock(doc,JSON.stringify({request,appendDocumentSections:1}));
      doc.free();
      continue;
    }
    // A section descriptor cannot be imported into a body block. Split the
    // temporary source at offset zero, leaving that descriptor alone in p0.
    // All original paragraphs (including the very first one) then follow it.
    const start=dest.getParagraphCount(targetSection);
    doc.splitParagraph(0,0,0);
    if (doc.getParagraphCount(0)!==row.paragraphs+1 || doc.getParagraphLength(0,0)!==0) throw Error();
    const request={sourceSection:0,sourceStart:1,sourceEnd:row.paragraphs+1,
      targetSection,insertBefore:start,count:1};
    dest.importParagraphBlock(doc,JSON.stringify({request}));
    if (dest.getParagraphCount(targetSection)!==start+row.paragraphs) throw Error();
    dest.markExplicitPageBreak(targetSection,start);
    doc.free();
  }
  current=null;
  reason="export";
  if (separate && !pictures) dest=open(readFileSync("sections.hwpx"));
  let output;
  if (checked) {
    reason="sections";
    const {appendCheckedHwpx}=await import("./append-checked-hwpx.mjs");
    output=(await appendCheckedHwpx(HwpDocument,inputs)).bytes;
  } else {
    output=dest.exportHwpx();
    dest.free();
  }
  reason="reopen";
  const reopened=open(output);
  reason="pagination";
  if (reopened.pageCount()!==originals.length || reopened.getSectionCount()!==sectionSizes.length ||
      sectionSizes.some((size,i)=>reopened.getParagraphCount(i)!==size)) throw Error();
  for (current=0;current<files.length;current++) {
    const signature=createHash("sha256");
    const [section,offset]=positions[current];
    reason="spacing";
    for (let i=0;i<files[current].paragraphs;i++) paragraph(reopened,offset+i,signature,section);
    if (signature.digest("hex")!==spacing[current]) throw Error();
  }
  reason="render";
  for (let i=0;i<originals.length;i++) {
    current=originals[i].source;
    const a=originals[i], b=page(reopened,i);
    if (b.hash!==a.hash) {
      difference={page:a.localPage,mergedPage:i+1};
      if (a.firstTextY!==null && b.firstTextY!==null)
        difference.shiftY=Math.round((b.firstTextY-a.firstTextY)*100)/100;
      throw Error();
    }
  }
  reopened.free();
  current=null;
  reason="export";
  writeFileSync("result.hwpx",output);
  return {files,pages:originals.length,sha256:hash(output)};
}

// Build guide pages from a disposable copy to inherit the same paper and style
// dictionary. Originals are never changed. Reopen before assigning page numbers.
function guide(){
  const {names,mode,remaining,pictures:hasPictures}=JSON.parse(readFileSync("guide.json","utf8"));
  const counts=names.map((_,i)=>{
    const doc=open(readFileSync(i+".hwpx"));
    const n=doc.pageCount();
    doc.free();
    if(!n)throw Error();
    return n;
  });
  const seed=readFileSync("0.hwpx");
  // Deleting paragraphs leaves their BinData behind. Start guide pages clean.
  let paper;
  if(hasPictures){
    const first=open(seed);
    paper=first.getPageDef(0);
    first.free();
  }
  let used=0;
  function create(lines,index){
    const d=hasPictures ? HwpDocument.createEmpty() : open(seed);
    if(hasPictures){
      d.createBlankDocument();
      d.setPageDef(0,paper);
    }
    const last=d.getParagraphCount(0)-1;
    d.deleteBodyBlock(0,0,0,last,d.getParagraphLength(0,last));
    if(d.getParagraphCount(0)!==1 || d.getParagraphLength(0,0)!==0)throw Error();
    lines.forEach((line,i)=>{
      if(i)d.splitParagraph(0,i-1,d.getParagraphLength(0,i-1));
      d.insertText(0,i,0,line);
    });
    const bytes=d.exportHwpx();
    d.free();
    used=mode==="divider"?used+bytes.length:bytes.length;
    if(used>remaining)throw Error();
    const check=open(bytes);
    const pages=check.pageCount();
    check.free();
    writeFileSync("guide"+index+".hwpx",bytes);
    return pages;
  }
  if(mode==="divider"){
    for(const [i,name] of names.entries()){
      if(create([name],i)!==1)throw Error();
    }
    return {counts,pages:1};
  }
  let pages=1;
  for(let attempt=0;attempt<4;attempt++){
    let start=pages+1;
    const lines=names.map((name,i)=>{
      const line=start+"쪽부터    "+name;
      start+=counts[i];
      return line;
    });
    const actual=create(["제출기관별 목차",...lines],0);
    if(actual===pages)return {counts,pages};
    pages=actual;
  }
  throw Error();
}

// No filenames, model input, native error details or document text in logs.
let result;
try {
  if(process.argv[3]==="checked-sections"){
    reason="sections";
    const {appendCheckedHwpx}=await import("./append-checked-hwpx.mjs");
    const inputs=Array.from({length:Number(process.argv[2])},(_,i)=>readFileSync(i+".hwpx"));
    const {bytes,pages}=await appendCheckedHwpx(HwpDocument,inputs);
    let offset=1;
    for(let i=1;i<=inputs.length;i++){
      const count=pages.filter(p=>p.input===i).length;
      if(!count)throw Error();
      files.push({start:offset,pages:count,body:[],issues:[]});
      offset+=count;
    }
    writeFileSync("result.hwpx",bytes);
    result={files,pages:pages.length,sha256:hash(bytes),mode:"sections"};
  }else result=process.argv[3]==="guide"?guide():await compile();
}
catch { result={files,error:reason,failed:current,difference}; }
writeFileSync("result.json",JSON.stringify(result));
