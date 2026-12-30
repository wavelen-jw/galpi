import {unified} from "unified";
import parse from "remark-parse";
import gfm from "remark-gfm";
import {encode} from "micromark-util-encode";
import {literalMarkdown} from "./literalMarkdown";

const reader=unified().use(parse).use(gfm);
type Node=ReturnType<typeof reader.parse>["children"][number];
type Copy={text:string;html:string};

// A rich clipboard can carry an address the recipient cannot see in the label.
// Do not transfer URL user information or turn an incomplete address into a link.
function reportLink(value:string) {
  if(!/^https?:\/\/[^/\\?#\s]/i.test(value) || /[\\\s]/.test(value))return false;
  try{
    const url=new URL(value);
    return !url.username && !url.password;
  }catch{return false;}
}

// Both clipboard representations come from the same GFM nodes. Only emit
// local markup, never copy raw HTML, event attributes or remote images.
function render(node:Node,index=0,header=false):Copy {
  if(node.type==="break")return {text:"\n",html:"<br>"};
  if(node.type==="thematicBreak")return {text:"",html:"<hr>"};
  if(node.type==="definition")return {text:"",html:""};
  const children="children" in node?node.children.map((child,i)=>render(child,i,node.type==="tableRow"&&index===0)):[];
  const separator=node.type==="tableRow"?"\t":["table","list","listItem","blockquote"].includes(node.type)?"\n":"";
  const value="value" in node?node.value:"alt" in node?node.alt??"":undefined;
  const text=value??children.map(c=>c.text).join(separator);
  const html=value===undefined?children.map(c=>c.html).join(""):encode(value);
  const tag=(name:string,attrs="")=>({text,html:"<"+name+attrs+">"+html+"</"+name+">"});
  switch(node.type){
    case "table":return tag("table",' style="border-collapse:collapse"');
    case "tableRow":return tag("tr");
    case "tableCell":return tag(header?"th":"td",' style="border:1px solid #999;padding:4px 8px"');
    case "heading":return tag("h"+node.depth);
    case "paragraph":return tag("p");
    case "emphasis":return tag("em");
    case "strong":return tag("strong");
    case "delete":return tag("del");
    case "blockquote":return tag("blockquote");
    case "code":return tag("pre");
    case "inlineCode":return tag("code");
    case "link":if(reportLink(node.url))return tag("a",' href="'+encode(node.url)+'"');break;
    case "list":{
      const start=node.start??1;
      return {...tag(node.ordered?"ol":"ul",node.ordered?' start="'+start+'"':""),
        text:children.map((c,i)=>(node.ordered?(start+i)+". ":"• ")+c.text).join("\n")};
    }
    case "listItem":{
      const check=node.checked==null?"":node.checked?"☑ ":"☐ ";
      return {text:check+text,html:"<li>"+check+html+"</li>"};
    }
    case "footnoteReference":return {text:"["+node.identifier+"]",html:"<sup>["+encode(node.identifier)+"]</sup>"};
    case "footnoteDefinition":return {text:"["+node.identifier+"] "+text,html:"["+encode(node.identifier)+"] "+html};
  }
  return {text,html};
}

export function reportClipboard(markdown:string):Copy {
  const parts=reader.parse(literalMarkdown(markdown)).children.map(n=>render(n));
  return {text:parts.map(p=>p.text).filter(Boolean).join("\n\n"),html:parts.map(p=>p.html).join("")};
}

export async function copyReport(markdown:string) {
  const {text,html}=reportClipboard(markdown);
  if(typeof ClipboardItem!=="undefined" && navigator.clipboard.write){
    try{
      await navigator.clipboard.write([new ClipboardItem({
        "text/plain":new Blob([text],{type:"text/plain"}),
        "text/html":new Blob([html],{type:"text/html"}),
      })]);
      return;
    }catch{ /* Plain text is still usable with restricted clipboard formats. */ }
  }
  await navigator.clipboard.writeText(text);
}
