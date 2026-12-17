import gfm from "remark-gfm";
import parse from "remark-parse";
import { unified } from "unified";
import type { Prepared } from "onedit-ai-host-sdk";

// Match the Markdown dialect of Body. This path runs only after the editor
// rejects a document. Never edit the stored answer or strip arbitrary '>'s.
const reader = unified().use(parse).use(gfm);
const shape = (tree:unknown) => JSON.stringify(tree, (key, value) => key === "position" ? undefined : value);

// Preserve an explicit Markdown line break when checking the prepared text.
// Raw HTML and embedded objects cannot be projected as ordinary prose.
function proseText(node:ReturnType<typeof reader.parse>["children"][number]):string {
  if (node.type==="text" || node.type==="inlineCode") return node.value;
  if (node.type==="break") return "\n";
  if ("children" in node) return node.children.map(proseText).join("");
  throw Error("INVALID_SPEC");
}

function proseQuotes(source:string) {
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
    for (const paragraph of node.children) paragraphs.push(proseText(paragraph));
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

export function verifyFallback(copy:NonNullable<ReturnType<typeof documentFallback>>, blocks:Prepared["blocks"]) {
  const text=blocks.flatMap(b=>b.kind==="paragraph" ? [b.text] : []);
  const visible=text.filter(t=>/^(?:\*{3,}|-{3,}|_{3,})$/.test(t));
  if (copy.markers.length && (visible.length!==copy.markers.length || copy.markers.some((s,i)=>s!==visible[i])))
    throw Error("INVALID_SPEC");
  const flat=(s:string)=>s.trim().replace(/\s+/g," ");
  let cursor=0;
  for (const p of copy.paragraphs) {
    const check=flat(p);
    while (cursor<text.length && flat(text[cursor])!==check) cursor++;
    if (!check || cursor===text.length) throw Error("editor_quote_structure");
    cursor++;
  }
}
