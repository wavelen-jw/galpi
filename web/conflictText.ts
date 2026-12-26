import {unzipSync} from "fflate";

// Only the trusted editor's current HWPX export. The file never leaves this tab.
// Text order supports manual comparison only. It is not an edit address.
export function conflictText(bytes:ArrayBuffer){
  let budget=8*1024*1024;
  const sections=unzipSync(new Uint8Array(bytes),{filter(entry){
    if(!/^Contents\/section\d+\.xml$/.test(entry.name))return false;
    budget-=entry.originalSize;
    if(budget<0)throw Error("SECTION_LIMIT");
    return true;
  }});
  const lines:string[]=[];
  let left=240000;
  for(const name of Object.keys(sections).sort((a,b)=>a.localeCompare(b,"en",{numeric:true}))){
    const xml=new TextDecoder().decode(sections[name]);
    if(xml.includes("<!DOCTYPE"))throw Error("BAD_XML");
    const doc=new DOMParser().parseFromString(xml,"application/xml");
    if(doc.querySelector("parsererror"))throw Error("BAD_XML");
    for(const para of Array.from(doc.getElementsByTagNameNS("*","p"))){
      const text=Array.from(para.children).filter(el=>el.localName==="run")
        .flatMap(run=>Array.from(run.children).filter(el=>el.localName==="t").map(el=>el.textContent)).join("");
      for(const line of text.split(/\r?\n/)){
        if(!line.trim())continue;
        left-=line.length;
        if(left<0||lines.length>=3000)return {lines,cut:true};
        lines.push(line);
      }
    }
  }
  if(!lines.length)throw Error("EMPTY_EXPORT");
  return {lines,cut:false};
}
