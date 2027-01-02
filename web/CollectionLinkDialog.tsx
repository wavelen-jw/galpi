import {useRef} from "react";
import {Modal} from "./ui";

export type LinkQuestion={
  title:string;description:string;action:string;password?:boolean;
  apply:(password:string)=>void;
};

export function CollectionLinkDialog({question,close,busy}:{
  question:LinkQuestion;close:()=>void;busy:boolean;
}){
  const input=useRef<HTMLInputElement>(null);
  return <Modal title={question.title} variant="organize collection-link-dialog" close={close}>
    <div className="panel-body">
      <p>{question.description}</p>
      {question.password&&<label>공용 링크 입장 암호 (선택)
        <input ref={input} type="password" autoComplete="new-password" minLength={6} maxLength={64}
          placeholder="6~64자 · 비워 두면 암호 없이 입장"/>
      </label>}
      <div className="organize-actions">
        <button type="button" data-initial-focus onClick={close}>취소</button>
        <button type="button" className="primary" disabled={busy} onClick={()=>{
          if(input.current&&!input.current.reportValidity())return;
          const password=input.current?.value??"";
          close();
          question.apply(password);
        }}>{question.action}</button>
      </div>
    </div>
  </Modal>;
}
