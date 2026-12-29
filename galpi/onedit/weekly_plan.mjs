// Only transfer formatting and known structural labels. Never copy the old
// document, its package metadata, private comments or previous paragraphs.
import {existsSync, readFileSync, writeFileSync} from "node:fs";
import {HwpDocument, initSync} from "./engine.mjs";

initSync({module: readFileSync("engine.wasm")});
const plan = JSON.parse(readFileSync("plan.json", "utf8"));
const open = bytes => HwpDocument.openExternalDocument(bytes, "hwpx");
const json = JSON.stringify;
const subset = (record, keys) => Object.fromEntries(keys.map(k => [k, record[k]]));

function style(doc, index, cell) {
  const body = cell === undefined;
  const char = JSON.parse(body ? doc.getCharPropertiesAt(0,index,0) : doc.getCellCharPropertiesAt(0,index,0,cell,0,0));
  const para = JSON.parse(body ? doc.getParaPropertiesAt(0,index) : doc.getCellParaPropertiesAt(0,index,0,cell,0));
  const format = subset(para, ["alignment","lineSpacingType","keepWithNext","keepLines"]);
  for (const key of ["marginLeft","marginRight","indent","spacingBefore","spacingAfter","lineSpacing"])
    format[key] = para[key+"Units"];
  return {char:subset(char, ["fontFamily","fontSize","bold","italic","textColor","ratios","spacings"]), para:format};
}

function tableStyle(doc, index) {
  const {rowCount,colCount,cellCount} = JSON.parse(doc.getTableDimensions(0,index,0));
  if (rowCount < 2 || colCount !== 2 || cellCount !== rowCount*2) return;
  const labels = [0,1].map(i => doc.getTextInCell(0,index,0,i,0,0,doc.getCellParagraphLength(0,index,0,i,0)).trim());
  if (!/^(업무|사업|과제|항목)(명)?$/.test(labels[0]) ||
      !/^(주요|세부|추진|업무|차주|다음\s*주)?\s*(내용|계획|일정)$/.test(labels[1])) return;
  const cells = [0,1,2,3].map(i => {
    const props = JSON.parse(doc.getCellProperties(0,index,0,i));
    return {...style(doc,index,i), props:subset(props, ["width","verticalAlign","paddingLeft","paddingRight",
      "paddingTop","paddingBottom","borderLeft","borderRight","borderTop","borderBottom","fillType","fillColor"])};
  });
  return {labels,cells};
}

function inspect(doc) {
  const tables = JSON.parse(doc.getControls()).filter(c => c.ctrlId === "tbl");
  const result = {page:doc.getPageDef(0)};
  if (tables.length) {
    if (tables.length !== 1 || tables[0].controlIndex !== 0) return;
    result.table = tableStyle(doc,tables[0].para);
    if (!result.table) return;
  }
  for (let i=0; i<(tables[0]?.para ?? doc.getParagraphCount(0)); i++) {
    const text = doc.getTextRange(0,i,0,doc.getParagraphLength(0,i)).trim();
    if (!text) continue;
    const mark = /^([□■ㅁ○◦ㅇ●•-])\s/.exec(text)?.[1];
    if (mark) {
      const kind = "□■ㅁ".includes(mark) ? "heading" : "detail";
      result[kind] ??= {...style(doc,i),mark};
    } else if (!result.title) result.title = style(doc,i);
    else if (!result.heading && /\d/.test(text)) result.period ??= style(doc,i);
  }
  if (result.table || (result.heading && result.detail)) return result;
}

const defaults = {
  title:{char:{fontFamily:"맑은 고딕",fontSize:2200,bold:true,textColor:"#163859"},
         para:{alignment:"center"}},
  period:{char:{fontFamily:"맑은 고딕",fontSize:1300,textColor:"#36516a"},
          para:{alignment:"center",spacingBefore:600,spacingAfter:1200}},
  heading:{mark:"□",char:{fontFamily:"맑은 고딕",fontSize:1600,bold:true},
           para:{spacingBefore:3000,indent:-4000,keepWithNext:true}},
  detail:{mark:"○",char:{fontFamily:"함초롬바탕",fontSize:1500},
          para:{marginLeft:2400,indent:-4000,spacingBefore:2000}}
};

function generate(template) {
  const format = {...defaults,...template};
  const doc = HwpDocument.createEmpty();
  doc.createBlankDocument();
  if (template) doc.setPageDef(0,template.page);
  const chars = ({fontFamily,...props}) => json({...props,fontId:doc.findOrCreateFontId(fontFamily)});
  const lines = [];
  function append(text, face) {
    const i = lines.length;
    if (i) doc.splitParagraph(0,i-1,doc.getParagraphLength(0,i-1));
    doc.insertText(0,i,0,text);
    lines.push({i,text,face});
  }
  append(plan.title,format.title);
  append(plan.period,format.period);
  const cells = [];
  if (format.table) {
    const table = format.table;
    doc.splitParagraph(0,1,doc.getParagraphLength(0,1));
    doc.createTable(0,2,0,plan.tasks.length+1,2);
    function fill(cell, values) {
      const face = table.cells[cell < 2 ? cell : 2 + cell%2];
      doc.setCellProperties(0,2,0,cell,json(face.props));
      for (const [p,text] of values.entries()) {
        if (p) doc.splitParagraphInCell(0,2,0,cell,p-1,doc.getCellParagraphLength(0,2,0,cell,p-1));
        doc.insertTextInCell(0,2,0,cell,p,0,text);
        const len = doc.getCellParagraphLength(0,2,0,cell,p);
        doc.applyCharFormatInCell(0,2,0,cell,p,0,len,chars(face.char));
        doc.applyParaFormatInCell(0,2,0,cell,p,json(face.para));
        cells.push({cell,p,text});
      }
    }
    fill(0,[table.labels[0]]);
    fill(1,[table.labels[1]]);
    for (const [i,task] of plan.tasks.entries()) {
      fill(2+i*2,[task.title]);
      fill(3+i*2,task.details);
    }
  } else {
    for (const task of plan.tasks) {
      append(format.heading.mark+" "+task.title,format.heading);
      for (const item of task.details) append(format.detail.mark+" "+item,format.detail);
    }
  }
  // Style independently after insertion so the end of one line cannot set
  // the typing style for the next paragraph.
  for (const {i,face} of lines) {
    doc.applyCharFormat(0,i,0,doc.getParagraphLength(0,i),chars(face.char));
    doc.applyParaFormat(0,i,json(face.para));
  }
  const bytes = doc.exportHwpx();
  doc.free();
  const result = open(bytes);
  if (!result.pageCount()) throw Error("Open");
  for (const {i,text} of lines)
    if (result.getTextRange(0,i,0,result.getParagraphLength(0,i)) !== text) throw Error("Paragraph");
  for (const {cell,p,text} of cells)
    if (result.getTextInCell(0,2,0,cell,p,0,result.getCellParagraphLength(0,2,0,cell,p)) !== text)
      throw Error("Cell");
  result.free();
  return bytes;
}

let output;
if (existsSync("previous.hwpx")) {
  try {
    const previous = open(readFileSync("previous.hwpx"));
    const template = inspect(previous);
    previous.free();
    if (template) output = generate(template);
  } catch {
    // Unsupported prior layout. Regenerate from the approved manuscript.
  }
}
writeFileSync("result.hwpx",output ?? generate());
writeFileSync("result.json",json({reused:!!output}));
