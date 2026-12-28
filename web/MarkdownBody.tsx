import { literalMarkdown } from "./literalMarkdown";
import Markdown from "react-markdown";
import gfm from "remark-gfm";
import type { Root, ElementContent } from "hast";
import { citedNumbers } from "./citations";

// Work on parsed text so literal code, URLs and the Markdown source stay intact.
function citationButtons(count:number,labels?:number[]) {
  return () => (root: Root) => {
    function walk(node: Root | import("hast").Element) {
      for(const child of node.children) {
        if(child.type!=="element" || ["a","code","pre","button"].includes(child.tagName))continue;
        walk(child);
        child.children=child.children.flatMap((part):ElementContent[]=>{
          if(part.type!=="text")return [part];
          const out:ElementContent[]=[];
          let pos=0;
          const tags=labels ? /\uE100\[S\d+\]/g : /\[[^[\]\n]{1,256}\]/g;
          for(const match of part.value.matchAll(tags)) {
            const numbers=citedNumbers(match[0],count);
            if(!numbers.size)continue;
            out.push({type:"text",value:part.value.slice(pos,match.index)});
            for(const n of numbers)out.push({type:"element",tagName:"button",properties:{value:String(n)},
              children:[{type:"text",value:"[S"+(labels?.[n-1]??n)+"]"}]});
            pos=match.index!+match[0].length;
          }
          return pos?[...out,{type:"text",value:part.value.slice(pos)}]:[part];
        });
      }
    }
    walk(root);
  };
}

export default function MarkdownBody({ text,source:open,count=0,labels }: {text:string;labels?:number[];source?:(i:number)=>void;count?:number}) {
  const source=literalMarkdown(text);
  return <div className="markdown" dir="auto">
    <Markdown remarkPlugins={[gfm]} rehypePlugins={open&&count?[citationButtons(count,labels)]:[]} components={{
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
      table: ({node: _node, ...props}) => <div className="table-view" tabIndex={0} role="region" aria-label="표"><table {...props}/></div>,
    }}>{source}</Markdown>
  </div>;
}
