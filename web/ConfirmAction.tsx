import {useState, type ReactNode} from "react";
import {Modal} from "./ui";

export type Confirmation={
  title:string;description:string;action:string;disabled?:boolean;run:()=>void;danger?:boolean;
};

export function ConfirmDialog({title,description,action,disabled,run,danger,close}:Confirmation & {close:()=>void}){
  return <Modal title={title} variant="organize" close={close}>
    <div className="panel-body">
      <p>{description}</p>
      <div className="organize-actions">
        <button type="button" className="secondary" data-initial-focus onClick={close}>취소</button>
        <button type="button" disabled={disabled} className={danger?"secondary danger":"primary"}
          onClick={()=>{close();run();}}>{action}</button>
      </div>
    </div>
  </Modal>;
}

export function ConfirmAction({children,label,...decision}:Confirmation & {children:ReactNode;label?:string}){
  const [open,setOpen]=useState(false);
  return <>
    <button type="button" className={decision.danger?"danger":undefined} disabled={decision.disabled} aria-label={label}
      aria-haspopup="dialog" onClick={()=>setOpen(true)}>{children}</button>
    {open&&<ConfirmDialog {...decision} close={()=>setOpen(false)}/>}
  </>;
}
