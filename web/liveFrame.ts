// One observer for the lifetime of a blank /ai/live/ frame. Preserve its
// signals when the browser moves it from the invitation to the editor.
type Result = {kind:"ready"} | {kind:"failure";message:string;temporary?:boolean};
function observe(frame:HTMLIFrameElement,origin:string){
  let complete!:(result:Result)=>void;
  const result=new Promise<Result>(resolve=>{complete=resolve;});
  let booted=false;
  let bootTimer:number|undefined;
  function stop(){
    clearTimeout(bootTimer);
    frame.removeEventListener("load",loaded);
    window.removeEventListener("message",receive);
  }
  function fail(message:string,temporary=false){
    stop();
    complete({kind:"failure",message,temporary});
  }
  function loaded(event:Event){
    // Cross-origin load also fires for HTTP errors. No bridge means we
    // cannot distinguish a denial from an outage, so never replay it.
    if(!event.isTrusted||booted)return;
    clearTimeout(bootTimer);
    bootTimer=window.setTimeout(()=>fail("편집기 시작 화면을 불러오지 못했습니다."),1500);
  }
  function receive(event:MessageEvent){
    if(!frame.isConnected||!frame.contentWindow||event.source!==frame.contentWindow||event.origin!==origin)return;
    switch(event.data?.type){
      case "galpi-live-boot":
        booted=true;
        clearTimeout(bootTimer);
        return;
      case "galpi-denied":
        return fail("편집기 연결 승인이 거절되었습니다.");
      case "galpi-asset-unavailable": {
        const status=event.data.status;
        if(Number.isInteger(status)&&status>=500&&status<=599)
          fail("편집기 구성 파일을 불러오지 못했습니다.",true);
        return;
      }
      case "galpi-ready":
        stop();
        complete({kind:"ready"});
    }
  }
  frame.addEventListener("load",loaded);
  window.addEventListener("message",receive);
  return {result,stop,origin};
}

const pending=new WeakMap<HTMLIFrameElement,ReturnType<typeof observe>>();
// This optional event is diagnostic only. It never resolves the observer
// above, so a timing message cannot authorize an action or fake readiness.
const timings=new WeakMap<HTMLIFrameElement,Record<string,number>>();
export function frameTimings(frame:HTMLIFrameElement){return timings.get(frame);}
function observeTimings(frame:HTMLIFrameElement,origin:string){
  const stop=()=>{
    window.removeEventListener("message",receive);
    clearTimeout(timer);
  };
  function receive(event:MessageEvent){
    if(event.origin!==origin||!frame.isConnected||!frame.contentWindow||event.source!==frame.contentWindow)return;
    const t=event.data;
    if(t?.type!=="onedit-entry-metrics-v1" || (t.phase!=="ready"&&t.phase!=="failed"))return;
    const engine=["unknown","network","cache","failed"].indexOf(t.engine);
    if(engine<0||t.elapsedMs==null)return;
    const data:Record<string,number>={engine};
    for(const key of ["coreStartMs","verifiedMs","compileMs","elapsedMs"]){
      const value=t[key];
      if(value===null)continue;
      if(!Number.isInteger(value)||value<0||value>86400000||value%5!==0)return;
      data[key==="elapsedMs"?"frameElapsedMs":key]=value;
    }
    timings.set(frame,data);
    stop();
  }
  const timer=window.setTimeout(stop,60000);
  window.addEventListener("message",receive);
  return stop;
}

export function trackLiveFrame(frame:HTMLIFrameElement,origin:string){
  const observer=observe(frame,origin);
  const stopTiming=observeTimings(frame,origin);
  pending.set(frame,observer);
  return ()=>{stopTiming();observer.stop();pending.delete(frame);};
}

export function watchLiveFrame(frame:HTMLIFrameElement,origin:string,handlers:{
  ready:()=>void;
  retry?:()=>void;
  failed:(message:string,timeout?:boolean)=>void;
},budget:{current:number}){
  const observer=pending.get(frame);
  if(!observer||observer.origin!==origin){
    handlers.failed("편집기 주소를 확인할 수 없습니다.");
    return ()=>{};
  }
  let active=true;
  // Time spent typing the document title or a guest name never consumes
  // the user's startup budget. A speculative load cannot admit anyone.
  // A transient retry shares the same 45 s budget. Leave headroom under
  // the single-use proof's 60 s lifetime for redemption and establishment.
  if(!budget.current)budget.current=performance.now()+45000;
  const timer=window.setTimeout(()=>{
    active=false;
    observer.stop();
    handlers.failed("편집기 준비 시간이 초과됐습니다.",true);
  },Math.max(0,budget.current-performance.now()));
  void observer.result.then(result=>{
    clearTimeout(timer);
    if(!active||!frame.isConnected)return;
    if(performance.now()>=budget.current)handlers.failed("편집기 준비 시간이 초과됐습니다.",true);
    else if(result.kind==="ready")handlers.ready();
    else if(result.temporary&&handlers.retry)handlers.retry();
    else handlers.failed(result.message);
  });
  return ()=>{active=false;clearTimeout(timer);};
}
