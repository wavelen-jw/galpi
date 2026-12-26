import { literalMarkdown } from "./literalMarkdown";
import Markdown from "react-markdown";
import gfm from "remark-gfm";
import type { Root, ElementContent } from "hast";
import { citationSpans, type CitationScope } from "./citations";

// A numbered heading immediately followed by a pipe table is parsed as one
// list item. Split it only for an unambiguous, unindented GFM table.
function tableBoundaries(text:string) {
  if (!text.includes("|")) return text;
  const lines=text.split("\n");
  let fence="";
  const cells=(line:string)=>/^\|[^\\\x60]+\|\s*$/.test(line) ? line.trimEnd().slice(1,-1).split("|") : [];
  return lines.map((line,i)=>{
    const marker=line.match(/^ {0,3}(\x60{3,}|~{3,})/)?.[1];
    if (fence || marker) {
      if (!fence) fence=marker!;
      else if (marker?.startsWith(fence) && line.trim()===marker) fence="";
      return line;
    }
    if (!/^ {0,3}\d{1,9}[.)][ \t]+\S/.test(line) || i+3>=lines.length) return line;
    const heads=cells(lines[i+1]), divider=cells(lines[i+2]), row=cells(lines[i+3]);
    if (heads.length<2 || heads.length!==divider.length || heads.length!==row.length ||
        !heads.every(s=>s.trim()) || !divider.every(s=>/^\s*:?-{3,}:?\s*$/.test(s))) return line;
    return line+"\n";
  }).join("\n");
}

// The display escapes masks and numeric tildes, but never adds brackets.
// Match their original offsets, including escaped examples and repeated tokens.
function citationButtons(raw:string,source:string,scope:CitationScope) {
  const groups=citationSpans(raw,scope);
  const spans=new Map<number,typeof groups[number]>();
  let index=0,at=-1;
  for (const m of raw.matchAll(/\[/g)) {
    if (index===groups.length) break;
    at=raw===source ? m.index! : source.indexOf("[",at+1);
    if (groups[index].start===m.index) spans.set(at,groups[index++]);
  }
  return () => (root: Root) => {
    function walk(node: Root | import("hast").Element) {
      for(const child of node.children) {
        if(child.type!=="element" || ["a","code","pre","button"].includes(child.tagName))continue;
        walk(child);
        child.children=child.children.flatMap((part):ElementContent[]=>{
          if(part.type!=="text" || part.position?.start.offset===undefined || part.position.end.offset===undefined)return [part];
          const out:ElementContent[]=[];
          let pos=0,at=part.position.start.offset;
          for(const match of part.value.matchAll(/\[/g)) {
            const start=source.indexOf("[",at);
            if (start<0 || start>=part.position.end.offset) break;
            at=start+1;
            const span=spans.get(start);
            if(!span || !part.value.startsWith(raw.slice(span.start,span.end),match.index))continue;
            out.push({type:"text",value:part.value.slice(pos,match.index)+(span.label ? span.label+" " : "")});
            for(const n of span.numbers)out.push({type:"element",tagName:"button",properties:{value:String(n)},
              children:[{type:"text",value:"[S"+n+"]"}]});
            pos=match.index!+span.end-span.start;
          }
          return pos?[...out,{type:"text",value:part.value.slice(pos)}]:[part];
        });
      }
    }
    walk(root);
  };
}

// Render soft breaks before outline marks after resolving citations, keeping
// original source offsets and the Markdown used for copying unchanged.
function outlineBreaks() {
  return (root:Root) => {
    function walk(node:Root | import("hast").Element) {
      for (const child of node.children) {
        if (child.type!=="element" || ["pre","code","a","button"].includes(child.tagName)) continue;
        walk(child);
        if (child.tagName!=="li" && child.tagName!=="p") continue;
        child.children=child.children.flatMap((part):ElementContent[]=>{
          if (part.type!=="text") return [part];
          const lines=part.value.split(/\r?\n(?=[ \t]*[ㅇ○□※][ \t])/);
          if (lines.length===1) return [part];
          const out:ElementContent[]=[];
          for (const value of lines) {
            if (out.length) out.push({type:"element",tagName:"br",properties:{},children:[]});
            out.push({type:"text",value});
          }
          return out;
        });
      }
    }
    walk(root);
  };
}

export default function MarkdownBody({ text,source:open,refs }: {text:string;source?:(i:number)=>void;refs?:Exclude<CitationScope,number>}) {
  const raw=tableBoundaries(text),source=literalMarkdown(raw);
  return <div className="markdown" dir="auto">
    <Markdown remarkPlugins={[gfm]} rehypePlugins={open&&refs?.length?[citationButtons(raw,source,refs),outlineBreaks]:[outlineBreaks]} components={{
      button: ({value,children}) => <button type="button" className="inline-citation" aria-label={"근거 S"+value+" 원문 보기"}
        onClick={()=>open?.(Number(value)-1)}>{children}</button>,
      li: ({node, ...props})=>{
        const offset=node?.position?.start.offset;
        const number=offset===undefined ? undefined : source.slice(offset,offset+11).match(/^(\d{1,9})[.)]\s/);
        return <li {...props} value={number ? Number(number[1]) : undefined}/>;
      },
      img: ({ alt }) => <span>{alt}</span>,
      a: ({href,children}) => <a href={href} target="_blank" rel="noreferrer">{children}</a>,
      table: ({node: _node, ...props}) => <div className="table-view" tabIndex={0} role="region" aria-label="표"><table {...props}/></div>,
    }}>{source}</Markdown>
  </div>;
}
