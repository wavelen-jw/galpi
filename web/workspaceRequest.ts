import {TemporaryReadFailure} from "./turnStream.ts";

export async function workspaceRequest(
  base: string,
  auth: Record<string, string>,
  hosted: boolean,
  demoEnabled: boolean | undefined,
  path: string,
  method = "GET",
  body?: unknown,
  signal?: AbortSignal,
) {
  const moving=method==="PUT"&&/^\/files\/[^/]+\/workspace$/.test(path);
  // Bound metadata reads, including response bodies. Never automatically replay a write.
  const libraryRead=(method==="GET" && (/^\/files\/[^/]+\/(versions|index)$/.test(path) ||
    path==="/workspace-bin" || path==="/workspace-bin?policy=true" || path.startsWith("/workspace-hub?"))) ||
    (method==="POST" && (path.startsWith("/account/library/") || /^\/files\/[^/]+\/versions\/compare$/.test(path)));
  const deadline=signal ?? (moving || libraryRead ? AbortSignal.timeout(20000) : undefined);
  const failure=(error:unknown):never=>{
    if(libraryRead && deadline?.reason?.name==="TimeoutError")
      throw Error("파일 정보를 불러오는 데 시간이 걸립니다. 잠시 후 다시 시도하세요.",{cause:error});
    throw error;
  };
  const r = await fetch(base + path, {
    signal:deadline,
    method,
    headers: {
      ...auth,
      "Content-Type": "application/json",
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  }).catch(failure);
  if (!r.ok) {
    if(path==="/experience"){
      if(r.status===409)throw Error("다른 창에서 체험 자료가 변경됐습니다. 편집 중인 내용을 내려받고 다시 열어 주세요.");
      if(r.status===413)throw Error("보관 문서를 포함해 20개까지 저장할 수 있습니다. 불필요한 문서를 지워 주세요.");
    }
    if (method==="GET" && [502,503,504].includes(r.status) && path.startsWith("/chats/"))
      throw new TemporaryReadFailure("저장된 대화에 연결하지 못했습니다. 잠시 후 다시 확인해 주세요.");
    if (r.status===503 && (await r.clone().json().catch(()=>null))?.detail==="storage_unavailable")
      throw Error("저장소에 연결하지 못했습니다. 잠시 후 처리 결과를 확인해 주세요.");
    if (r.status===409 && (path.includes("/versions") || (method==="DELETE" && path.startsWith("/files/")))) {
      const {detail}=await r.json().catch(()=>({}));
      if(detail==="history_live")throw Error("공동편집 중에는 복원할 수 없습니다. 관리자가 공동 작업본을 저장하고 공동편집을 종료한 뒤 복원하세요.");
      if(detail==="history_draft")throw Error("온편집에 임시본이 있습니다. 먼저 저장하고 다시 시도해 주세요.");
      if(detail==="two_finals")throw Error("각 문서에 확정본이 있습니다. 하나만 남기고 확정을 해제해 주세요.");
      if(detail==="history_scope")throw Error("같은 업무공간에 있는 문서만 묶을 수 있습니다.");
      if(detail==="original_unavailable")throw Error("원본 파일을 확인할 수 없어 복원하지 않았습니다.");
      throw Error("다른 곳에서 버전이 변경되었습니다. 업무공간을 다시 열고 확인해 주세요.");
    }
    if (demoEnabled && r.status === 429) throw Error("테스트 웹의 요청 한도에 도달했습니다. 저장된 대화와 예시는 계속 볼 수 있습니다.");
    if (r.status === 401) throw Error(hosted ? "로그인 시간이 지나거나 계정이 바뀌었습니다. 새로고침 후 다시 접속하세요." : "접속 정보를 확인해 주세요.");
    if ((path.includes("workspace") || path.startsWith("/memories/")) && [404,409,422].includes(r.status)) {
      const {detail}=await r.clone().json().catch(()=>({}));
      if(moving&&detail==="history_changed")throw Error("버전이 변경되어 이동하지 않았습니다. 최신 버전을 확인한 뒤 다시 이동하세요.");
      if(moving&&detail==="work_link_changed")throw Error("파일 위치가 이미 변경됐습니다. 현재 위치를 확인하세요.");
      if(detail==="workspace_name_exists")throw Error("같은 이름의 업무공간이 있습니다.");
      if(detail==="bin_changed")throw Error("휴지통 내용이 바뀌어 비우지 않았습니다. 목록을 다시 확인하세요.");
      if(detail==="history_draft")throw Error("미저장 임시본을 먼저 저장하세요.");
      if(detail==="shared_history")throw Error("공유 중인 문서입니다. 공유 관리에서 권한을 먼저 확인하세요.");
      if(detail==="workspace_has_children")throw Error("하위 업무공간이 남아 있어 삭제할 수 없습니다.");
      if(detail==="workspace_not_empty")throw Error("연결된 파일·대화·기억이 있는 업무공간은 삭제할 수 없습니다.");
      if(detail==="work_scope_unavailable")throw Error("업무공간을 찾을 수 없습니다. 목록을 다시 불러와 주세요.");
      if(detail==="duplicate_imported_memory")throw Error("이 범위에 같은 기억이 있습니다. 내용이나 적용 범위를 바꿔 주세요.");
      if(detail==="invalid_workspace_title")throw Error("사용할 수 있는 업무공간 이름을 입력해 주세요.");
    }
    if (r.status === 409 && (path.includes("workspace") || path.startsWith("/decisions"))) {
      const {detail}=await r.json().catch(()=>({}));
      if (detail==="work_files_need_same_scope") throw Error("업무공간에서 이 대화에 첨부하거나 저장한 파일의 업무 범위를 먼저 맞춰 주세요.");
      if (detail==="linked_chat_requires_new_branch") throw Error("분기 또는 기억과 연결된 대화입니다. 업무를 바꾸려면 새 대화를 사용하세요.");
      throw Error("원문, 업무 연결 또는 이전 결정이 달라졌습니다. 목록을 확인하고 다시 선택하세요.");
    }
    if (r.status === 403) throw Error("이 작업에 필요한 권한을 확인해 주세요.");
    if (r.status === 404) throw Error("요청한 대화 또는 자료를 찾을 수 없습니다.");
    throw Error("요청을 완료하지 못했습니다 (" + r.status + "). 다시 시도해 주세요.");
  }
  return r.json().catch(failure);
}
