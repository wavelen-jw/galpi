import type {Doc} from "./chatTypes";
import type {Sent} from "./CollectionMail";

export type Template = Pick<Doc,"id"|"name"|"version">;
export type CollectionDraft = {
  clock?:string;
  contacts?:Map<string,Set<string>>; prior?:{id:string;title:string;file:string}; editedRecipients?:Sent["recipients"];
  manual?:File|Template; choice:string; mail?:Sent; editedTitle?:string; editedDeadline?:string;
  confirmed?:string[];text:string; openAi:boolean; requestId:string; reselect?:string;
};

// The in-memory copy lives across dialog navigation. Never persist mail grants,
// recipients, local file contents or the chat's attachment list in browser storage.
export function collectionDrafts(account?:string|null){
  const key="galpi:collection:v1:"+account;
  let current:CollectionDraft|undefined;
  if(account)try{
    const d=JSON.parse(sessionStorage.getItem(key)??"null");
    if(d && typeof d.text==="string" && typeof d.choice==="string" &&
       typeof d.requestId==="string" && typeof d.openAi==="boolean" &&
       (!d.editedDeadline || (typeof d.editedDeadline==="string" && /^\d{4}-\d{2}-\d{2}$/.test(d.editedDeadline) && Number.isFinite(Date.parse(d.editedDeadline)))) &&
       [d.editedTitle,d.editedDeadline,d.reselect].every(s=>s===undefined||typeof s==="string") &&
       (!d.manual || (typeof d.manual.id==="string" && typeof d.manual.name==="string" && Number.isInteger(d.manual.version))))
      current={...d,confirmed:Array.isArray(d.confirmed)?d.confirmed.filter((name:unknown)=>typeof name==="string"):undefined,mail:undefined,contacts:undefined,editedRecipients:undefined};
  }catch{/* Storage unavailable. */}
  return {
    get current(){return current;},
    save(value?:CollectionDraft){
      current=value;
      if(!account)return false;
      try{
        if(!value||value.mail){sessionStorage.removeItem(key);return !value;}
        const {manual,choice,editedTitle,editedDeadline,text,openAi,requestId,reselect,prior}=value;
        const names=new Set(text.split("\n"));
        const fields={confirmed:value.confirmed?.filter(name=>names.has(name)),choice,editedTitle,editedDeadline,text,openAi,requestId,reselect,prior};
        const saved=manual instanceof File
          ? {...fields,reselect:fields.choice==="manual"?manual.name:undefined}
          : {...fields,manual:manual && {id:manual.id,name:manual.name,version:manual.version}};
        sessionStorage.setItem(key,JSON.stringify(saved));
        return true;
      }catch{
        // Do not resurrect an older snapshot after a quota failure.
        try{sessionStorage.removeItem(key);}catch{/* Memory only. */}
        return false;
      }
    },
  };
}
