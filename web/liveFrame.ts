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
export function trackLiveFrame(frame:HTMLIFrameElement,origin:string){
  const observer=observe(frame,origin);
  pending.set(frame,observer);
  return ()=>{observer.stop();pending.delete(frame);};
}

export function watchLiveFrame(frame:HTMLIFrameElement,origin:string,handlers:{
  ready:()=>void;
  retry?:()=>void;
  failed:(message:string)=>void;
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
    handlers.failed("편집기 준비 시간이 초과됐습니다.");
  },Math.max(0,budget.current-performance.now()));
  void observer.result.then(result=>{
    clearTimeout(timer);
    if(!active||!frame.isConnected)return;
    if(performance.now()>=budget.current)handlers.failed("편집기 준비 시간이 초과됐습니다.");
    else if(result.kind==="ready")handlers.ready();
    else if(result.temporary&&handlers.retry)handlers.retry();
    else handlers.failed(result.message);
  });
  return ()=>{active=false;clearTimeout(timer);};
}
