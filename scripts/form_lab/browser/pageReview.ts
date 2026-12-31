// Compare the visible text runs from two renders of a page. This is a local
// review aid only. No change tracking or annotations are written to the file.
type Box={x:number;y:number;w:number;h:number};
type Node={type:string;text?:string;bbox?:Box;children?:Node[]};
type Line=Box&{text:string};
export type Review={lines:Line[];overflow:boolean;partial:boolean};
export type Preview={svg:string;count:number;review?:Review};

function valid(b?:Box):b is Box{
  return !!b&&[b.x,b.y,b.w,b.h].every(Number.isFinite)&&b.w>0&&b.h>0;
}
function outside(b:Box,frame:Box){
  return b.x<frame.x-2||b.y<frame.y-2||b.x+b.w>frame.x+frame.w+2||b.y+b.h>frame.y+frame.h+2;
}

export function inspectCopy(root:Node):Review|undefined{
  const page=root.bbox;
  if(!valid(page))return;
  const result:Review={lines:[],overflow:false,partial:false};
  let chars=0;
  function walk(node:Node,frame:Box,cell?:Box){
    if(["Header","Footer","PageBg"].includes(node.type))return;
    const b=node.bbox;
    if(valid(b)){
      if(["Table","TextRun","Image"].includes(node.type)&&(outside(b,frame)||cell&&outside(b,cell)))result.overflow=true;
      if(node.type==="TextRun"&&node.text?.trim()){
        const text=node.text.trim();
        chars+=text.length;
        if(chars>60000||result.lines.length>=1500)result.partial=true;
        else result.lines.push({x:(b.x-frame.x)*100/frame.w,y:(b.y-frame.y)*100/frame.h,w:b.w*100/frame.w,h:b.h*100/frame.h,text});
      }
    }
    for(const child of node.children??[])walk(child,frame,node.type==="Cell"?b:cell);
  }
  walk(root,page);
  return result;
}

export function changes(before:Review,after:Review){
  const counts=new Map<string,number>();
  for(const {text} of before.lines)counts.set(text,(counts.get(text)??0)+1);
  return after.lines.filter(({text})=>{
    const n=counts.get(text);
    if(!n)return true;
    counts.set(text,n-1);
    return false;
  });
}
