import type { WorkingEdit } from "./onedit";

// This account binding serves saved data even when no model is available.
export const OFFLINE_MODEL = "offline";
export const OFFLINE_NOTICE = "현재 사용할 수 있는 내부 AI가 없습니다. 관리자가 연결과 권한을 설정한 뒤 새로고침하세요.";

// One request, one turn. A dropped stream is reconciled by GET, never by replaying POST.
export class StreamInterrupted extends Error {}

export class TemporaryReadFailure extends Error {}

// Only the transcript GET of an already accepted turn may use this window.
// After the fast window a visible chat can keep checking at a lower rate.
// Leaving the chat cancels that read. Auth and permission errors are final.
type ReadWait={signal:AbortSignal; visible:()=>boolean};
export async function recoverTranscript<T>(read:(signal:AbortSignal)=>Promise<T>, onWait?:()=>ReadWait) {
  const deadline=AbortSignal.timeout(15000);
  let waiting:ReadWait|undefined;
  let delay=250;
  while(true) {
    if(deadline.aborted && !waiting && onWait) waiting=onWait();
    const signal=waiting?.signal ?? deadline;
    signal.throwIfAborted();
    try {
      if(!waiting || waiting.visible())
        return await read(AbortSignal.any([signal,AbortSignal.timeout(4000)]));
    } catch(error) {
      if(!(error instanceof TemporaryReadFailure || error instanceof TypeError ||
        (error instanceof DOMException && error.name==="TimeoutError"))) throw error;
    }
    await new Promise(resolve=>setTimeout(resolve,waiting ? 5000 : delay));
    delay=Math.min(delay*2,1500);
  }
}

export async function* turnEvents(body: ReadableStream<Uint8Array>) {
  const reader = body.getReader();
  const decoder = new TextDecoder("utf-8", { fatal: true });
  let pending = "";
  let turn: string | undefined;
  try {
    while (true) {
      const chunk = await reader.read();
      if (chunk.done) throw new StreamInterrupted();
      pending += decoder.decode(chunk.value, { stream: true });
      const frames = pending.split(/\r?\n\r?\n/);
      pending = frames.pop()!;
      for (const frame of frames) {
        if (!frame.startsWith("data:")) continue;
        const event = JSON.parse(frame.slice(5));
        if (event.type === "start") {
          if (turn || !event.value || typeof event.value !== "string") throw new StreamInterrupted();
          turn = event.value;
        }
        if (!turn || (event.type === "done" && event.value?.turn !== turn))
          throw new StreamInterrupted();
        if (["delta", "retry"].includes(event.type) && typeof event.value !== "string")
          throw new StreamInterrupted();
        if (event.type==="done" && event.value.receipts?.some((r:{operation:string})=>r.operation==="cancel_reason"))
          event.value.error="memory_changed";
        yield event;
        if (event.type === "done") return;
      }
    }
  } catch (cause) {
    throw new StreamInterrupted("stream_interrupted", { cause });
  } finally {
    reader.releaseLock();
  }
}

