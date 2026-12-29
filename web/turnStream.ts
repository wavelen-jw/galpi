import type { WorkingEdit } from "./onedit";

// One request, one turn. A dropped stream is reconciled by GET, never by replaying POST.
export class StreamInterrupted extends Error {}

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
  provider_price_limit: "공급자 요금이 설정된 단가 조건과 달라 질문을 보내지 않았습니다. 다른 모델을 선택하세요.",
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
  search:"관련 자료 검색 중", search_in:"문서 안에서 검색 중", read:"원문 읽는 중",
  related:"연관 자료 확인 중", web_search_call:"공개 웹 검색 중", search_web:"웹 검색 중", mcp_call:"연결 자료 조회 중",
  prepare_collection:"자료 취합 준비 중",request_tools:"필요한 도구 준비 중", writing_method:"작성법 확인 중", memory:"기억 확인 중", calculate:"계산 중",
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
  let fragment="", phase="";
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
          if (value==="policy_content") phase="1/2 내용 작성 중";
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
          return value;
      }
    }
    throw new StreamInterrupted();
  } finally {
    clearTimeout(timer);
  }
}

export async function postTurn(
  url: string, auth: Record<string,string>,
  payload: {text:string; files:string[]; onedit?:unknown; [key:string]:unknown},
  options: {preview:boolean; common:boolean},
) {
  const res = await fetch(url, {
    method: "POST",
    headers: {...auth, "Content-Type":"application/json"},
    body: JSON.stringify(payload),
  });
  if (options.preview && res.status === 429) throw Error("테스트 웹의 요청 한도에 도달했거나 다른 응답이 진행 중입니다.");
  if (!res.ok || !res.body) {
    const failure=await res.json().catch(()=>({}));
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
    if (failure.detail==="different_work_scope") throw Error("자료의 업무 범위가 다릅니다. 업무공간에서 해당 판본의 연결을 확인하세요.");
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
