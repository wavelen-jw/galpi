import {frameTimings} from "./liveFrame";

export function connectionTimedOut(error:unknown){
  return (error as {code?:unknown}|null)?.code==="TIMEOUT";
}

// Use only the SDK's public codes, never display a raw server response.
export function connectionError(error:unknown){
  switch((error as {code?:unknown}|null)?.code){
    case "BUSY":return "공동편집 서버가 바쁩니다. 잠시 후 다시 시도해 주세요.";
    case "SESSION_CLOSED":return "공동편집 연결이 끊겼습니다. 다시 참여해 주세요.";
    case "SOURCE_MISMATCH":return "문서 원본이 일치하지 않습니다. 최신본을 확인해 주세요.";
    case "UNSUPPORTED_UNSAFE_FILE":return "이 문서는 공동편집으로 열 수 없습니다. 작성자에게 원본 확인을 요청하세요.";
    case "PERMISSION_DENIED":return "공동편집 참여 권한을 확인해 주세요.";
    default:return "공동 문서에 연결할 수 없습니다. 잠시 후 다시 시도해 주세요.";
  }
}

// Track one intentional entry. A preloaded frame can finish before the click.
// Admission and blank frame readiness overlap and must never be added together.
type Phase="ticketMs"|"bridgeMs"|"syncMs"|"displayMs";
// Stable numbers shared with galpi.entry_timing. Admission and frame preparation
// overlap, so the longest observed duration need not identify the failed stage.
const stages={admissionMs:2,frameMs:3,ticketMs:4,bridgeMs:5,syncMs:6,displayMs:7};
const sdkErrors:readonly unknown[]=["BUSY","SESSION_CLOSED","SOURCE_MISMATCH","UNSUPPORTED_UNSAFE_FILE",
  "PERMISSION_DENIED","TIMEOUT","ORIGIN_NOT_ALLOWED","INVALID_REQUEST","UNSUPPORTED_CAPABILITY"];
type Sample=Record<string,number>;
export class LiveTiming {
  private panel?:number;
  private admitted?:number;
  private ready?:number;
  private phase?:Phase;
  private previous=0;
  private timer?:number;
  private sent=false;
  private frame?:HTMLIFrameElement;
  private values:Sample={};

  constructor(private click:number,private send:(values:Sample)=>void){}

  get started(){return this.panel!==undefined;}
  begin(frame:HTMLIFrameElement,guest=false){
    if(this.sent)return;
    this.frame=frame;
    if(this.panel!==undefined){
      this.values.retry=1;
      return;
    }
    this.panel=performance.now();
    if(guest)this.admitted=this.panel;
    // A hung grant or SDK must still show up. This only limits observation:
    // never cancel a write, renew a ticket or retry a handshake here.
    this.watch();
  }
  private watch(){
    window.clearTimeout(this.timer);
    this.timer=window.setTimeout(()=>this.finish("timeout"),60000);
  }
  grant(){this.admitted=performance.now();}
  blankReady(){this.ready=performance.now();}
  start(phase:Phase){
    if(this.sent||phase===this.phase)return;
    // A verified document can still be loading after a slow blank frame.
    // The SDK will report a real timeout before this diagnostic fallback.
    if(phase==="bridgeMs")this.watch();
    const now=performance.now();
    if(this.phase)this.values[this.phase]=Math.round(now-this.previous);
    this.phase=phase;
    this.previous=now;
  }
  cancel(){
    this.sent=true;
    window.clearTimeout(this.timer);
    this.frame=undefined;
  }
  sdkFailure(error:unknown){
    const code=(error as {code?:unknown}|null)?.code;
    this.values.sdkError=sdkErrors.indexOf(code)+1;
    this.finish(connectionTimedOut(error)?"timeout":"error");
  }
  finish(outcome:"success"|"error"|"timeout",stage:keyof typeof stages|undefined=this.phase){
    if(this.sent || this.panel===undefined || !this.frame)return;
    const now=performance.now();
    const total=Math.round(now-this.click);
    const data:Sample={...this.values,...frameTimings(this.frame),durationMs:total,
      outcome:outcome==="success"?0:outcome==="error"?1:2,
      invitationMs:Math.round(this.panel-this.click),
      admissionMs:Math.round((this.admitted??now)-this.panel),
      frameMs:Math.round((this.ready??now)-this.panel)};
    if(this.phase)data[this.phase]=Math.round(now-this.previous);
    if(outcome!=="success" && stage)data.failedStage=stages[stage];
    this.cancel();
    this.send(data);
  }
}
