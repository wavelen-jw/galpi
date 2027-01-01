import type {Ref} from "./chatTypes";
/** Local editorial copy. Only the geometry of the three reviewed releases is reused.
 * No original document bytes, images, contact values or model-supplied cell addresses.
 * Onedit owns layout, byte generation, review, approval and saving. */
import type {HostDocumentSpec, Prepared, GridSpec} from "onedit-ai-host-sdk";
import {unified} from "unified";
import parse from "remark-parse";
import gfm from "remark-gfm";
import {fencedMarkdown} from "./referenceMarkdown";
import {openingTitle} from "./documentName";
import {withoutCitations} from "./publicReport";

// A method lookup is a writing aid, not consent to insert a newsroom masthead.
export function pressLayoutRequested(question:string, selection?:"manual"|"auto") {
  const q=question.replace(/\s+/gu,"");
  if (/(?:보도자료|언론용)(?:서식|양식|형식)?(?:은|는|을|를)?(?:없이|제외|빼|말고|아니|넣지|쓰지|사용하지)/u.test(q)) return false;
  if (selection==="manual") return true;
  // Prefer the destination when converting between two named genres.
  const genres=q.match(/보도자료|보도문|언론(?:사)?(?:배포|제공|홍보|용)|기자(?:단)?(?:배포|제공|용)|pressrelease|안내문|공지문|게시문|게시판|가정통신문/giu);
  return /^(?:보도|언론|기자|press)/iu.test(genres?.at(-1) ?? "");
}

export const PRESS_STYLE="press-release-v1";
export const layouts = {split:"온라인·지면 분리",joint:"온라인·지면 공통",edition:"지면 판종·온라인 별도"};
export const contactLabels=["담당 부서","구분","직위","성명","연락처"];
type Layout = keyof typeof layouts;
export type Press = {
  layout:Layout; agency:string; distributed:string; joint:string; online:string; print:string; edition:string;
  title:string; subheads:string; body:string; contacts:string[][]; appendix:string;
  notes:string[]; check:string[];
  inferredTitle?:boolean;
  // An explicit alternative for editors unable to preserve a merged table.
  simpleTables?:boolean;
  reference?:string;
};

const reader=unified().use(parse).use(gfm);
type Block=ReturnType<typeof reader.parse>["children"][number];
function plain(n:Block):string {
  if (n.type==="text" || n.type==="inlineCode") return n.value;
  if (n.type==="break") return "\n";
  if (n.type==="link") {
    const label=n.children.map(plain).join("");
    return label===n.url ? label : label+" ("+n.url+")";
  }
  if (n.type==="paragraph" || n.type==="heading" || n.type==="tableCell" || n.type==="strong" || n.type==="emphasis")
    return n.children.map(plain).join("");
  // No flattening of strike-throughs, images, raw HTML, references or nested lists.
  throw Error("press_markup");
}
const simple=(s:string)=>s.replace(/\*\*([^*\n]+)\*\*/g,"$1").trim();
const flat=(s:string)=>s.trim().replace(/\s*\n\s*/g," ");
const tableRows=(n:Extract<Block,{type:"table"}>)=>n.children.map(row=>row.children.map(cell=>flat(plain(cell))));
function splitContacts(d:Press) {
  for(const n of reader.parse(d.body).children){
    if (n.type!=="table" || !n.position) continue;
    let rows:string[][];
    try { rows=tableRows(n); } catch {continue;}
    if (rows.length<2 || rows.some(row=>row.length!==5) ||
        rows[0].some((s,i)=>s.replace(/\s/g,"")!==contactLabels[i].replace(/\s/g,""))) continue;
    d.contacts=rows.slice(1);
    d.appendix=[d.body.slice(n.position.end.offset).trim(),d.appendix].filter(Boolean).join("\n\n");
    d.body=d.body.slice(0,n.position.start.offset).trim();
    return;
  }
  // Only an unambiguous final group of labelled lines belongs in the footer.
  const lines=d.body.split("\n");
  const contact=simple(lines.at(-1)??"").match(/^문의(?:처)?\s*[:：]\s*([가-힣]+(?:과|팀|실|국|센터))\s+([가-힣]{2,5})\s+(0\d{1,2}-\d{3,4}-\d{4})$/);
  if(contact && lines.length>1){
    d.contacts=[[contact[1],"담당자","",contact[2],contact[3]]];
    d.body=lines.slice(0,-1).join("\n").trimEnd();
    return;
  }
  const fields=new Map<string,string>();
  let i=lines.length;
  while(i>0){
    const line=simple(lines[i-1]);
    if(!line){i--;continue;}
    const pieces=line.replace(/^문의(?:처)?\s*[:：]\s*/,"")
      .split(/\s*[,，/]\s*(?=(?:담당\s*부서|담당자|전화(?:번호)?|연락처)\s*[:：])/);
    const matches=pieces.map(part=>part.match(/^(담당\s*부서|담당자|연락처|전화(?:번호)?)\s*[:：]\s*(\S.*)$/));
    if(matches.some(m=>!m))break;
    for(const match of matches){
      const key=match![1].startsWith("전화")?"연락처":match![1].replace(/\s/g,"");
      if(fields.has(key))return;
      fields.set(key,match![2]);
    }
    i--;
  }
  if(i>0 && (fields.has("담당부서") || fields.has("담당자"))){
    const person=fields.get("담당자")??"";
    const words=person.split(/\s+/);
    const rank=words.filter(v=>/^(?:주무관|사무관|서기관|연구관|연구사|과장|팀장|국장|실장|담당관)$/.test(v));
    const separate=words.length===2 && rank.length===1;
    d.contacts=[[fields.get("담당부서")??"",person?"담당자":"",separate?rank[0]:"",
      separate?words.find(v=>v!==rank[0])!:person,fields.get("연락처")??""]];
    d.body=lines.slice(0,i).join("\n").trimEnd();
  }
}

