let enabled=false;
export function enableOps(active:boolean){enabled=active;}
// Only send fixed event names and numeric measurements. No URL, text, or SDK state.
export function traceId(){
  return Array.from(crypto.getRandomValues(new Uint8Array(12)),b=>b.toString(16).padStart(2,"0")).join("");
}
type Kind="live.startup"|"live.sdk"|"editor.sdk"|"editor.timeout"|"editor.previewUnsupported"|"editor.open"|"editor.asset"|"editor.closed"|"editor.resume"|"live.enter"|"live.sync"|"live.drop"|"live.slow"|"chat.paint";
export function measureOps(headers:Record<string,string>, event:Kind, values:Record<string,number|boolean>={}){
  if(!enabled)return;
  const workspace=headers["X-Galpi-Workspace"],trace=headers["X-Galpi-Trace"];
  if(!workspace||!trace)return;
  void fetch("/work/ops/event",{method:"POST",redirect:"error",keepalive:true,
    headers:{"X-Galpi-Workspace":workspace,"Content-Type":"application/json"},
    body:JSON.stringify({event,trace,...values})}).catch(()=>{});
}

// The permit is single-use and independent of the guest's editor proof.
// No account cookies, document identifiers or URLs are attached.
export function measureGuestEntry(permit:string|undefined,values:Record<string,number>){
  if(!permit||!/^[0-9a-f]{48}$/.test(permit))return;
  void fetch("/work/ops/guest-entry",{method:"POST",redirect:"error",keepalive:true,
    credentials:"omit",referrerPolicy:"no-referrer",
    headers:{"X-Galpi-Entry":permit,"Content-Type":"application/json"},
    body:JSON.stringify(values)}).catch(()=>{});
}

type Report = Record<string,unknown>;
type Diagnostics = {
  subscribeDiagnostics?:(listener:(r:Report)=>void)=>(reason:"close")=>Promise<boolean>;
};
export function diagnostics(client:unknown,notes:readonly string[],headers:Record<string,string>){
  const source=client as Diagnostics;
  if(!enabled||!headers["X-Galpi-Workspace"] || !notes.includes("diagnostics-v1") ||
     typeof source.subscribeDiagnostics!=="function")return;
  try{
    return source.subscribeDiagnostics(r=>{
      const out:Record<string,number>={};
      function copy(obj:unknown,fields:string[],prefix=""){
        if(!obj||typeof obj!=="object")return;
        for(const key of fields){
          const n=(obj as Report)[key];
          if(typeof n==="number"&&Number.isFinite(n)&&n>=0)out[prefix+key]=Math.round(n);
        }
      }
      copy(r,["durationMs","participantsMax","cursorMissingMs","reconnects","holds","conflicts","failures"]);
      for(const name of ["load","render","queue","ack","receiveToFrame"])
        copy(r[name],["count","p50","p95","max"],name+".");
      copy(r.detail,["loadSlow","renderSlow","queueSlow","ackSlow","receiveSlow","disconnects"]);
      measureOps(headers,r.mode==="shared"?"live.sdk":"editor.sdk",out);
    });
  }catch{return;}
}
