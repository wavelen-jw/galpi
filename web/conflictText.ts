import {unzipSync} from "fflate";

// Manual comparison only. Neither a paragraph number nor a cell coordinate is
// an edit handle. Never render the XML, use a document URL or upload the draft.
export const maxComparisonBytes=32*1024*1024;
type Run={text:string;bold:boolean;underline:boolean;italic:boolean;size:number;color:string};
export type Paragraph={kind:"text";label:string;text:string;runs:Run[]};
type Cell={row:number;col:number;rows:number;cols:number;value:Paragraph};
type Table={kind:"table";label:string;rows:number;cols:number;cells:Cell[]};
type Picture={kind:"picture";label:string;png?:Uint8Array};
export type ComparisonDoc={
  blocks:(Paragraph|Table|Picture)[];omitted:string[];plain?:boolean;
};
export type Change={label:string;saved?:Paragraph;draft?:Paragraph;format:boolean};
const children=(parent:Element,name:string)=>Array.from(parent.children).filter(el=>el.localName===name);
const child=(parent:Element,name:string)=>children(parent,name)[0];
const elements=(doc:Document|Element,name:string)=>Array.from(doc.getElementsByTagNameNS("*",name));

function parse(data:Uint8Array){
  const xml=new TextDecoder("utf-8",{fatal:true}).decode(data);
  if(/<!DOCTYPE|<!ENTITY|<\?xml-stylesheet/i.test(xml))throw Error("BAD_XML");
  // A short but extremely dense XML file can still exhaust the tab's DOM.
  let tags=0;
  for(let i=xml.indexOf("<");i>=0;i=xml.indexOf("<",i+1))if(++tags>150000)throw Error("SECTION_LIMIT");
  const doc=new DOMParser().parseFromString(xml,"application/xml");
  if(doc.querySelector("parsererror"))throw Error("BAD_XML");
  return doc;
}

// Do not display the stale package preview, unreferenced binary parts, active
// content (SVG) or large bitmaps. The same image can be used more than once.
function pngPixels(bytes:Uint8Array){
  if(bytes.length<33)return 0;
  const view=new DataView(bytes.buffer,bytes.byteOffset,bytes.byteLength);
  if(view.getUint32(0)!==0x89504e47||view.getUint32(4)!==0x0d0a1a0a||view.getUint32(12)!==0x49484452)return 0;
  return view.getUint32(16)*view.getUint32(20);
}

