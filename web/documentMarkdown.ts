import {expectedSymbols} from "./previewSymbols";
import { editorCellBreaks, foldCellBreaks, tableBoundaries } from "./tableMarkdown";
import { reportParagraphs } from "./referenceMarkdown";
import gfm from "remark-gfm";
import parse from "remark-parse";
import { unified } from "unified";
import type { Prepared } from "onedit-ai-host-sdk";

// Match the Markdown dialect of Body for preflight and fallback.
const reader = unified().use(parse).use(gfm);
const shape = (tree:unknown) => JSON.stringify(tree, (key, value) => key === "position" ? undefined : value);

// Check actual GFM nodes, so escaped tags, inline code and table pipes
// aren't mistaken for unsupported block syntax.
export function documentStructure(text:string) {
  const body=reportParagraphs(editorCellBreaks(tableBoundaries(text)));
  if(!/\[[ xX]\]/.test(body))return body;
  // Rewrite only parsed GFM task markers, never examples inside code.
  const edits:{at:number;mark:string}[]=[];
  function visit(node:import("mdast").Nodes){
    if(node.type==="listItem" && typeof node.checked==="boolean" && node.position){
      const start=node.position.start.offset!;
      const prefix=body.slice(start,node.position.end.offset).match(/^(?:[-+*]|\d+[.)])[ \t]+(?=\[[ xX]\])/);
      if(prefix)edits.push({at:start+prefix[0].length,mark:node.checked?"☑":"☐"});
    }
    if("children" in node)node.children.forEach(visit);
  }
  visit(reader.parse(body));
  let cursor=0;
  return edits.map(({at,mark})=>{const part=body.slice(cursor,at)+mark;cursor=at+3;return part;}).join("")+body.slice(cursor);
}

export function conversionIssue(text:string) {
  if (!/[<\x60~]|^(?: {4}|\t)/m.test(text)) return "";
  type Node = {type:string; children?:Node[]};
  const nodes: Node[] = [...reader.parse(foldCellBreaks(documentStructure(text))).children];
  while(nodes.length) {
    const node=nodes.pop()!;
    if(node.type==="code") return "코드 블록은 한글 문서로 열 수 없습니다. 답변을 복사하거나 MD 파일로 내려받으세요.";
    if(node.type==="html") return "HTML 태그가 포함된 답변은 한글 문서로 열 수 없습니다. 태그 없이 작성하거나 답변을 복사하세요.";
    if(node.children) nodes.push(...node.children);
  }
  return "";
}

// Preserve an explicit Markdown line break when checking the prepared text.
// Raw HTML and embedded objects cannot be projected as ordinary prose.
function proseText(node:ReturnType<typeof reader.parse>["children"][number],source?:string):string {
  if(source && node.type==="text" && node.position &&
      source.slice(node.position.start.offset,node.position.end.offset)===node.value)return expectedSymbols(node.value);
  if (node.type==="text" || node.type==="inlineCode") return node.value;
  if (node.type==="break") return "\n";
  if ("children" in node) return node.children.map(child=>proseText(child,source)).join("");
  throw Error("INVALID_SPEC");
}

function proseQuotes(source:string,compare=false) {
  const paragraphs:string[] = [];
  if (!/^ {0,3}>/m.test(source)) return { markdown:source, paragraphs };
  const lines=source.split("\n"), root=reader.parse(source);
  const expected:typeof root.children=[];
  for (const node of root.children) {
    if (node.type!=="blockquote") {
      expected.push(node);
      continue;
    }
    if (!node.position || !node.children.length || node.children.some(p=>p.type!=="paragraph"))
      throw Error("editor_quote_structure");
    const start=node.position.start.line-1, end=node.position.end.line-1;
    for (let i=start; i<=end; i++) lines[i]=lines[i].replace(/^ {0,3}>[ \t]?/, "");
    // Keep neighboring paragraphs distinct, including lazy continuation lines.
    if (lines[start-1]?.trim()) lines[start]="\n"+lines[start];
    if (lines[end+1]?.trim()) lines[end]+="\n";
    expected.push(...node.children);
    for (const paragraph of node.children) paragraphs.push(proseText(paragraph,compare?source:undefined));
  }
  const markdown=lines.join("\n");
  // A list, setext heading, table or inline mark may acquire a different
  // meaning out of its original container. Reject that projection.
  if (paragraphs.length && shape(reader.parse(markdown).children)!==shape(expected))
    throw Error("editor_quote_structure");
  return { markdown, paragraphs };
}