const notices: Record<string, string> = {
  conflicting_source_scope: "이번 질문과 첨부만 사용하려면 문서·답변·스킬 선택을 해제해 주세요.",
  provider_key_rejected: "모델 인증이 거부됐습니다. 관리자에게 연결 설정 확인을 요청하세요.",
  provider_incomplete: "모델이 응답을 끝까지 보내지 않았습니다. 받은 내용을 확인하고 재생성하세요.",
  provider_price_limit: "승인 단가와 맞지 않아 전송을 중단했습니다. 다른 모델을 선택하거나 관리자에게 단가 확인을 요청하세요.",
  approved_zdr_route_or_capability_unavailable: "지정된 모델 경로의 지원 조건을 확인하지 못했습니다. 다른 모델을 선택하세요.",
  provider_route_or_model_unavailable: "현재 지정된 모델에 연결할 수 없습니다. 잠시 후 다시 시도하거나 다른 모델을 선택하세요.",
  provider_rate_limit: "모델 요청이 몰려 있습니다. 잠시 후 다시 시도하세요.",
  provider_payment_or_limit: "모델 사용 한도에 도달했습니다. 관리자에게 잔액과 한도를 확인해 주세요.",
  provider_network_or_status: "모델 서버에 연결하지 못했습니다. 잠시 후 다시 시도하세요.",
  provider_permission_or_privacy_policy: "현재 계정의 모델 사용 권한을 확인하세요.",
  solar_45_snapshot_unavailable: "현재 Solar 모델을 사용할 수 없습니다. 다른 모델을 선택하세요.",
  empty_body: "모델이 답변 본문을 보내지 않았습니다. 재생성을 눌러 다시 시도하세요.",
  editor_changed: "작업 문서나 선택이 바뀌어 중단했습니다. 최신 문서에서 다시 선택하세요.",
  time_budget: "응답 시간이 초과됐습니다. 생성된 부분을 확인한 뒤 이어서 요청하세요.",
  provider_rejected_model_tools_or_effort: "모델 서비스에서 요청 형식을 거부했습니다.",
  unexpected_tool_call: "모델이 서식 정리 대신 도구를 요청했습니다.",
  token_budget: "이번 요청의 처리 한도에 도달했습니다. 작업을 나누어 요청하세요.",
  max_output_tokens: "답변 길이 한도에 도달했습니다. 이어서 작성을 요청하세요.",
  source_recovery_budget: "원문을 모두 읽지 못했습니다. 필요한 자료나 범위를 좁혀 주세요.",
  memory_changed: "참조한 기억이나 개인화 설정이 변경되어 작성을 중단했습니다. 최신 내용으로 다시 요청하세요.",
  transcript_unavailable: "녹취록 권한이나 원문을 다시 확인할 수 없어 답변을 표시하지 않았습니다. 연결 상태와 최신 녹취록을 확인한 뒤 다시 선택하세요.",
  permissions_changed: "참조 권한이 변경되어 중단했습니다. 질문은 남아 있습니다. 업무공간에서 권한을 확인한 뒤 다시 요청하세요.",
  EmbeddingError: "자료 색인에 문제가 생겼습니다. 업무공간에서 색인 상태를 확인하세요.",
};

export function responseNotice(reason: string) {
  if (Object.hasOwn(notices, reason)) return notices[reason];
  if (["stream_interrupted", "invalid_response", "invalid_text_delta", "provider_stream_error", "incomplete_provider_stream",
       "events_after_end"].includes(reason))
    return "모델 응답을 끝까지 받지 못했습니다. 저장된 내용을 확인하고 필요하면 재생성하세요.";
  return "답변을 완료하지 못했습니다. 대화 기록을 확인한 뒤 다시 요청하세요.";
}

export function policyFormatNotice(reason?:string, turn?:{answer:string;initialDraft?:string}) {
  if (turn?.initialDraft) {
    const message=reason==="document_editor_unavailable" ? "Gemma 4 편집 연결이 설정되지 않았습니다." :
      reason==="time_budget" ? "서식 적용 시간이 초과됐습니다." :
      reason==="max_output_tokens" ? "최종안 작성 중 출력 한도에 도달했습니다." :
      "최종안을 완성하지 못했습니다.";
    return message+" ‘최초 원고 보기’에서 원고를 확인하거나 입력창으로 복구할 수 있습니다.";
  }
  if (turn && !turn.answer) return responseNotice(reason ?? "");
  // Older stored turns returned the first draft directly as the answer.
  if (reason==="policy_citations_changed") return "서식 정리 중 근거 번호나 인용 횟수가 달라져 1차 원고를 표시합니다. 문장과 출처를 확인하세요.";
  const message="구성과 서식 정리를 완료하지 못해 1차 원고를 표시합니다.";
  return reason && reason!=="policy_format_unavailable" ? message+" "+responseNotice(reason) : message;
}

const toolLabel:Record<string,string>={
  search_public:"공공 자료원 검색 중", read_public:"공공 자료원 상세 확인 중", kosis_values:"국가통계 수치 조회 중",
  analyze_public_file:"공공데이터 파일 분석 중",
  consult_law:"법령과 관련 자료 확인 중", compare_public:"자료원 간 수치 비교 중",
  search:"관련 자료 검색 중", search_in:"문서 안에서 검색 중", read:"원문 읽는 중",
  related:"연관 자료 확인 중", web_search_call:"공개 웹 검색 중", search_web:"웹 검색 중", mcp_call:"연결 자료 조회 중",
  prepare_collection:"문서 취합 준비 중",request_tools:"필요한 도구 준비 중", writing_method:"작성법 확인 중", memory:"기억 확인 중", calculate:"계산 중",
};

type SavedReply = {
  turn:string; status:string; commitSeconds?:number; error?:string; documentProposal?:WorkingEdit["target"];
  receipts?:{operation?:string}[];
};

