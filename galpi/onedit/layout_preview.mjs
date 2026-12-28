import {readFileSync, writeFileSync} from "node:fs";
import {HwpDocument, initSync} from "./engine.mjs";

initSync({module:readFileSync("engine.wasm")});
const doc = HwpDocument.openExternalDocument(readFileSync("input.hwpx"), "hwpx");
const page = Number(process.argv[2]);
const count = doc.pageCount();
if (!(page >= 0 && page < count)) throw Error("page");
const {width,height} = JSON.parse(doc.getPageInfo(page));
const positions = new Map(JSON.parse(readFileSync("positions.json")).map(
  ([address,id,text])=>[JSON.stringify(address), {id,text}]));
const lines = [];
for (const run of JSON.parse(doc.getPageTextLayout(page)).runs) {
  const {secIdx, parentParaIdx, paraIdx, cellPath, x,y,w,h,text} = run;
  if (parentParaIdx != null && !cellPath?.length) continue;
  const path = (cellPath??[]).map(c=>[c.controlIndex,c.cellIndex,c.cellParaIndex]);
  const pos = positions.get(JSON.stringify([secIdx,parentParaIdx??paraIdx,...path]));
  if (!pos || !(w>0 && h>0) || x<0 || y<0 || x>=width || y>=height) continue;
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
const svg = Buffer.from(doc.renderPageSvg(page));
if (svg.length>12*1024*1024 || lines.length>4096) throw Error("size");
writeFileSync("result.json", JSON.stringify({page,count,width,height,lines,svg:svg.toString("base64")}));
doc.free();
