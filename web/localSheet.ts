// The host parses values only. No external relationships, macros, links or formulas are evaluated.
export type Grid={rows:string[][];sheets:string[]};
function check(ok:unknown,message="표 파일의 구조와 크기를 확인하세요."):asserts ok{
  if(!ok)throw Error(message);
}
function cell(v:string){
  check(v.length<=6000&&!v.includes("\0"),"셀은 6,000자까지 지원합니다.");
  return v;
}
function csv(raw:ArrayBuffer){
  let text:string;
  try{text=new TextDecoder("utf-8",{fatal:true}).decode(raw);}
  catch{text=new TextDecoder("euc-kr",{fatal:true}).decode(raw);}
  const rows:string[][]=[];
  let row:string[]=[],value="",quoted=false,closed=false;
  for(let i=0;i<=text.length;i++){
    const c=text[i];
    if(quoted){
      if(c==='"'){
        if(text[i+1]==='"'){value+='"';i++;}
        else{quoted=false;closed=true;}
      }else value+=c;
    }else if(c===","||c==="\r"||c==="\n"||c===undefined){
      if(c===undefined&&!row.length&&!value&&!closed)break;
      check(row.length<40&&rows.length<2001);
      row.push(cell(value));value="";closed=false;
      if(c!==","){rows.push(row);row=[];}
      if(c==="\r"&&text[i+1]==="\n")i++;
    }else{
      check(!closed);
      if(c==='"'){check(!value);quoted=true;}else value+=c;
    }
  }
  check(!quoted,"CSV 따옴표를 확인하세요.");
  return rows;
}
const all=(node:Document|Element,name:string)=>Array.from(node.getElementsByTagNameNS("*",name));
const attr=(e:Element,k:string)=>e.getAttribute(k)??"";
const yes=(v:string)=>/^(true|1)$/i.test(v);
function coordinate(s:string){
  const m=/^([A-Z]{1,2})([1-9]\d{0,3})$/.exec(s);
  check(m);
  const col=[...m[1]].reduce((a,c)=>26*a+c.charCodeAt(0)-64,0);
  check(col<=40&&Number(m[2])<=2001,"머리글 포함 2,001행·40열까지 지원합니다.");
  return [Number(m[2])-1,col-1];
}
function checksum(bytes:Uint8Array){
  let crc=0xffffffff;
  for(const b of bytes){
    crc^=b;
    for(let i=0;i<8;i++)crc=(crc>>>1)^((crc&1)?0xedb88320:0);
  }
  return (~crc)>>>0;
}
async function xmlReader(raw:ArrayBuffer){
  const view=new DataView(raw), u=(n:number)=>view.getUint16(n,true),d=(n:number)=>view.getUint32(n,true);
  let end=raw.byteLength-22;
  while(end>=0&&d(end)!==0x06054b50)end--;
  check(end>=0&&u(end+10)<=200);
  let at=d(end+16),total=0;
  const entries=new Map<string,number>();
  for(let n=0;n<u(end+10);n++){
    check(d(at)===0x02014b50&&!(u(at+8)&1));
    const name=new TextDecoder().decode(raw.slice(at+46,at+46+u(at+28)));
    total+=d(at+24);
    check(total<=12000000&&!entries.has(name));
    entries.set(name,at);
    at+=46+u(at+28)+u(at+30)+u(at+32);
  }
  return async(name:string,optional=false)=>{
    const i=entries.get("xl/"+name);
    if(i===undefined&&optional)return document.implementation.createDocument(null,"empty");
    check(i!==undefined);
    const local=d(i+42),start=local+30+u(local+26)+u(local+28);
    check(d(local)===0x04034b50&&[0,8].includes(u(i+10))&&start+d(i+20)<=end);
    const source=new Blob([raw.slice(start,start+d(i+20))]).stream();
    const reader=(u(i+10)===8?source.pipeThrough(new DecompressionStream("deflate-raw")):source).getReader();
    const bytes=new Uint8Array(d(i+24));
    let offset=0;
    try{
      for(;;){
        const {done,value}=await reader.read();
        if(done)break;
        check(offset+value.length<=bytes.length);
        bytes.set(value,offset);offset+=value.length;
      }
    }finally{await reader.cancel();}
    check(offset===bytes.length&&checksum(bytes)===d(i+16),"손상된 시트입니다. 원본에서 다시 저장하세요.");
    const text=new TextDecoder("utf-8",{fatal:true}).decode(bytes);
    check(!/<!DOCTYPE|<!ENTITY/i.test(text));
    const xml=new DOMParser().parseFromString(text,"application/xml");
    check(!all(xml,"parsererror").length);
    return xml;
  };
}
export async function readLocalSheet(file:File,index:number):Promise<Grid>{
  const raw=await file.arrayBuffer();
  if(/\.csv$/i.test(file.name))return {sheets:["CSV"],rows:csv(raw)};
  check(/\.xlsx$/i.test(file.name),"XLSX 또는 CSV 파일을 선택하세요.");
  const xml=await xmlReader(raw);
  const book=await xml("workbook.xml"),rels=await xml("_rels/workbook.xml.rels");
  const sheets=all(book,"sheet").filter(s=>!attr(s,"state")||attr(s,"state")==="visible");
  check(sheets[index],"표시 가능한 시트가 없습니다.");
  const id=sheets[index].getAttributeNS("http://schemas.openxmlformats.org/officeDocument/2006/relationships","id");
  const link=all(rels,"Relationship").find(e=>attr(e,"Id")===id);
  check(link&&!attr(link,"TargetMode").includes("External"));
  const path=attr(link,"Target").replace(/^\/xl\//,"");
  check(/^worksheets\/[\w.-]+\.xml$/.test(path));
  const sheet=await xml(path);
  check(!["row","col"].some(k=>all(sheet,k).some(e=>yes(attr(e,"hidden")))),"숨긴 행·열을 제거한 사본을 선택하세요.");
  check(!all(sheet,"f").length,"수식은 값만 복사한 사본을 사용하세요.");
  const strings=all(await xml("sharedStrings.xml",true),"si").map(s=>s.textContent??"");
  const styles=await xml("styles.xml",true);
  const formats=new Map(all(styles,"numFmt").map(e=>[attr(e,"numFmtId"),attr(e,"formatCode")]));
  const xf=all(styles,"cellXfs")[0];
  const ids=xf?all(xf,"xf").map(e=>attr(e,"numFmtId")):[];
  const epoch=yes(all(book,"workbookPr")[0]?.getAttribute("date1904")??"");
  const rows:string[][]=[];
  let chars=0;
  for(const c of all(sheet,"c")){
    const [r,j]=coordinate(attr(c,"r"));
    while(rows.length<=r)rows.push([]);
    const row=rows[r],type=attr(c,"t");
    while(row.length<=j)row.push("");
    let v=all(c,"v")[0]?.textContent??"";
    check(type!=="e","오류 셀을 수정하세요.");
    if(type==="s"){check(strings[Number(v)]!==undefined);v=strings[Number(v)];}
    else if(type==="inlineStr")v=all(c,"is")[0]?.textContent??"";
    else if(v&&(type==="n"||!type)){
      const code=ids[Number(attr(c,"s"))],format=formats.get(code)??"";
      if(/^(14|15|16|17|22)$/.test(code)||/y+[^a-z]*m|m+[^a-z]*d/i.test(format)){
        const serial=Number(v);
        check(Number.isInteger(serial)&&serial>=0&&serial<3000000&&(epoch||serial!==60),"날짜와 시간 형식을 확인하세요.");
        v=new Date((serial-(epoch?24107:serial<60?25568:25569))*86400000).toISOString().slice(0,10);
      }else if(format.includes("%")||code==="9"||code==="10")v=Number((Number(v)*100).toPrecision(14))+"%";
      else if(/^0{2,40}$/.test(format))v=v.padStart(format.length,"0");
    }
    chars+=v.length;check(chars<=2000000);
    row[j]=cell(v);
  }
  return {rows,sheets:sheets.map(s=>attr(s,"name"))};
}
