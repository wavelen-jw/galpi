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
  provider_key_rejected: "모델 인증이 거부됐습니다. 관리자에게 연결 설정 확인을 요청하세요.",
  provider_rate_limit: "모델 요청이 몰려 있습니다. 잠시 후 다시 시도하세요.",
  provider_payment_or_limit: "모델 사용 한도에 도달했습니다. 관리자에게 잔액과 한도를 확인해 주세요.",
  provider_network_or_status: "모델 서버에 연결하지 못했습니다. 잠시 후 다시 시도하세요.",
  provider_permission_or_privacy_policy: "현재 계정의 모델 사용 권한을 확인하세요.",
  solar_45_snapshot_unavailable: "현재 Solar 모델을 사용할 수 없습니다. 다른 모델을 선택하세요.",
  empty_body: "모델이 답변 본문을 보내지 않았습니다. 재생성을 눌러 다시 시도하세요.",
  time_budget: "응답 시간이 초과됐습니다. 생성된 부분을 확인한 뒤 이어서 요청하세요.",
  token_budget: "이번 요청의 처리 한도에 도달했습니다. 작업을 나누어 요청하세요.",
  max_output_tokens: "답변 길이 한도에 도달했습니다. 이어서 작성을 요청하세요.",
  source_recovery_budget: "원문을 모두 읽지 못했습니다. 필요한 자료나 범위를 좁혀 주세요.",
  permissions_changed: "자료 접근 설정이 바뀌었습니다. 내 자료에서 권한을 확인하세요.",
  memory_changed: "기억이 변경되어 응답을 중단했습니다. 변경 내용을 확인하고 다시 요청하세요.",
  EmbeddingError: "자료 색인에 문제가 생겼습니다. 내 자료에서 색인 상태를 확인하세요.",
};

export function responseNotice(reason: string) {
  if (Object.hasOwn(notices, reason)) return notices[reason];
  if (["stream_interrupted", "invalid_response", "invalid_text_delta", "provider_stream_error",
       "events_after_end"].includes(reason))
    return "모델 응답을 끝까지 받지 못했습니다. 저장된 내용을 확인하고 필요하면 재생성하세요.";
  return "답변을 완료하지 못했습니다. 대화 기록을 확인한 뒤 다시 요청하세요.";
}