// Emit the first visible text immediately. Buffer only later fragments in a
// burst, and never let a pending timer leak into a retry or a different send.
export async function readReply(body:ReadableStream<Uint8Array>, view:{
  start:(turn:string)=>void;
  progress:(label:string)=>void;
  text:(value:string | ((old:string)=>string))=>void;
}):Promise<SavedReply> {
  let fragment="", phase="", transcript=false;
  let timer:ReturnType<typeof setTimeout> | undefined;
  function flush() {
    clearTimeout(timer);
    timer=undefined;
    const chunk=fragment;
    fragment="";
    if (chunk) view.text(old=>old+chunk);
  }
  try {
    for await (const {type,value} of turnEvents(body)) {
      switch(type) {
        case "start":
          view.start(value);
          view.progress("요청 확인 중");
          break;
        case "writing_progress":
          if (Number.isSafeInteger(value?.chars) && value.chars>0 && ["draft","format"].includes(value.stage)) {
            phase=(value.stage==="draft"?"1/2 초안 작성 중":"2/2 Gemma 4 편집 중")+" · "+value.chars.toLocaleString("ko-KR")+"자 수신";
            view.progress(phase);
          }
          break;
        case "phase":
          if (value==="public_results" || value==="public_unverified") {
            view.progress(value==="public_results"?"공공 자료원 조회 완료 · 답변 준비 중":"공공 자료원 근거 미확인 · 답변 준비 중");
            break;
          }
          if (value==="source_private") {
            transcript=true;
            phase="녹취록 분석 중 · 권한 확인 후 답변이 표시됩니다";
          } else if (value==="source_recheck") phase="녹취록 접근 권한과 원문 다시 확인 중";
          else if (value==="policy_content") phase="1/2 내용 작성 중";
          else if (value==="policy_format") phase="2/2 Gemma 4 편집 중";
          else if (value==="policy_format_retry") phase="2/2 Gemma 4 편집 재시도 중";
          else break;
          view.progress(phase);
          break;
        case "tool":
          view.progress((phase ? phase+" · " : "")+(toolLabel[value] ?? "도구 사용 중"));
          break;
        case "retry":
          flush();
          view.text(value);
          view.progress(phase || "답변 다시 생성 중");
          break;
        case "delta":
          if (timer===undefined) {
            view.progress(phase || "답변 작성 중");
            view.text(old=>old+value);
            timer=setTimeout(flush,60);
          } else fragment+=value;
          break;
        case "done":
          flush();
          view.progress("대화 저장 확인 중");
          return transcript && value.error==="permissions_changed" ? {...value, error:"transcript_unavailable"} : value;
      }
    }
    throw new StreamInterrupted();
  } finally {
    clearTimeout(timer);
  }
}

// Restart an immutable GET from byte zero, or re-present exactly one
// idempotent opening request. Never wrap an ordinary POST or a model stream.
async function transfer<T>(url:string, request:RequestInit, read:(r:Response)=>Promise<T>) {
  // A large file may already have streamed for minutes before the first failure.
  let deadline:number|undefined;
  let delay=250;
  function exhausted() {
    deadline ??= performance.now()+15000;
    return performance.now()+delay>=deadline;
  }
  for(;;) {
    request.signal?.throwIfAborted();
    try {
      const response=await fetch(url,request);
      if(![502,503,504].includes(response.status) || exhausted())
        return await read(response);
      void response.body?.cancel().catch(()=>{});
    } catch(error) {
      if(!(error instanceof TypeError) || exhausted()) throw error;
    }
    await new Promise(resolve=>setTimeout(resolve,delay));
    delay=Math.min(delay*2,1500);
  }
}

export function downloadFile<T>(url:string, headers:Record<string,string>, read:(r:Response)=>Promise<T>, signal?:AbortSignal) {
  return transfer(url,{method:"GET",headers:{...headers},cache:"no-store",redirect:"error",signal}, read);
}

