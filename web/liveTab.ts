// Same-browser presence only. No document text, links or credentials cross tabs.
function channel(account:string|undefined,doc:string){
  if(!account||typeof BroadcastChannel==="undefined")return;
  try{return new BroadcastChannel("galpi-live/"+account+"/"+doc);}catch{return;}
}
export function announceLiveTab(account:string|undefined,doc:string){
  const bus=channel(account,doc);
  if(!bus)return;
  bus.onmessage=event=>{if(event.data==="open?")bus.postMessage("open");};
  return ()=>bus.close();
}
export function liveInAnotherTab(account:string|undefined,doc:string){
  const bus=channel(account,doc);
  if(!bus)return false;
  return new Promise<boolean>(resolve=>{
    const finish=(found:boolean)=>{clearTimeout(timer);bus.close();resolve(found);};
    const timer=setTimeout(()=>finish(false),120);
    bus.onmessage=event=>{if(event.data==="open")finish(true);};
    bus.postMessage("open?");
  });
}

// Only report whether this account has unresolved edits in the space.
// Never send names, document contents or editor credentials.
export function listenForLeave(account:string|undefined,team:string,blocked:()=>boolean){
  const bus=channel(account,"leave/"+team);
  if(!bus)return;
  bus.onmessage=event=>{if(event.data==="check"&&blocked())bus.postMessage("pending");};
  return ()=>bus.close();
}
export function checkPending(account:string|undefined,team:string){
  const bus=channel(account,"leave/"+team);
  if(!bus)return Promise.resolve(false);
  return new Promise<boolean>(resolve=>{
    const done=(blocked:boolean)=>{clearTimeout(timer);bus.close();resolve(blocked);};
    const timer=setTimeout(()=>done(false),350);
    bus.onmessage=event=>{if(event.data==="pending")done(true);};
    bus.postMessage("check");
  });
}
