import {useLayoutEffect,useState} from "react";
import {pluginRequest} from "./PluginService";
import type {Draft} from "./pluginDraft";

export type WorkRecord={key:string;id:string;name:string;title:string;version:number;updated:number;revision:string;connected:boolean};
export type AccountCopy={item:WorkRecord;draft:Draft};
export const workRequest=<T,>(account:string,request:Record<string,unknown>,signal?:AbortSignal)=>
  pluginRequest<T>(account,{action:"work",...request},signal);

type Status={item?:WorkRecord;active:boolean;saving?:boolean;error?:string};
const writers=new Map<string,WorkWriter>();

// Only a deliberate account save, or restoring this installation's exact
// edition, starts a writer. Coalesce edits, serialize revisions across requests
// and stop on conflicts. Never copy tab handles to the server.
class WorkWriter {
  private item?:WorkRecord;
  private next?:Draft;
  private sending?:Promise<boolean>;
  private timer=0;
  private generation=0;
  private failed=false;
  constructor(private account:string,private run:string,private status:(s:Status)=>void){}
  enable(item:WorkRecord){
    this.item=item;
    this.failed=false;
    this.status({active:true,item});
  }
  stop(){
    this.generation++;
    window.clearTimeout(this.timer);
    this.item=undefined;
    this.next=undefined;
    this.failed=false;
    this.status({active:false});
  }
  update(draft:Draft){
    if(!this.item)return;
    this.next=draft;
    this.status({active:true,item:this.item,saving:true});
    window.clearTimeout(this.timer);
    this.timer=window.setTimeout(()=>void this.flush(),350);
  }
  flush():Promise<boolean>{
    window.clearTimeout(this.timer);
    if(!this.sending&&this.next)this.sending=this.write().then(ok=>{
      this.sending=undefined;
      return this.next?this.flush():ok;
    });
    return this.sending??Promise.resolve(!this.failed);
  }
  private async write(){
    const generation=this.generation;
    try{
      while(this.next&&this.item){
        const {fields,state,excerpt,updated}=this.next;
        this.next=undefined;
        const {item}=await pluginRequest<{item:WorkRecord}>(this.account,{
          action:"work",method:"save",run:this.run,key:this.item.key,revision:this.item.revision,
          draft:{fields,state,excerpt,updated},
        },AbortSignal.timeout(12000),true);
        if(generation!==this.generation)return true;
        this.item=item;
      }
      this.status({active:true,item:this.item});
      return true;
    }catch(e){
      if(generation!==this.generation)return true;
      this.item=undefined;
      this.next=undefined;
      this.failed=true;
      const reason=e instanceof Error?e.message:"연결을 확인하세요.";
      this.status({active:false,error:"계정 저장 중지 · "+reason+" 이 탭의 작업은 유지됩니다."});
      return false;
    }
  }
}

export async function flushPluginWork(run?:string){
  const pending=Array.from(writers,([key,w])=>!run||key===run?w.flush():true);
  return (await Promise.all(pending)).every(Boolean);
}

export function useAccountWriter(account:string,run:string){
  const [status,set]=useState<Status>({active:false});
  // PluginCard is keyed by the run, including on reauthentication.
  const [writer]=useState(()=>new WorkWriter(account,run,set));
  useLayoutEffect(()=>{
    writers.set(run,writer);
    const flush=()=>{if(document.hidden)void writer.flush();};
    const leave=()=>{void writer.flush();};
    window.addEventListener("pagehide",leave);
    document.addEventListener("visibilitychange",flush);
    return ()=>{
      window.removeEventListener("pagehide",leave);
      document.removeEventListener("visibilitychange",flush);
      void writer.flush().finally(()=>{if(writers.get(run)===writer)writers.delete(run);});
    };
  },[writer,run]);
  return {writer,status};
}
