import {useRef,useState} from "react";

export function InviteCopy({url,label}:{url:string;label:string}) {
  const [status,say]=useState("");
  const field=useRef<HTMLInputElement>(null);
  async function copy(){
    try{
      await navigator.clipboard.writeText(url);
      say("링크를 복사했습니다.");
    }catch{
      field.current?.select();
      say("선택된 링크를 직접 복사해 주세요.");
    }
  }
  return <div className="invite-copy">
    <input ref={field} aria-label={label} readOnly value={url} onFocus={e=>e.target.select()}/>
    <button className="primary" type="button" onClick={()=>void copy()}>링크 복사</button>
    <small role="status">{status}</small>
  </div>;
}
