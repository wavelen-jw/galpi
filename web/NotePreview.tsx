import Markdown from "react-markdown";
import gfm from "remark-gfm";
import type {Root,Element} from "hast";

// GFM generates checkbox nodes without source positions. Use their parent list
// item's position so repeated text and nested tasks still toggle the right mark.
function taskOffsets(source:string){
  return ()=> (root:Root)=>{
    function walk(node:Root|Element){
      if(node.type==="element"&&node.tagName==="li"){
        const start=node.position?.start.offset;
        const mark=start===undefined?null:source.slice(start).match(/^(?:[-*+]|\d+[.)])\s+\[([ xX])\]/);
        const first=node.children.find(c=>c.type==="element");
        const input=first?.tagName==="p"?first.children[0]:first;
        if(mark&&start!==undefined&&input?.type==="element"&&input.tagName==="input"){
          input.properties.value=String(start+mark[0].length-2);
        }
      }
      for(const child of node.children)if(child.type==="element")walk(child);
    }
    walk(root);
  };
}

export default function NotePreview({text,change}:{text:string;change?:(text:string)=>void}){
  return <div className="markdown note-preview" dir="auto">
    <Markdown remarkPlugins={[gfm]} rehypePlugins={[taskOffsets(text)]} skipHtml components={{
      img:({alt})=><span>{alt}</span>,
      a:({href,children})=><a href={href} rel="noreferrer" target="_blank">{children}</a>,
      table:({children})=><div className="table-view"><table>{children}</table></div>,
      input:({checked,value})=>{
        const pos=Number(value);
        return <input type="checkbox" aria-label="할 일 완료" checked={!!checked} disabled={!change||!Number.isInteger(pos)}
          onChange={()=>change?.(text.slice(0,pos)+(checked?" ":"x")+text.slice(pos+1))}/>;
      }
    }}>{text}</Markdown>
  </div>;
}
