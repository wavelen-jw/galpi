import {useRef,useState} from "react";
import type {Binding,OneditHostClient} from "onedit-ai-host-sdk";
import {Modal} from "./ui";
import {readMemos,type MemoChoice,type MemoPage} from "./onedit";

export function MemoPicker({client,disabled,pick}:{client:OneditHostClient;disabled:boolean;pick:(choice:MemoChoice)=>void}){
  const [opened,open]=useState(false);
  const [page,set]=useState<MemoPage>();
  const [offset,move]=useState(0);
  const [error,fail]=useState(false);
  const seq=useRef(0);
  function close(){seq.current++;open(false);set(undefined);}
  async function load(start:number,bound?:Binding){
    const ticket=++seq.current;
    open(true);set(undefined);fail(false);
    try{
      const result=await readMemos(client,start,bound);
      if(ticket===seq.current){set(result);move(start);}
    }catch{if(ticket===seq.current)fail(true);}
  }
  return <>
    <button className="use-selection" disabled={disabled} onClick={()=>void load(0)}>메모로 수정</button>
    {opened&&<Modal title="메모로 수정" close={close}>
      <p>메모를 선택하고 대화에서 수정 요청을 보내세요. 수정안을 승인하면 해당 원문만 바뀌고 메모는 남습니다.</p>
      {error?<p role="alert">최신 메모를 확인할 수 없습니다. <button onClick={()=>void load(0)}>다시 읽기</button></p>:
        !page?<p>메모를 읽고 있습니다.</p>:!page.entries.length?<p>온편집에서 글을 선택한 뒤 ‘메모’를 눌러 의견을 추가하세요.</p>:<>
        {page.entries.some(e=>e.cell)&&<p>표 안에서는 최상위 표의 일반 셀만 AI로 수정할 수 있습니다.</p>}
        {page.entries.map(entry=><button key={entry.id} className="memo-choice"
          disabled={disabled||!entry.quote||!entry.text.trim()} onClick={()=>{close();pick({entry,binding:page.binding});}}>
          <small>{entry.cell?"표":"본문"}{entry.author?" · "+entry.author:""}</small>
          <span>{entry.quote||"원문 위치를 확인할 수 없습니다."}</span>
          <strong>{entry.text}</strong>
        </button>)}
        {offset>0&&<button onClick={()=>void load(Math.max(0,offset-16),page.binding)}>이전 메모</button>}
        {page.more&&<button onClick={()=>void load(offset+page.entries.length,page.binding)}>다음 메모</button>}
      </>}
    </Modal>}
  </>;
}