export function documentFallback(source:string) {
  if (/^ {0,3}(?:`{3}|~{3})/m.test(source)) return;
  const prose=proseQuotes(source.replace(/\r\n?/g,"\n"));
  // Retain the existing literal rendering for isolated thematic breaks.
  const markers:string[]=[];
  const markdown=prose.markdown.split("\n").map((line,i,lines)=>{
    if (!/^(?:\*{3,}|-{3,}|_{3,})$/.test(line) || lines[i-1]?.trim() || lines[i+1]?.trim()) return line;
    markers.push(line);
    return line.replace(/./g,"\\$&");
  }).join("\n");
  if (!markers.length && !prose.paragraphs.length) return;
  if (new TextEncoder().encode(markdown).byteLength>524288) throw Error("editor_too_long");
  return {markdown, markers, paragraphs:prose.paragraphs};
}

export function verifyFallback(copy:NonNullable<ReturnType<typeof documentFallback>>, blocks:Prepared["blocks"],symbolSource?:string) {
  const text=blocks.flatMap(b=>b.kind==="paragraph" ? [b.text] : []);
  const visible=text.filter(t=>/^(?:\*{3,}|-{3,}|_{3,})$/.test(t));
  if (copy.markers.length && (visible.length!==copy.markers.length || copy.markers.some((s,i)=>s!==visible[i])))
    throw Error("INVALID_SPEC");
  const flat=(s:string)=>s.trim().replace(/\s+/g," ");
  let cursor=0;
  // Re-read the original quote nodes so code and escaped delimiters stay literal.
  const paragraphs=symbolSource?proseQuotes(symbolSource.replace(/\r\n?/g,"\n"),true).paragraphs:copy.paragraphs;
  if(paragraphs.length!==copy.paragraphs.length)throw Error("editor_quote_structure");
  for (const p of paragraphs) {
    const check=flat(p);
    while (cursor<text.length && flat(text[cursor])!==check) cursor++;
    if (!check || cursor===text.length) throw Error("editor_quote_structure");
    cursor++;
  }
}

// A rejected ordinary Markdown preview may still fit the SDK's simpler block
// styles. Never send HTML, hidden link destinations or deleted text as facts.
type Spec = import("onedit-ai-host-sdk").HostDocumentSpec;
type Node = ReturnType<typeof reader.parse>["children"][number];
function inline(n:Node):string {
  if(n.type==="text" || n.type==="inlineCode")return n.value;
  if(n.type==="break")return "\n";
  if(["paragraph","heading","tableCell","strong","emphasis"].includes(n.type) && "children" in n)
    return n.children.map(inline).join("");
  throw Error("INVALID_SPEC");
}

// Preserve line-oriented correspondence as separate editable paragraphs.
export function plainDocument(source:string):Spec|undefined {
  const nodes=reader.parse(source).children;
  // Concatenate the actual inline nodes. A code span is not a word boundary.
  // Leave formulas, escapes and multiline code with the Markdown importer.
  if (!nodes.length || nodes.some(n=>n.type!=="paragraph" || n.children.some(c=>{
    if(c.type!=="inlineCode")return c.type!=="text" && c.type!=="break";
    return /[$\\]/.test(c.value) || c.position?.start.line!==c.position?.end.line;
  }))) return;
  const lines=nodes.flatMap(n=>inline(n).split("\n")).filter(s=>s.trim());
  if (!lines.length) return;
  return {templateId:"public-report",templateVersion:"1",
    blocks:lines.map(text=>({kind:"paragraph",styleId:"body",text}))};
}

export function basicReport(source:string):Spec {
  // Keep numeric ranges and dotted dates literal. Otherwise GFM may turn
  // two ranges into a deletion, or a date after a bullet into nested lists.
  source=source.replace(/(?<=\d)~(?=\d)/g,"\\~")
    .replace(/^( *)([-*+] +)(\d{4})\.(?= +\d{1,2}\.)/gm,"$1$2$3\\.");
  const blocks:Spec["blocks"]=[];
  const paragraph=(text:string)=>blocks.push({kind:"paragraph",styleId:"body",text});
  function append(n:Node) {
    if(n.type==="heading") {
      blocks.push({kind:"heading",styleId:blocks.length?"subtitle":"title",text:inline(n)});
    } else if(n.type==="paragraph") {
      for(const line of inline(n).split("\n"))paragraph(line.trim());
    } else if(n.type==="thematicBreak" && n.position) {
      paragraph(source.slice(n.position.start.offset,n.position.end.offset));
    } else if(n.type==="list") {
      for(const item of n.children) {
        if(item.checked!=null || !item.position || item.children[0]?.type!=="paragraph")throw Error("INVALID_SPEC");
        const label=source.slice(item.position.start.offset,item.children[0].position?.start.offset);
        if(!/^(?:[-*+]|\d+[.)]) +$/.test(label))throw Error("INVALID_SPEC");
        paragraph(label+inline(item.children[0]).replace(/\n/g," "));
        for(const sub of item.children.slice(1)) {
          if(sub.type!=="list")throw Error("INVALID_SPEC");
          append(sub);
        }
      }
    } else if(n.type==="table") {
      // Preserve a validated GFM cell break when falling back to a spec.
      // No attributes, arbitrary HTML, or breaks outside a cell.
      const rows=n.children.map(r=>r.children.map(cell=>cell.children.map(part=>
        part.type==="html" && /^<br[ \t]*\/?>$/i.test(part.value) ? "\n" : inline(part)).join("")));
      if(rows.some(r=>r.length!==rows[0].length))throw Error("INVALID_SPEC");
      blocks.push({kind:"table",styleId:"table",rows});
    } else throw Error("INVALID_SPEC");
  }
  for(const n of reader.parse(source).children)append(n);
  if(!blocks.some(b=>b.kind==="table"))throw Error("INVALID_SPEC");
  return {templateId:"public-report",templateVersion:"1",blocks};
}

export function verifyBasic(spec:Spec, blocks:Prepared["blocks"]) {
  if(spec.blocks.length!==blocks.length || spec.blocks.some((b,i)=>{
    const out=blocks[i];
    if(b.kind==="table" && "rows" in b)
      return out.kind!=="table" || !("rows" in out) || JSON.stringify(b.rows)!==JSON.stringify(out.rows);
    if(b.kind==="heading" && b.styleId==="subtitle" && out.kind==="paragraph" && out.text==="□ "+b.text)return false;
    return !("text" in b) || out.kind!=="paragraph" || b.text!==out.text;
  }))throw Error("editor_preview_changed");
}


// Preserve the header/value association if the editor rejects the table
// layout too. Every row remains visible for review. No automatic commit.
export function rowsAsText(spec:Spec):Spec {
  const blocks:Spec["blocks"]=[];
  for(const b of spec.blocks) {
    if(b.kind!=="table"){blocks.push(b);continue;}
    if(!("rows" in b) || b.rows.length<2)throw Error("INVALID_SPEC");
    const [head,...rows]=b.rows;
    if(head.some(s=>!s.trim()) || new Set(head).size!==head.length)throw Error("INVALID_SPEC");
    for(const row of rows) {
      const text=row.map((value,i)=>head[i]+"  "+value).join("  |  ");
      blocks.push({kind:"paragraph",styleId:"body",text:text.trimEnd()});
    }
  }
  return {...spec,blocks};
}
