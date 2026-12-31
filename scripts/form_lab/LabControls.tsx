import {useEffect,useRef,useState,type ReactNode} from "react";

const paths={
  library:"M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
  info:"M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0 M12 11v5 M12 7.5v.2",
  collect:"M3 15v4q0 2 2 2h14q2 0 2-2v-4 M12 3v12 M7 10l5 5 5-5",
  write:"M12 20h9 M16 4a2.8 2.8 0 0 1 4 4L7 21l-5 1 1-5Z M14 6l4 4",
  upload:"M3 15v4q0 2 2 2h14q2 0 2-2v-4 M12 15V3 M7 8l5-5 5 5",
  spark:"M10 3Q10 12 2 13Q10 14 10 22Q11 14 18 13Q11 12 10 3Z M19 2v6 M16 5h6",
  down:"M6 9l6 6 6-6",
  more:"M4 12h.2 M12 12h.2 M20 12h.2",
  arrow:"M4 12h16 M14 6l6 6-6 6",
  external:"M6 18L18 6 M7 6h11v11",
};
export function LabIcon({name,size=18}:{name:keyof typeof paths;size?:number}){
  return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor"
    strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={paths[name]}/></svg>;
}

export function MoreActions({name,children}:{name:string;children:ReactNode}){
  const ref=useRef<HTMLDetailsElement>(null);
  const [open,setOpen]=useState(false);
  useEffect(()=>{
    if(!open)return;
    const el=ref.current!;
    const close=(e:Event)=>{if(el.open&&!el.contains(e.target as Node))el.open=false;};
    document.addEventListener("pointerdown",close);
    document.addEventListener("focusin",close);
    return ()=>{document.removeEventListener("pointerdown",close);document.removeEventListener("focusin",close);};
  },[open]);
  return <details ref={ref} className="row-more" onToggle={e=>setOpen(e.currentTarget.open)} onKeyDown={e=>{
    if(e.key==="Escape"&&ref.current?.open){
      ref.current.open=false;ref.current.querySelector("summary")?.focus();
    }
  }}><summary aria-label={name+" 더보기"} title="더보기"><LabIcon name="more"/></summary>
    <div onClick={e=>{
      if((e.target as Element).closest("a,button"))ref.current!.open=false;
    }}>{children}</div></details>;
}

// Unknown fields keep their paragraph breaks. A multiline paste into a
// short field must not silently lose its newlines in a text input.
const shortField=/^(제목|문서명|사업명|과제명|행사명|성명|이름|소속|직위|직급|담당자|연락처|이메일|주관부처|주관부서|협조기관|기관명|부서명|주관기관|일시|장소|일자|작성일|기간|추진기간|사업기간|사업예산|소요예산|예산|금액|인원|대상|주소|전화번호|배포일시|보도시점)$/;
export function FieldControl({name,value,busy,change}:{name:string;value:string;busy:boolean;change:(value:string)=>void}){
  const [expanded,expand]=useState(false);
  const common={"aria-label":name,autoComplete:"off",disabled:busy,value,placeholder:"직접 입력 가능"};
  if(!expanded&&shortField.test(name.replace(/\s/g,""))&&!/[\r\n]/.test(value)){
    return <input {...common} type="text" onChange={e=>change(e.target.value)} onPaste={e=>{
      const text=e.clipboardData.getData("text/plain");
      if(!/[\r\n]/.test(text))return;
      e.preventDefault();
      const el=e.currentTarget,container=el.parentElement;
      const start=el.selectionStart??0,end=el.selectionEnd??start;
      change(value.slice(0,start)+text+value.slice(end));
      requestAnimationFrame(()=>container?.querySelector("textarea")?.focus());
    }}/>;
  }
  return <textarea {...common} onFocus={()=>expand(true)} onBlur={()=>expand(false)} rows={["본문","전체"].includes(name)?7:3} onChange={e=>change(e.target.value)}/>;
}
