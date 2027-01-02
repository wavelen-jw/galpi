import {useEffect, useRef} from "react";

export function HomeShortcut({ready}:{ready:boolean}) {
  const link=useRef<HTMLAnchorElement>(null);
  useEffect(()=>{
    if(!ready)return;
    const field=document.getElementById("chat-message") as HTMLTextAreaElement|null;
    if(!field)return;
    const covered=()=>field.disabled || field.closest("[inert]") ||
      document.querySelector('[role="dialog"],dialog[open],[role="menu"],.context-menu,[aria-modal="true"]');
    let initial=false;
    const frame=requestAnimationFrame(()=>{
      if(matchMedia("(min-width:768px)").matches && document.activeElement===document.body && !covered()){
        field.focus({preventScroll:true});
        initial=true;
      }
    });
    function touched(){initial=false}
    function key(e:KeyboardEvent){
      const first=initial;
      touched();
      if(e.defaultPrevented||e.isComposing||e.ctrlKey||e.altKey||e.metaKey||e.shiftKey)return;
      if(first && e.key==="Tab" && e.target===field && link.current){
        e.preventDefault();
        link.current.focus();
      }else if(e.key==="/" && e.target instanceof HTMLElement &&
        !e.target.isContentEditable && !e.target.closest('textarea,input,select,[role="textbox"],[role="combobox"],[role="searchbox"],[aria-expanded="true"]') &&
        !covered()){
        e.preventDefault();
        field?.focus();
      }
    }
    window.addEventListener("keydown",key);
    window.addEventListener("pointerdown",touched);
    field.addEventListener("blur",touched);
    return ()=>{
      cancelAnimationFrame(frame);
      window.removeEventListener("keydown",key);
      window.removeEventListener("pointerdown",touched);
      field.removeEventListener("blur",touched);
    };
  },[ready]);
  return <><a className="skip-chat" ref={link} href="#chat-workspace" onClick={e=>{
    e.preventDefault();
    document.getElementById("chat-workspace")?.focus();
  }}>본문으로 건너뛰기</a>
    <a className="skip-chat" href="#chat-message" onClick={e=>{
      e.preventDefault();
      document.getElementById("chat-message")?.focus();
    }}>입력창으로 건너뛰기</a></>;
}
