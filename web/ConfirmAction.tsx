import {useState, type ReactNode} from "react";
import {Modal} from "./ui";

export function ConfirmAction({title, description, action, disabled, run, children, label, danger=false}:{
  title:string;description:string;action:string;disabled?:boolean;run:()=>void;
  children:ReactNode;label?:string;danger?:boolean;
}){
  const [open,setOpen]=useState(false);
  const close=()=>setOpen(false);
  return <>
    <button type="button" className={danger?"danger":undefined} disabled={disabled} aria-label={label}
      aria-haspopup="dialog" onClick={()=>setOpen(true)}>{children}</button>
    {open&&<Modal title={title} variant="organize" close={close}>
      <div className="panel-body">
        <p>{description}</p>
        <div className="organize-actions">
          <button type="button" data-initial-focus onClick={close}>취소</button>
          <button type="button" disabled={disabled} className={danger?"danger":"primary"}
            onClick={()=>{close();run();}}>{action}</button>
        </div>
      </div>
    </Modal>}
  </>;
}
