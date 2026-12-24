import {flushSync} from "react-dom";
import type {RefObject} from "react";

const tools=[
  ["제목","## ","제목",""],["굵게","**","강조","**"],["목록","- ","항목",""],
  ["할 일","- [ ] ","할 일",""],["표","| ","항목"," | 내용 |\n| --- | --- |\n| 일정 | 미정 |"]
];

export function NoteTools({field,change,done}:{field:RefObject<HTMLTextAreaElement|null>;change:(text:string)=>void;done:()=>void}){
  function format([label,before,placeholder,after]:string[]){
    const el=field.current;
    if(!el)return;
    let {selectionStart:start,selectionEnd:end}=el;
    const value=el.value;
    let selected=value.slice(start,end);
    if(label==="표"){
      if(start&&!value.slice(0,start).endsWith("\n\n"))before=(value[start-1]==="\n"?"\n":"\n\n")+before;
      if(end<value.length&&!value.slice(end).startsWith("\n\n"))after+=value[end]==="\n"?"\n":"\n\n";
      selected=selected.replaceAll("\n"," ").replaceAll("|","\\|");
    }else if(!after){
      start=value.slice(0,start).lastIndexOf("\n")+1;
      selected=value.slice(start,end).replaceAll("\n","\n"+before);
      if(!selected&&value[end]&&value[end]!=="\n")placeholder="";
    }
    const insert=before+(selected||placeholder)+after;
    if(value.length+insert.length-(end-start)>el.maxLength){
      window.alert("메모는 4,000자까지 작성할 수 있습니다.");return;
    }
    flushSync(()=>change(value.slice(0,start)+insert+value.slice(end)));
    el.focus();
    el.setSelectionRange(start+before.length,start+before.length+(selected||placeholder).length);
  }
  return <div className="note-tools" role="group" aria-label="마크다운 서식">
    {tools.map(tool=><button key={tool[0]} type="button" onMouseDown={e=>e.preventDefault()} onClick={()=>format(tool)}>{tool[0]}</button>)}
    <button type="button" onClick={done}>완료</button>
  </div>;
}