// Parse surface format only, after the user chooses the HWPX presentation.
// The title, subtitle and all metadata remain editable before a fresh preview.
export function pressDraft(turn:{answer:string; refs?:Ref[]}):Press {
  const d:Press={layout:"split",agency:"",distributed:"",joint:"",online:"",print:"",edition:"",
    title:"",subheads:"",body:"",contacts:[["","책임자","","",""],["","담당자","","",""]],
    appendix:"",notes:[],check:[]};
  const source=(fencedMarkdown(turn.answer)||turn.answer).replace(/\r\n?/g,"\n");
  const lines=source.split("\n").map(s=>{
    // Keep list depth and indented code visible to the GFM parser. Removing
    // indentation while stripping citations could silently flatten a list.
    const cleaned=withoutCitations(s.trimEnd(),turn.refs??[],d.notes,d.check);
    return cleaned ? s.slice(0,s.length-s.trimStart().length)+cleaned : "";
  });
  let at=lines.findIndex(s=>/^#{1,2}\s+\S/.test(s));
  const first=lines.findIndex(s=>s.trim());
  const line=lines[first]??"";
  const following=lines.slice(first+1).find(s=>s.trim());
  const bold=/^\*\*.+\*\*$/.test(line);
  const separate=bold || !lines[first+1]?.trim() || /^[-*+]\s+\S/.test(following??"");
  const metadata=/^(?:배포|발표\s*기관|기관명)|^보도\s*시점|^(?:.*\s)?보도자료$/.test(simple(line));
  if(following && (at<0 || first<at && bold) && separate && !metadata &&
      !/^(?: {4}|\t)/.test(line) && openingTitle(line,true)){
    at=first;
    d.inferredTitle=true;
  }
  if(at<0) {
    d.body=lines.join("\n").trim();
    return d;
  }
  const intro=lines.slice(0,at).map(simple).filter(Boolean);
  const unused:string[]=[];
  d.title=openingTitle(lines[at],true);
  for (const line of intro) {
    const field=line.match(/^(발표\s*기관|기관명|배포\s*(?:일시|일|시점))\s*[:：]\s*(.+)$/);
    if(field){
      const key=field[1].startsWith("배포")?"distributed":"agency";
      if(d[key])unused.push(line);else d[key]=field[2].trim();
      continue;
    }
    const m=line.match(/^보도\s*시점\s*(?:\(\s*(온라인|지\s*면|온라인\s*[·,⋅/]\s*지면)\s*\))?\s*[:：]?\s*(.+)$/);
    if(!m || m[2].startsWith("(") && !m[1]) {unused.push(line);continue;}
    const k=m[1]==="온라인" ? "online" : m[1]?.replace(/\s/g,"")==="지면" ? "print" : "joint";
    if(d[k] || (k==="joint" ? d.online||d.print : d.joint)){unused.push(line);continue;}
    d[k]=m[2].trim();
    if(k==="joint")d.layout="joint";
  }
  const print=d.print.match(/^(.+?)\s*(조간|석간)\s*$/);
  if(print){d.print=print[1].trim();d.edition=print[2];}
  if(!d.agency && unused.length===1 && !/[:：|#<>]/.test(unused[0]) && !/^보도\s*시점/.test(unused[0])) {
    d.agency=unused.pop()!.replace(/(?:^|\s+)보도자료$/,"").trim();
  }
  let i=at+1;
  while(i<lines.length && !lines[i])i++;
  const subtitles=[];
  let j=i;
  while(j<lines.length && /^[-*+]\s+\S/.test(lines[j]) && !/^\s+\S/.test(lines[j+1]||"")){
    subtitles.push(simple(lines[j++].slice(1)));
    while(j<lines.length && !lines[j])j++;
  }
  // Never consume the entire body when it consists only of a list.
  if(j<lines.length && !/^\s*[-*+]\s+/.test(lines[j])){
    d.subheads=subtitles.join("\n");
    i=j;
  }
  // Separate clearly identified editorial notes only. Preserve (and show)
  // all contested passages, including limitations, annexes and ordinary notices.
  const rest=lines.slice(i);
  const sep=rest.findIndex((s,j)=>/^---+$/.test(s) && !rest[j-1] &&
    /^(작성자 메모|AI 작성 안내|검토자 메모|작성상 한계|응답 안내)\s*(?:[:：]|$)/.test(simple(rest.slice(j+1).find(x=>x.trim())||"")));
  if(sep>=0)d.notes.push(rest.splice(sep).join("\n").trim());
  d.body=[...unused,...rest].join("\n").trim();
  if(unused.length)d.check.push(...unused);
  if(unused.length || /(?:^---+$|미확인|추가하겠습니다|제외했습니다|반영해 드리겠습니다|정보가 없어|작성자 메모)/m.test(d.body))
    d.check.push("제목 앞의 정보와 작성 메모가 본문에 남았는지 확인하세요.");
  const appendix=d.body.search(/^(?:#{1,6}\s+)?(?:\*\*)?붙임(?:\*\*)?(?:\s*[:：]|\s*\d+\b|\s*$)/m);
  if(appendix>0){
    d.appendix=d.body.slice(appendix);
    d.body=d.body.slice(0,appendix).trimEnd();
  }
  splitContacts(d);
  return d;
}

// Offer a prefix-only cleanup. Never remove matching prose later on.
export function pressOverlap(d:Press) {
  const lines=d.body.split(/\r?\n/);
  const key=(s:string)=>simple(s).normalize("NFC").replace(/\s+/g," ");
  let i=0;
  const skip=()=>{while(i<lines.length && !lines[i].trim())i++;};
  skip();
  const start=i;
  if(d.title.trim() && key((lines[i]??"").replace(/^#{1,6}\s+/,""))===key(d.title)){i++;skip();}
  for(const sub of d.subheads.split("\n").filter(s=>s.trim())){
    if(key((lines[i]??"").replace(/^[-*+]\s+/,""))!==key(sub))break;
    i++;skip();
  }
  return i>start ? lines.slice(i).join("\n") : undefined;
}

type Row=HostDocumentSpec["blocks"][number];
const table=(rows:string[][]):Row=>({kind:"table",styleId:"table",rows});
const merged=(grid:GridSpec):Row=>({kind:"table",styleId:"table",grid});
const cell=(row:number,col:number,text:string,rowSpan=1)=>({row,col,rowSpan,colSpan:1,text});
function prose(s:string):Row[] {
  const blocks:Row[]=[];
  for (const n of reader.parse(s).children) {
    if(n.type==="table") {
      const rows=tableRows(n);
      if(rows.some(row=>row.length!==rows[0].length))throw Error("press_markup");
      blocks.push(table(rows));
    } else if(n.type==="heading")blocks.push({kind:"heading",styleId:"subtitle",text:flat(plain(n))});
    else if(n.type==="paragraph") {
      for(const line of plain(n).split("\n").map(s=>s.trim()).filter(Boolean))
        blocks.push({kind:"paragraph",styleId:"body",text:line});
    } else if(n.type==="list"){
      n.children.forEach((li,j)=>{
        if(li.checked!=null || li.children.length!==1 || li.children[0].type!=="paragraph")throw Error("press_markup");
        const label=n.ordered ? String((n.start??1)+j)+". " : "- ";
        blocks.push({kind:"paragraph",styleId:"body",text:label+flat(plain(li.children[0]))});
      });
    } else if(n.type==="blockquote" && n.children.every(p=>p.type==="paragraph")){
      for(const p of n.children)blocks.push({kind:"paragraph",styleId:"body",text:flat(plain(p))});
    } else if(n.type==="thematicBreak")blocks.push({kind:"paragraph",styleId:"body",text:"—"});
    else throw Error("press_markup");
  }
  return blocks;
}

function contactTable(d:Press) {
  const rows=d.contacts.map(([dept,role,title,name,phone],i)=>[i===0?"담당 부서":"",dept,role,title,name,phone]);
  if(d.simpleTables || d.layout!=="edition" || rows.length<2 || rows.some(r=>r[1]!==rows[0][1]))return table(rows);
  const cells:GridSpec["cells"]=[cell(0,0,"담당 부서",rows.length),cell(0,1,rows[0][1],rows.length)];
  rows.forEach((r,i)=>r.slice(2).forEach((v,j)=>cells.push(cell(i,j+2,v))));
  return merged({rowCount:rows.length,colCount:6,cells});
}
export function pressSpec(d:Press,centerTime=false):HostDocumentSpec {
  if(!d.title.trim() || !d.body.trim()) throw Error("press_missing");
  if(d.layout==="joint" ? d.online.trim()||d.print.trim()||d.edition.trim() : d.joint.trim())throw Error("press_time");
  const paper=[d.print,d.edition].filter(Boolean).join(" ");
  const online="(온라인)"+(d.online?" "+d.online:"");
  const print="(지면)"+(paper?" "+paper:"");
  const time=d.layout==="joint" ? table([["보도시점",d.joint]]) :
    d.layout==="edition" ? table([["보도시점",d.print,d.edition,d.online ? "온라인 "+d.online : ""]]) :
    d.simpleTables ? table([["보도시점",online],["",print]]) :
    merged({rowCount:2,colCount:2,cells:[cell(0,0,"보도시점",2),cell(0,1,online),cell(1,1,print)]});
  const sub=d.subheads.split("\n").map(s=>s.trim()).filter(Boolean).map(s=>"- "+s).join("  ");
  const timeBlock=centerTime && time.kind==="table" ? {...time,alignment:"center" as const} : time;
  const blocks:Row[]=[
    table([[d.agency,"보도자료",""]]),timeBlock,...(d.distributed?[table([["배포일",d.distributed]])]:[]),table([[d.title],[sub]]),
    ...prose(d.body), ...(d.contacts.length?[contactTable(d)]:[]),...prose(d.appendix),
  ];
  // This is the SDK's base template, not public-report-v1 typography.
  return {templateId:"public-report",templateVersion:"1",blocks};
}

export function cellsFor(grid:GridSpec) {
  const rows:GridSpec["cells"][]=Array.from({length:grid.rowCount},()=>[]);
  for(const c of grid.cells)rows[c.row].push(c);
  return rows.map(row=>row.sort((a,b)=>a.col-b.col));
}
// Reject a preview that has dropped, re-ordered or merged any content.
export function verifyPress(spec:HostDocumentSpec, blocks:Prepared["blocks"]) {
  const shape=(b:Prepared["blocks"][number]|Row)=>{
    if(b.kind!=="table")return "text" in b?b.text:null;
    if("rows" in b)return b.rows;
    return [b.grid.rowCount,b.grid.colCount,cellsFor(b.grid).map(row=>row.map(c=>[c.row,c.col,c.rowSpan,c.colSpan,c.text]))];
  };
  // The base template renders a subtitle as a marked paragraph, just
  // as in verifyBasic. Only compare against that exact projected string.
  if(spec.blocks.length!==blocks.length || spec.blocks.some((b,i)=>{
    const actual=blocks[i];
    if(b.kind==="heading" && b.styleId==="subtitle" && actual.kind==="paragraph" &&
       actual.text==="□ "+b.text)return false;
    return JSON.stringify(shape(b))!==JSON.stringify(shape(actual));
  }))throw Error("press_changed");
}