export async function downloadBlob(r:Response) {
  if([502,503,504].includes(r.status)) throw Error("지금은 파일을 받을 수 없습니다. 잠시 후 원본 다운로드를 다시 누르세요.");
  if(r.status!==200) throw Error("원본을 열 수 없습니다");
  const size=r.headers.get("Content-Length");
  const checkSize=(length:number)=>{
    if(size!==null && !r.headers.has("Content-Encoding") && Number(size)!==length)
      throw new TypeError("incomplete_download");
  };
  const expected=r.headers.get("X-Galpi-SHA256");
  if(expected===null) {
    const data=await r.blob();
    checkSize(data.size);
    return data;
  }
  // Digest the received buffer directly. Avoid a browser Blob round trip
  // before verification and only create the download after it succeeds.
  const data=await r.arrayBuffer();
  checkSize(data.byteLength);
  if(!crypto.subtle)throw Error("원본 확인을 위해 보안 연결에서 다시 다운로드하세요.");
  const bytes=await crypto.subtle.digest("SHA-256",data);
  const hash=Array.from(new Uint8Array(bytes),b=>b.toString(16).padStart(2,"0")).join("");
  if(hash!==expected)throw new TypeError("changed_download");
  return new Blob([data],{type:r.headers.get("Content-Type") ?? ""});
}

function newRequestId() {
  const nonce=Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,"0")).join("");
  return Math.floor(Date.now()/1000)+"-"+nonce;
}

// One unresolved first message per composer. Persist only an opaque receipt
// and a salted fingerprint in the account's tab storage, never a send action.
export function openingReceipt(store:{read:(id:string)=>string;write:(id:string,value:string)=>boolean}) {
  const slot="pending/opening";
  let saved=store.read(slot);
  let volatile:{request:string;id:string}|undefined;
  return {
    clear() {
      saved="";
      volatile=undefined;
      store.write(slot,"");
    },
    async claim(url:string, account:string|null, body:string, routes:string[]=[]) {
      // A reload can change the default storage model. Try only routes
      // currently offered by the server. Never load a URL from tab storage.
      const candidates=new Set([url,...routes]);
      const request=(path:string)=>JSON.stringify([path,account,body]);
      if(!crypto.subtle) {
        // Insecure development origins lack SubtleCrypto. Keep this tab only.
        for(const path of candidates)
          if(volatile?.request===request(path)) return {url:path,id:volatile.id};
        volatile={request:request(url),id:newRequestId()};
        return {url,id:volatile.id};
      }
      const old=/^(\d{10}-[a-f0-9]{32}) ([a-f0-9]{64})$/.exec(saved);
      async function fingerprint(id:string,path:string) {
        const digest=await crypto.subtle.digest("SHA-256",new TextEncoder().encode(id+request(path)));
        return Array.from(new Uint8Array(digest),b=>b.toString(16).padStart(2,"0")).join("");
      }
      if(old) for(const path of candidates)
        if(await fingerprint(old[1],path)===old[2]) return {url:path,id:old[1]};
      const id=newRequestId();
      saved=id+" "+await fingerprint(id,url);
      store.write(slot,saved);
      return {url,id};
    },
  };
}