export function conflictText(bytes:ArrayBuffer):ComparisonDoc{
  if(bytes.byteLength>maxComparisonBytes)throw Error("SECTION_LIMIT");
  const omitted=new Set<string>(),blocks:ComparisonDoc["blocks"]=[];
  let budget=8*1024*1024,pictures=8*1024*1024,entries=0,pixels=8000000;
  const seen=new Set<string>();
  const files=unzipSync(new Uint8Array(bytes),{filter(entry){
    if(++entries>4096)throw Error("SECTION_LIMIT");
    const name=entry.name;
    const img=/^BinData\/[^/]+\.png$/i.test(name);
    if(!img&&!/^Contents\/(?:section\d+\.xml|header\.xml|content\.hpf)$/.test(name))return false;
    if(seen.has(name)||(!entry.compression&&entry.size!==entry.originalSize))throw Error("BAD_ENTRY");
    seen.add(name);
    if(img){
      if(entry.originalSize>pictures)return false;
      pictures-=entry.originalSize;
    }else if((budget-=entry.originalSize)<0)throw Error("SECTION_LIMIT");
    return true;
  }});
  const sections=Object.keys(files).filter(name=>/^Contents\/section/.test(name)).sort((a,b)=>a.localeCompare(b,"en",{numeric:true}));
  if(!sections.length)throw Error("NO_SECTION");
  const images=new Map<string,string>(),styles=new Map<string,Omit<Run,"text">>();
  if(files["Contents/content.hpf"]){
    for(const item of elements(parse(files["Contents/content.hpf"]),"item")){
      const id=item.getAttribute("id"),href=item.getAttribute("href");
      if(id&&href&&/^BinData\/[^/]+$/.test(href))images.set(id,href);
    }
  }
  if(files["Contents/header.xml"]){
    for(const style of elements(parse(files["Contents/header.xml"]),"charPr")){
      const underline=child(style,"underline")?.getAttribute("type");
      const color=style.getAttribute("textColor")??"";
      const size=Number(style.getAttribute("height"))/100;
      styles.set(style.getAttribute("id")??"",{
        bold:!!child(style,"bold"),italic:!!child(style,"italic"),underline:!!underline&&underline!=="NONE",
        size:size>0&&size<1000?size:0,color:/^#[0-9a-f]{6}$/i.test(color)?color.toUpperCase():"",
      });
    }
  }
  let remaining=240000,runsLeft=6000,body=0,tables=0,figures=0,cellsLeft=1800,shownBytes=8*1024*1024;
  function paragraph(label:string,paragraphs:Element[]):Paragraph{
    const runs:Run[]=[];
    for(const [index,p] of paragraphs.entries()){
      if(index){
        if(--runsLeft<0)throw Error("SECTION_LIMIT");
        runs.push({text:"\n",bold:false,italic:false,underline:false,size:0,color:""});
      }
      for(const run of children(p,"run")){
        const style=styles.get(run.getAttribute("charPrIDRef")??"");
        const text=children(run,"t").map(t=>{
          if(t.children.length)omitted.add("탭·특수 문자 배치");
          return t.textContent;
        }).join("");
        if(!text)continue;
        if((remaining-=text.length)<0||--runsLeft<0)throw Error("SECTION_LIMIT");
        if(!style)omitted.add("확인할 수 없는 글자 서식");
        runs.push({text,...(style??{bold:false,italic:false,underline:false,size:0,color:""})});
      }
    }
    return {kind:"text",label,text:runs.map(r=>r.text).join(""),runs};
  }
  function table(el:Element):Table{
    const label="표 "+(++tables),rows=Number(el.getAttribute("rowCnt")),cols=Number(el.getAttribute("colCnt"));
    const valid=(n:number)=>Number.isInteger(n)&&n>0;
    if(!valid(rows)||!valid(cols)||(cellsLeft-=rows*cols)<0)throw Error("TABLE_LIMIT");
    const cells:Cell[]=[],occupied=new Set<number>();
    for(const tr of children(el,"tr"))for(const tc of children(tr,"tc")){
      const pos=child(tc,"cellAddr"),span=child(tc,"cellSpan");
      const row=Number(pos?.getAttribute("rowAddr")??-1)+1,col=Number(pos?.getAttribute("colAddr")??-1)+1;
      const height=Number(span?.getAttribute("rowSpan")??1),width=Number(span?.getAttribute("colSpan")??1);
      if(![row,col,height,width].every(valid)||row+height-1>rows||col+width-1>cols)throw Error("BAD_CELL");
      for(let r=row;r<row+height;r++)for(let c=col;c<col+width;c++){
        const key=r*cols+c;
        if(occupied.has(key))throw Error("BAD_CELL");
        occupied.add(key);
      }
      const value=paragraph(label+" · "+row+"행 "+col+"열",children(tc,"subList").flatMap(l=>children(l,"p")));
      cells.push({row,col,rows:height,cols:width,value});
    }
    if(occupied.size!==rows*cols)throw Error("BAD_CELL");
    cells.sort((a,b)=>a.row-b.row||a.col-b.col);
    return {kind:"table",label,rows,cols,cells};
  }
  function picture(el:Element):Picture{
    const label="그림 "+(++figures);
    const ref=child(el,"img")?.getAttribute("binaryItemIDRef")??"";
    const name=images.get(ref),data=name&&files[name];
    const count=data?pngPixels(data):0;
    if(data&&count&&count<=pixels&&data.length<=shownBytes&&figures<=24){
      pixels-=count;
      shownBytes-=data.length;
      return {kind:"picture",label,png:data};
    }
    omitted.add(label+" ("+(!name?"본문 참조 확인 불가":!/\.png$/i.test(name)?"PNG 외 형식":"크기·형식 또는 개수 제한")+")");
    return {kind:"picture",label};
  }
  for(const name of sections){
    const section=parse(files[name]);
    for(const [tag,label] of Object.entries({header:"머리말",footer:"꼬리말",caption:"캡션",footNote:"각주",endNote:"미주",
      drawText:"글상자",equation:"수식",container:"묶은 개체",ole:"삽입 개체",memo:"메모",shapeComment:"개체 설명",
      rect:"도형",ellipse:"도형",arc:"도형",line:"도형",polygon:"도형",curve:"도형",chart:"차트",switch:"대체 콘텐츠"})){
      if(section.getElementsByTagNameNS("*",tag).length)omitted.add(label);
    }
    if(elements(section,"tc").some(c=>elements(c,"tbl").length||elements(c,"pic").length))omitted.add("셀 안의 표·그림");
    for(const p of children(section.documentElement,"p")){
      if(blocks.length>=3000)throw Error("SECTION_LIMIT");
      const objects=children(p,"run").flatMap(run=>Array.from(run.children).filter(o=>o.localName==="tbl"||o.localName==="pic"));
      const value=paragraph("본문 "+(body+1),[p]);
      if(value.text||!objects.length){body++;blocks.push(value);}
      for(const obj of objects){
        if(blocks.length>=3000)throw Error("SECTION_LIMIT");
        blocks.push(obj.localName==="tbl"?table(obj):picture(obj));
      }
    }
  }
  if(!blocks.length)throw Error("NO_BODY");
  return {blocks,omitted:[...omitted]};
}

