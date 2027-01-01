import {useEffect,useRef,useState} from "react";
import type {Binding,OneditHostClient} from "onedit-ai-host-sdk";
import {memoTime} from "./versionLabel";
import {Icon,Modal} from "./ui";
import {readMemos,type MemoChoice,type MemoBatch,type MemoPage} from "./onedit";

export function MemoPicker({client,disabled,pick,initial,openedOnce,create}:{create?:()=>void;initial?:boolean;openedOnce?:()=>void;client:OneditHostClient;disabled:boolean;pick:(choice:MemoChoice)=>void}){
  const [opened,open]=useState(false);
  const [page,set]=useState<MemoPage>();
  const [offset,move]=useState(0);
  const [error,fail]=useState(false);
  const [ids,choose]=useState<string[]>();
  const chosen=page?.entries.filter(m=>ids?.includes(m.id))??[];
  const duplicate=new Set(chosen.map(m=>m.quote)).size!==chosen.length;
  const seq=useRef(0);
  const consumed=useRef(false);
  function close(){seq.current++;choose(undefined);open(false);set(undefined);}
  async function load(start:number,bound?:Binding){
    const ticket=++seq.current;
    choose(undefined);open(true);set(undefined);fail(false);
    try{
      const result=await readMemos(client,start,bound);
      if(ticket===seq.current){set(result);move(start);}
    }catch{if(ticket===seq.current)fail(true);}
  }
  useEffect(()=>{
    if(!initial||disabled||opened||consumed.current)return;
    consumed.current=true;
    openedOnce?.();void load(0);
  },[initial,disabled,opened,openedOnce,client]);
  return <>
    <button className="icon-btn memo-edit" aria-label="메모로 수정" title="메모로 수정" disabled={disabled} onClick={()=>void load(0)}><Icon name="memoEdit" size={17}/></button>
    {opened&&<Modal title="메모로 수정" variant="memo-picker" close={close}><p>온편집(웹 한글 편집기)의 문서 안 메모를 사용합니다. 공동 문서 검토 의견은 공유 문서함에서 확인하세요.</p>
      <p>메모를 선택하고 대화에서 수정 요청을 보내세요. 수정안을 승인하면 해당 원문만 바뀌고 메모는 남습니다.</p>
      {create&&!!page?.entries.length&&<button className="secondary" onClick={()=>{close();create();}}>선택한 글에 메모 추가</button>}
      {error?<p role="alert">최신 메모를 확인할 수 없습니다. <button onClick={()=>void load(0)}>다시 읽기</button></p>:
        !page?<p>메모를 읽고 있습니다.</p>:!page.entries.length?<><p>등록된 메모가 없습니다. 문서에서 글을 선택한 뒤 입력 → 메모를 누르거나 선택한 부분을 직접 수정하세요.</p>
          <div className="organize-actions">{create?<button className="secondary" onClick={()=>{close();create();}}>메모 추가하기</button>:
          <details><summary>메모 추가하기</summary>이 창을 닫고 문서에서 대상 문장을 선택한 뒤 입력 메뉴의 메모를 선택하세요.</details>}
          <button className="primary" onClick={close}>수정할 부분 직접 선택</button><button className="secondary" onClick={close}>닫기</button></div></>:<>
        {page.entries.some(e=>e.cell)&&<p>표 안에서는 최상위 표의 일반 셀만 AI로 수정할 수 있습니다.</p>}
        {page.entries.length>1&&<div className="memo-controls">
          <button className="secondary" onClick={()=>choose(ids?undefined:[])}>{ids?"한 개씩 선택":"여러 메모 검토"}</button>
          {ids&&<>
            <button onClick={()=>choose(page.entries.filter(e=>e.quote&&!e.quote.includes("\n")&&e.text.trim()).map(e=>e.id))}>이 페이지 전체 선택</button>
            <button className="primary" disabled={disabled||chosen.length<2||duplicate} onClick={()=>{
              close();pick({entry:chosen[0],batch:chosen,binding:page.binding});
            }}>선택한 메모 {chosen.length}개 검토</button>
            {duplicate&&<small>원문이 같은 메모는 한 번에 하나만 선택하세요.</small>}
          </>}
        </div>}
        {page.entries.map(entry=><button key={entry.id} className="memo-choice"
          aria-pressed={ids?.includes(entry.id)}
          disabled={disabled||!entry.quote||!entry.text.trim()||!!(ids&&entry.quote.includes("\n"))} onClick={()=>{
            if(ids){choose(ids.includes(entry.id)?ids.filter(id=>id!==entry.id):[...ids,entry.id]);return;}
            close();pick({entry,binding:page.binding});}}>
          <small>{entry.cell?"표":"본문"}{entry.author?" · "+entry.author:""}{entry.created?" · "+memoTime(entry.created):""}</small>
          <span>{entry.quote||"원문 위치를 확인할 수 없습니다."}</span>
          <strong>{entry.text}</strong>
        </button>)}
        {offset>0&&<button onClick={()=>void load(Math.max(0,offset-16),page.binding)}>이전 메모</button>}
        {page.more&&<button onClick={()=>void load(offset+page.entries.length,page.binding)}>다음 메모</button>}
      </>}
    </Modal>}
  </>;
}

export function BatchDialog({batch,disabled,check,finish}:{batch:MemoBatch;disabled:boolean;check:(i:number)=>void;finish:()=>void}){
  const [opened,open]=useState(true);
  const [excluded,skip]=useState(()=>new Set(batch.excluded));
  return <>
    <button className="use-selection" onClick={()=>open(true)}>메모 검토 {batch.done.size}/{batch.entries.length}</button>
    {opened&&<Modal title="메모 일괄 검토" close={()=>open(false)}>
      <p>원문을 확인한 뒤 한 건씩 승인하세요. 반영한 뒤에도 메모는 남습니다.</p>
      {!batch.proposals.length&&<p role="alert">답변을 메모별로 구분할 수 없습니다. 문서에는 반영되지 않았습니다.</p>}
      {batch.entries.map((entry,i)=>{
        const text=batch.proposals[i],done=batch.done.has(i),hidden=excluded.has(i);
        return <section className="memo-result" key={entry.id}>
          <strong>{i+1}. {entry.text}</strong>
          <p>{entry.quote}</p>
          {text&&<p>→ {text}</p>}
          {done?<strong>반영됨</strong>:<div className="memo-controls">
            {text&&!text.startsWith("보류")&&text!==entry.quote&&!hidden&&
              <button className="secondary" disabled={disabled} onClick={()=>{open(false);check(i);}}>수정안 확인</button>}
            <button onClick={()=>{
              if(hidden)batch.excluded.delete(i);else batch.excluded.add(i);
              skip(new Set(batch.excluded));
            }}>{hidden?"제외 취소":"제외"}</button>
          </div>}
        </section>;
      })}
      <button className="secondary" disabled={disabled} onClick={finish}>검토 끝내기</button>
    </Modal>}
  </>;
}