export async function postTurn(
  url: string, auth: Record<string,string>,
  payload: {text:string; files:string[]; onedit?:unknown; [key:string]:unknown},
  options: {preview:boolean; common:boolean; opening?:boolean; receipt?:ReturnType<typeof openingReceipt>;
            commonOpenings?:string[];signal?:AbortSignal},
) {
  // Applies to chat, plugin requests and the skill studio before allocating
  // an opening receipt or attempting any network request.
  if(payload.model===OFFLINE_MODEL)throw Error(OFFLINE_NOTICE);
  const body=JSON.stringify(payload);
  const request:RequestInit = {
    signal:options.signal,
    method: "POST",
    headers: {...auth, "Content-Type":"application/json"},
    body,
  };
  let res:Response;
  if(options.opening && options.common && !options.preview && url.endsWith("/chats/new/send")) {
    const headers=new Headers(request.headers);
    const opening=options.receipt
      ? await options.receipt.claim(url,headers.get("X-Galpi-Workspace"),body,options.commonOpenings)
      : {url,id:newRequestId()};
    headers.set("X-Galpi-Request",opening.id);
    // An older server must not treat a retry as a second unkeyed send.
    const once=opening.url.slice(0,-5)+"/once/send";
    try {
      res=await transfer(once,{...request,headers,redirect:"error"},async response=>response);
      if([502,503,504].includes(res.status) &&
         (res.status!==503 || (await res.clone().json().catch(()=>null))?.detail!=="attachment_storage_unavailable"))
        throw Error("unknown_acceptance");
    } catch {
      throw Error(options.receipt
        ? "접수 여부를 확인하지 못했습니다. 연결이 복구되면 내용을 바꾸지 않고 다시 전송하세요. 이미 접수된 경우 기존 대화가 열립니다."
        : "접수 여부를 확인하지 못했습니다. 다시 보내기 전에 최근 대화를 확인하세요.");
    }
    if(res.ok && res.body && res.headers.get("X-Galpi-Chat") && res.headers.get("X-Galpi-Turn"))
      options.receipt?.clear();
  } else res=await fetch(url,request);
  if (options.preview && res.status === 429) throw Error("테스트 웹의 요청 한도에 도달했거나 다른 응답이 진행 중입니다.");
  if (!res.ok || !res.body) {
    const failure=await res.json().catch(()=>({}));
    if (res.status === 429 && failure.detail==="chat_capacity")
      throw Error("동시에 처리할 수 있는 요청 수에 도달했습니다. 잠시 후 다시 전송해 주세요.");
    if (res.status === 429 && failure.detail==="chat_rate_limit")
      throw Error("선택한 모델이 분당 처리할 수 있는 요청 수에 도달했습니다. 잠시 후 다시 전송해 주세요.");
    if (failure.detail==="ai_unavailable") throw Error(OFFLINE_NOTICE);
    if (failure.detail==="model_unavailable") throw Error("선택한 모델을 사용할 수 없습니다. 새로고침한 뒤 사용 가능한 모델을 확인하세요.");
    if (failure.detail==="attachment_storage_unavailable")
      throw Error("첨부 원본을 확인할 수 없어 전송하지 않았습니다. 잠시 후 다시 시도하거나 같은 원본을 다시 첨부하세요.");
    if (failure.detail==="expired_request_id") throw Error("접수 번호가 만료됐습니다. 기기의 날짜와 시간, 최근 대화를 확인한 뒤 새 대화를 시작하세요.");
    if (failure.detail==="request_mismatch") throw Error("다른 요청과 접수 번호가 겹쳤습니다. 최근 대화를 확인하세요.");
    if (failure.detail==="conflicting_source_scope") throw Error(notices.conflicting_source_scope);
    if (failure.detail==="skill_source_required") throw Error("이 스킬에서 지정한 자료원을 검색해 결과를 첨부하세요.");
    if (failure.detail==="connector_selection_expired") throw Error("만료되었거나 권한이 바뀐 자료가 있습니다. 첨부한 자료 목록을 열어 해당 자료를 제거하거나 다시 검색하세요.");
    if (failure.detail==="incompatible_connector") throw Error("이번 요청에는 자료원을 첨부할 수 없습니다. 첨부를 해제하고 다시 시도하세요.");
    if (failure.detail==="connected_source_unavailable") throw Error("현재 모델에서 이 자료의 외부 연결을 사용할 수 없습니다. 원래 모델과 업무를 확인하세요.");
    if (failure.detail==="previous_private") throw Error("이전 자료의 전송 범위가 다릅니다. 업무공간에서 두 모델의 공동 사용을 허용하거나 원래 모델을 선택하세요.");
    if (failure.detail==="resume_unavailable") throw Error("이어 쓸 수 없습니다. 이전 답변의 모델과 자료 이용 권한을 확인하세요.");
    if (failure.detail==="ambiguous_attachments") throw Error("사용할 첨부를 특정할 수 없습니다. 원하는 파일만 다시 선택해 주세요.");
    if (failure.detail==="conflicting_source_scope") throw Error("지정한 자료 범위와 문서·답변 선택이 충돌합니다. 사용할 자료만 선택해 주세요.");
    if (failure.detail==="retry_unavailable") throw Error("다시 답변받을 질문을 확인할 수 없습니다. 대화를 다시 열어 주세요.");
    if (failure.detail==="target_unavailable") throw Error("참조할 답변을 사용할 수 없습니다. 현재 대화에서 다시 선택하세요.");
    if (failure.detail==="different_work_scope") throw Error("자료의 업무 범위가 다릅니다. 업무공간에서 해당 버전의 연결을 확인하세요.");
    if(payload.onedit) {
      if(typeof failure.detail==="string" && /^(editor_|form_)/.test(failure.detail))throw Error(failure.detail);
    }
    if (failure.detail==="refresh_chat" && options.common) throw Error("다른 기기에서 대화가 바뀌어 전송을 멈췄습니다. 최신 답변을 확인하고 다시 보내세요.");
    if (res.status === 409) throw Error("대화가 변경됐습니다. 목록에서 다시 열어 주세요.");
    if (res.status === 403) throw Error("자료와 메시지 전송 권한을 확인해 주세요.");
    throw Error("전송할 수 없습니다 (" + res.status + "). 입력 내용과 대화 설정을 확인해 주세요.");
  }
  return {headers:res.headers, body:res.body};
}
