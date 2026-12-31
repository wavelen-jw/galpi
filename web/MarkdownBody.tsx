import {totalWarnings} from "./tableTotals";
import {expectedSymbols} from "./previewSymbols";
import { literalMarkdown } from "./literalMarkdown";
import Markdown from "react-markdown";
import gfm from "remark-gfm";
import type { Root, ElementContent } from "hast";
import { citedNumbers, citationSpans, type CitationScope } from "./citations";
import { tableBoundaries } from "./tableMarkdown";

// The display escapes masks and numeric tildes, but never adds brackets.
// Match their original offsets, including escaped examples and repeated tokens.
function citationButtons(raw:string,source:string,scope:CitationScope,labels?:number[]) {
  const groups=labels ? [] : citationSpans(raw,scope);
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
          if(labels) {
            let pos=0;
            const tags=/\uE100\[S\d+\]/g;
            for(const match of part.value.matchAll(tags)) {
              const numbers=citedNumbers(match[0].slice(1),labels.length);
              if(!numbers.size)continue;
              out.push({type:"text",value:part.value.slice(pos,match.index)});
              for(const n of numbers)out.push({type:"element",tagName:"button",properties:{value:String(n)},
                children:[{type:"text",value:"[S"+(labels?.[n-1]??n)+"]"}]});
              pos=match.index!+match[0].length;
            }
            return pos?[...out,{type:"text",value:part.value.slice(pos)}]:[part];
          }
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
        if (child.tagName==="td" || child.tagName==="th") {
          child.children=child.children.map(part=>part.type==="raw" && /^<br[ \t]*\/?>$/i.test(part.value)
            ? {type:"element",tagName:"br",properties:{},children:[]} : part);
        }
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

export default function MarkdownBody({ text,source:open,refs,labels }: {text:string;labels?:number[];source?:(i:number)=>void;refs?:Exclude<CitationScope,number>}) {
  const raw=tableBoundaries(expectedSymbols(text)),source=literalMarkdown(raw);
  return <div className="markdown" dir="auto">
    <Markdown remarkPlugins={[gfm]} rehypePlugins={open&&(refs?.length||labels?.length)?[citationButtons(raw,source,refs??[],labels),outlineBreaks]:[outlineBreaks]} components={{
      button: ({value,children}) => <button type="button" className="inline-citation" aria-label={"근거 S"+(labels?.[Number(value)-1]??value)+" 원문 보기"}
        onClick={event=>{event.currentTarget.focus({preventScroll:true});open?.(Number(value)-1);}}>{children}</button>,
      li: ({node, ...props})=>{
        const offset=node?.position?.start.offset;
        const number=offset===undefined ? undefined : source.slice(offset,offset+11).match(/^(\d{1,9})[.)]\s/);
        return <li {...props} value={number ? Number(number[1]) : undefined}/>;
      },
      img: ({ alt }) => <span>{alt}</span>,
      a: ({href,children}) => <a href={href} target="_blank" rel="noreferrer">{children}</a>,
      td: ({node, ...props}) => {
        // Let the browser size the whole column from its longest cells.
        const start=node?.position?.start.offset, end=node?.position?.end.offset;
        const length=start!==undefined && end!==undefined ? end-start : 0;
        return <td {...props} className={length>=36?"long-cell":length>=20?"medium-cell":undefined}/>;
      },
      table: ({node, ...props}) => <>
        <div className="table-view" tabIndex={0} role="region" aria-label="표"><table {...props}/></div>
        {node&&totalWarnings(node).map((warning,i)=><aside key={i} className="sum-check">{warning}</aside>)}
      </>,
    }}>{source}</Markdown>
  </div>;
}
