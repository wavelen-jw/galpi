// Edit accepted text spans in place on a private copy. No style regeneration.
import {readFileSync, writeFileSync} from "node:fs";
import {HwpDocument, initSync} from "./engine.mjs";

initSync({module:readFileSync("engine.wasm")});
const {before, patches, expected, donors, rows} = JSON.parse(readFileSync("changes.json", "utf8"));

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
// Use the reviewed document's own styles. No copied text, controls or packaging.
for (const [i, source] of donors.entries()) {
  const donor = addresses[source];
  const p = doc.getParagraphCount(0);
  doc.splitParagraph(0,p-1,doc.getParagraphLength(0,p-1));
  doc.insertText(0,p,0,expected[before.length+i]);
  doc.applyStyle(0,p,JSON.parse(doc.getStyleAt(...donor)).id);
  doc.setParaShapeId(0,p,JSON.parse(doc.getParaPropertiesAt(...donor)).paraShapeId);
  doc.setCharShapeId(0,p,0,doc.getParagraphLength(0,p),JSON.parse(doc.getCharPropertiesAt(...donor,0)).charShapeId);
}

// Only the simple two-column plan table supported by weekly_plan.mjs.
// Native row insertion carries the previous row's cell and text properties.
function appendRows() {
  const tables = JSON.parse(doc.getControls()).filter(c => c.ctrlId === "tbl");
  if (tables.length !== 1 || addresses.at(-1)?.length !== 5) throw Error("Unexpected table");
  const table = [0,tables[0].para,tables[0].controlIndex];
  const {rowCount,colCount,cellCount} = JSON.parse(doc.getTableDimensions(...table));
  if (rowCount < 2 || colCount !== 2 || cellCount !== rowCount*2) throw Error("Irregular table");
  const label = c => doc.getTextInCell(...table,c,0,0,doc.getCellParagraphLength(...table,c,0)).trim();
  if (!/^(업무|사업|과제|항목)(명)?$/.test(label(0)) ||
      !/^(주요|세부|추진|업무|차주|다음\s*주)?\s*(내용|계획|일정)$/.test(label(1))) throw Error("Unknown labels");
  function face(d,c,p) {
    const path = [...table,c,p];
    return [JSON.parse(d.getCellStyleAt(...path)).id, JSON.parse(d.getCellParaPropertiesAt(...path)).paraShapeId,
            JSON.parse(d.getCellCharPropertiesAt(...path,0)).charShapeId].join("/");
  }
  const props = Array.from({length:cellCount},(_,c)=>doc.getCellProperties(...table,c));
  const styles = [face(doc,cellCount-2,0),face(doc,cellCount-1,0)];
  let index = before.length;
  for (const [i,count] of rows.entries()) {
    doc.insertTableRow(...table,rowCount+i-1,true);
    for (const [col,length] of [1,count].entries()) {
      const cell = [...table,cellCount+i*2+col];
      for (let p=0; p<length; ++p) {
        if (p) doc.splitParagraphInCell(...cell,p-1,doc.getCellParagraphLength(...cell,p-1));
        doc.insertTextInCell(...cell,p,0,expected[index++]);
      }
    }
  }
  // Inserting content can expand a new cell. Only the engine's pre-export
  // height may differ from its donor. Every original cell stays unchanged.
  const cells = cellCount + 2*rows.length;
  for (let c=cellCount; c<cells; ++c) {
    const donor = JSON.parse(props[cellCount-2+c%2]);
    const current = doc.getCellProperties(...table,c);
    const next = JSON.parse(current);
    if (!Number.isSafeInteger(next.height) || !Number.isSafeInteger(donor.height) ||
        next.height <= 0 || next.height < donor.height ||
        JSON.stringify({...donor,height:next.height}) !== JSON.stringify(next))
      throw Error("New cell formatting changed");
    props.push(current);
  }
  return checked => {
    const dims = JSON.parse(checked.getTableDimensions(...table));
    if (dims.rowCount!==rowCount+rows.length || dims.cellCount!==cells || dims.colCount!==2) throw Error("Rows");
    for (let c=0; c<cells; ++c) {
      if (checked.getCellProperties(...table,c)!==props[c]) throw Error("Cell formatting changed");
      if (c<cellCount) continue;
      const length = c%2 ? rows[Math.floor(c/2)-rowCount] : 1;
      if (checked.getCellParagraphCount(...table,c)!==length) throw Error("Cell paragraphs");
      for (let p=0; p<length; ++p)
        if (face(checked,c,p)!==styles[c%2]) throw Error("Table paragraph formatting changed");
    }
  };
}
const checkRows = rows.length ? appendRows() : null;
const output = doc.exportHwpx();
doc.free();
const check = open(output);
locate(check,expected);
checkRows?.(check);
if (!check.pageCount()) throw Error("Layout");
check.free();
writeFileSync("result.hwpx",output);
writeFileSync("result.json","{}");
