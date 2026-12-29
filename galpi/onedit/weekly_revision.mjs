// Edit accepted text spans in place on a private copy. No style regeneration.
import {readFileSync, writeFileSync} from "node:fs";
import {HwpDocument, initSync} from "./engine.mjs";

initSync({module:readFileSync("engine.wasm")});
const {before, patches, expected} = JSON.parse(readFileSync("changes.json", "utf8"));

function locate(doc, lines) {
  const addresses = [];
  function record(text, path) {
    if (!text.trim()) return;
    if (text !== lines[addresses.length]) throw Error("Unexpected paragraph");
    addresses.push(path);
  }
  const tables = JSON.parse(doc.getControls()).filter(c => c.ctrlId === "tbl");
  for (let p=0; p<doc.getParagraphCount(0); ++p) {
    record(doc.getTextRange(0,p,0,doc.getParagraphLength(0,p)), [0,p]);
    for (const table of tables) {
      if (table.para !== p) continue;
      const prefix = [0,p,table.controlIndex];
      const {cellCount} = JSON.parse(doc.getTableDimensions(...prefix));
      for (let c=0; c<cellCount; ++c) {
        const count = doc.getCellParagraphCount(...prefix,c);
        for (let i=0; i<count; ++i) {
          const path = [...prefix,c,i];
          record(doc.getTextInCell(...path,0,doc.getCellParagraphLength(...path)), path);
        }
      }
    }
  }
  if (addresses.length !== lines.length) throw Error("Paragraph count");
  return addresses;
}

const open = bytes => HwpDocument.openExternalDocument(bytes, "hwpx");
const doc = open(readFileSync("review.hwpx"));
const addresses = locate(doc,before);
for (const [index, edits] of Object.entries(patches)) {
  const path = addresses[index], body = path.length === 2;
  for (const [start, end, text] of edits) {
    // Insert at the right edge first, so a highlighted number keeps the
    // original run's formatting even when all digits change.
    if (text) {
      if (body) doc.insertText(...path,end,text);
      else doc.insertTextInCell(...path,end,text);
    }
    if (end > start) {
      if (body) doc.deleteText(...path,start,end-start);
      else doc.deleteTextInCell(...path,start,end-start);
    }
  }
}
const output = doc.exportHwpx();
doc.free();
const check = open(output);
locate(check,expected);
if (!check.pageCount()) throw Error("Layout");
check.free();
writeFileSync("result.hwpx",output);
writeFileSync("result.json","{}");
