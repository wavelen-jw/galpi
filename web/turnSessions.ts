import type {Chat} from "./chatTypes";
import type {readReply} from "./turnStream";

type ReplyView = Parameters<typeof readReply>[1];

type Request = {
  question:string;
  retry:boolean;
  startedAt:number;
  answer:string;
  step:string;
  chat?:string;
  turn?:string;
  ended:boolean;
  checking?:AbortController;
  transport?:AbortController;
};

// One instance per account. Request identity exists before the server assigns
// a chat or a turn. Leaving the foreground only changes where frames are shown.
export class TurnSessions {
  private pending = new Set<Request>();
  private active?:Request;

  get current() {return this.active;}
  owns(request:Request) {return this.active===request;}

  begin(question:string, retry:boolean, startedAt:number) {
    if(this.active)return;
    const request:Request={question,retry,startedAt,answer:"",step:"질문 전송 중",ended:false};
    this.pending.add(request);
    this.active=request;
    return request;
  }

  view(request:Request, chat:string|undefined, render:ReplyView):ReplyView {
    const live=()=>this.pending.has(request) && !request.ended;
    return {
      start:turn=>{
        if(!live() || request!==this.active || request.turn)return;
        request.chat=chat;
        request.turn=turn;
        render.start(turn);
      },
      progress:step=>{
        if(!live())return;
        request.step=step;
        if(this.active===request)render.progress(step);
      },
      text:value=>{
        if(!live())return;
        request.answer=typeof value==="function" ? value(request.answer) : value;
        if(this.active===request)render.text(request.answer);
      },
    };
  }

  watch(request:Request, chat:string, turn:string) {
    if(!this.owns(request) || !request.ended)throw new Error("stale turn");
    request.chat=chat;
    request.turn=turn;
    request.checking=new AbortController();
    return request.checking.signal;
  }

  leave() {
    if(!this.active?.turn || !this.active.chat || (this.active.ended && !this.active.checking))return false;
    this.active.checking?.abort();
    this.active=undefined;
    return true;
  }

  rejoin(chat:Chat) {
    const head=chat.turns.at(-1);
    if(this.active || !head || head.id!==chat.head || head.status!=="running")return;
    for(const request of this.pending){
      if(!request.ended && request.chat===chat.id && request.turn===head.id){
        this.active=request;
        return request;
      }
    }
  }

  // Remove eligibility for rejoin before any asynchronous document cleanup.
  end(request:Request) {
    request.ended=true;
    return this.active===request;
  }

  finish(request:Request) {
    if(!this.pending.delete(request))return "stale";
    if(request!==this.active)return "background";
    this.active=undefined;
    return "foreground";
  }

  clear() {
    for(const request of this.pending)request.checking?.abort();
    this.pending.clear();
    this.active=undefined;
  }
}
