import {useState} from "react";
import {Icon} from "./ui";
import {ToolMark} from "./ToolMark";
import {version} from "./MarketActivity";
import type {MarketItem} from "./ToolMarket";

// These are optional starting points. Only a chosen question enters the draft.
export function MarketExamples({item,edition,choose,busy}:{
  item:MarketItem;edition?:string;choose?:(text:string,index:number)=>void;busy:boolean;
}){
  const [message,setMessage]=useState("");
  const different=edition&&edition!==item.version;
  const text=item.example.trim();
  if(!text||text===item.description.trim())return null;
  const rows=item.exampleRows?.map(row=>row.task)??(item.features&&item.features.length===text.split("\n").length?
    text.split("\n"):[text,...(!different&&item.kind==="skill"?item.suggestions??[]:[])]);
  async function copy(){
    try{await navigator.clipboard.writeText(text);setMessage("첫 번째 예시를 복사했습니다.");}
    catch{setMessage("예시를 직접 선택해 복사해 주세요.");}
  }
  const action=different?undefined:choose;
  return <section className={"tm-example tm-example-"+item.kind} aria-label="사용 예">
    <div className="tm-example-head"><h4>{different&&version(item,edition)+" "}사용 예</h4>
      {item.kind==="skill"&&<button className="tm-link" onClick={copy}><Icon name="copy" size={15}/>예시 복사</button>}
    </div>
    {rows.map((line,i)=>{
      const row=item.exampleRows?.[i];
      const feature=row?item.features?.find(f=>f.id===row.id):item.features?.[i];
      const body=<><ToolMark kind={item.kind} name={item.name} group={item.sourceGroup}/>
        <span>{item.kind!=="plugin"&&<b>{feature?.name.split(" · ").pop()||item.name}</b>} {line}</span></>;
      return action?<button className="tm-prompt" key={i} disabled={busy} onClick={()=>action(line,i)}>
        {body}<span className="tm-go"><Icon name="arrow" size={17}/></span>
      </button>:<p className="tm-prompt" key={i}>{body}</p>;
    })}
    {item.exampleRows?.some(row=>row.task!==row.text)&&<details className="tm-instructions">
      <summary>조회 입력 예시</summary>
      {item.exampleRows.filter(row=>row.task!==row.text).map(row=><p key={row.id}>{row.text}</p>)}
    </details>}
    {message?<small role="status">{message}</small>:action&&item.kind==="skill"&&<small>예시를 선택하면 대화 입력란에 추가됩니다. 전송 전 수정할 수 있습니다.</small>}
  </section>;
}