export function plainPreview(lines:string[],reason:string):ComparisonDoc{
  return {plain:true,omitted:[reason,"표 구조·그림·글자 서식"],blocks:lines.map((text,i)=>({kind:"text",text,label:"추출 문구 "+(i+1),runs:[]}))};
}

export function formatLabel(p:Paragraph){
  const styles=new Set<string>();
  for(const r of p.runs){
    if(r.bold)styles.add("굵게");
    if(r.underline)styles.add("밑줄");
    if(r.italic)styles.add("기울임");
    if(r.size)styles.add(r.size+"pt");
    if(r.color&&r.color!=="#000000")styles.add(r.color);
  }
  return [...styles].join(" · ");
}

function formatKey(p:Paragraph){
  // Compare effective styles, independent of HWPX style IDs or run splits.
  const segments:{offset:number;style:string}[]=[];
  let offset=0;
  for(const r of p.runs){
    const style=[r.bold,r.underline,r.italic,r.size,r.color].join("/");
    if(segments.at(-1)?.style!==style)segments.push({offset,style});
    offset+=r.text.length;
  }
  return JSON.stringify(segments);
}

export function compareDocs(saved:ComparisonDoc,draft:ComparisonDoc){
  const plain=!!(saved.plain||draft.plain);
  const paragraphs=(doc:ComparisonDoc)=>{
    const result=new Map<string,Paragraph>();
    for(const block of doc.blocks){
      const values=block.kind==="text"?[block]:block.kind==="table"?block.cells.map(c=>c.value):[];
      for(const p of values){
        if(plain&&!p.text.trim())continue;
        result.set(plain?"추출 문구 "+(result.size+1):p.label,p);
      }
    }
    return result;
  };
  const a=paragraphs(saved),b=paragraphs(draft),changes:Change[]=[],summary:string[]=[];
  for(const label of new Set([...a.keys(),...b.keys()])){
    const before=a.get(label),after=b.get(label);
    const format=!!(!plain&&before&&after&&
      (before.text===after.text?formatKey(before)!==formatKey(after):formatLabel(before)!==formatLabel(after)));
    if(format||before?.text!==after?.text)changes.push({label,saved:before,draft:after,format});
  }
  if(!plain){
    const tables=(doc:ComparisonDoc)=>doc.blocks.filter(block=>block.kind==="table");
    const size=(t?:Table)=>t?t.rows+"행 "+t.cols+"열":"없음";
    const layout=(t:Table)=>t.cells.map(c=>[c.row,c.col,c.rows,c.cols].join(",")).join("/");
    const first=tables(saved),second=tables(draft);
    for(let i=0;i<Math.max(first.length,second.length);i++){
      const left=first[i],right=second[i];
      if(size(left)!==size(right))summary.push("표 "+(i+1)+" · "+size(left)+" → "+size(right));
      else if(layout(left)!==layout(right))summary.push("표 "+(i+1)+" · 셀 병합 범위 다름");
    }
    const pictures=(doc:ComparisonDoc)=>doc.blocks.filter(block=>block.kind==="picture");
    const prev=pictures(saved),next=pictures(draft);
    if(prev.length!==next.length)summary.push("본문 그림 참조 "+prev.length+"개 → "+next.length+"개");
    for(let i=0;i<Math.min(prev.length,next.length);i++){
      const left=prev[i].png,right=next[i].png;
      if(left&&right&&(left.length!==right.length||!left.every((byte,j)=>byte===right[j])))summary.push("그림 "+(i+1)+" · 이미지 파일 다름");
    }
    const formats=changes.filter(c=>c.format);
    if(formats.length)summary.push("글자 서식 차이 "+formats.length+"곳");
  }
  return {changes,summary,plain};
}
