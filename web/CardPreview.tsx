import {useEffect,useRef,useState} from "react";

type Read = (path:string,method:string,body:unknown)=>Promise<unknown>;
type Job = {id:string; done:(value:string)=>void};
type Result = {images:Record<string,string>};

// Batch only simultaneous visible cards from the same authenticated library.
function queue(read:Read){
  const jobs=new Set<Job>();
  let scheduled=false;
  function schedule(){
    if(!scheduled&&jobs.size){
      scheduled=true;
      setTimeout(()=>void load(),25);
    }
  }
  async function load(){
    const batch=Array.from(jobs).slice(0,16);
    try{
      if(!batch.length)return;
      const {images}=await read("/account/library/previews","POST",{ids:batch.map(j=>j.id)}) as Result;
      for(const job of batch){
        if(!jobs.delete(job))continue;
        if(images[job.id])job.done(images[job.id]);
      }
    }catch{
      // Optional previews never take over the file error or retry controls.
      batch.forEach(job=>jobs.delete(job));
    }finally{
      scheduled=false;
      schedule();
    }
  }
  return (job:Job)=>{jobs.add(job);schedule();return ()=>jobs.delete(job);};
}
const queues=new WeakMap<Read,ReturnType<typeof queue>>();

export function CardPreview({id,read}:{id:string;read:Read}){
  const anchor=useRef<HTMLElement>(null);
  const [image,setImage]=useState("");
  useEffect(()=>{
    const node=anchor.current;
    if(!node||!id||image||!window.IntersectionObserver)return;
    let cancel:(()=>void)|undefined;
    const observer=new IntersectionObserver(entries=>{
      for(const entry of entries){
        if(!entry.isIntersecting){cancel?.();cancel=undefined;continue;}
        if(cancel)continue;
        const enqueue=queues.get(read)??queue(read);
        queues.set(read,enqueue);
        cancel=enqueue({id,done:setImage});
      }
    });
    observer.observe(node);
    return ()=>{observer.disconnect();cancel?.();};
  },[id,image,read]);
  return image?<img alt="" draggable={false} src={"data:image/webp;base64,"+image}/>:<i ref={anchor}><b/><b/><b/><b/></i>;
}
