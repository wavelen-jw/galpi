import {useLayoutEffect} from "react";
import {useAction} from "./ui";

// One same-URL step protects the current chat. Never serialize an invitation,
// document ID, file or unsent text into browser history.
export function WorkHistory({active,leave}:{active:boolean;leave:()=>void}){
  const close=useAction(leave);
  useLayoutEffect(()=>{
    if(!active || location.hash)return;
    const marker=crypto.randomUUID();
    const arm=()=>history.pushState({onaiPanel:marker},"");
    const back=()=>{
      if(location.hash||history.state?.onaiPanel===marker)return;
      // Re-arm first. The normal close action can ask for confirmation, refuse
      // while saving, or reveal an editor underneath the current tool.
      arm();
      const dialogs=document.querySelectorAll<HTMLDialogElement>("dialog:modal");
      const top=dialogs[dialogs.length-1];
      if(top)top.dispatchEvent(new Event("cancel",{cancelable:true}));
      else close();
    };
    arm();
    window.addEventListener("popstate",back);
    return ()=>{
      window.removeEventListener("popstate",back);
      if(history.state?.onaiPanel===marker)history.back();
    };
  },[active,close]);
  return null;
}
