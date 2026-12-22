export const friendly: Record<string, string> = {
  editor_draft_conflict: "다른 작업본과 충돌했습니다. 새 파일명으로 저장하거나 다운로드한 뒤 최신 작업본을 여세요.",
  editor_empty_required: "현재 문서를 닫은 후 임시본을 여세요.",
  DRAFT_CONFLICT: "임시본이 충돌했습니다. 새 파일명으로 저장하거나 다운로드하세요.",
  editor_writing_changed: "작성 스킬이 바뀌었습니다. 최신 내용을 확인하고 다시 선택하세요.",
  editor_writing_selection: "지정한 자료를 확인하세요. 서식과 제출본은 서로 다른 파일이어야 합니다.",
  editor_writing_library: "기본 작성 스킬을 확인하지 못했습니다. 다른 문서 작업은 계속할 수 있습니다.",
  editor_writing_empty: "저장할 작성법의 내용을 확인하세요.",
  editor_template: "내용을 비운 편집 가능한 HWPX 파일을 선택하세요.",
  editor_template_gone: "서식 연결이나 원본 판본이 바뀌었습니다. 업무공간에서 판본을 확인하세요.",
  editor_template_save: "서식 사본을 먼저 저장한 뒤 새 문서에서 작업하세요.",
  editor_weekly_cover: "요약과 제출본의 순서 또는 판본이 다릅니다. 취합 목록과 요약을 다시 확인하세요.",
  editor_weekly_partial: "제출본에 일부만 추출된 파일이 있어 전체 요약을 만들 수 없습니다. 원본 취합은 가능합니다.",
  editor_weekly_file: "열 수 있는 HWPX 제출본을 두 개 이상 선택하세요.",
  editor_weekly_duplicate: "같은 원본을 두 번 선택했습니다. 파일과 판본을 확인해 주세요.",
  editor_weekly_changed: "제출본이나 판본이 바뀌었습니다. 목록에서 다시 선택하세요.",
  editor_weekly_runtime: "온편집의 취합 기능을 불러올 수 없습니다. 편집기 버전을 확인해 주세요.",
  editor_weekly_worker: "제출본을 함께 처리할 수 없습니다. 문서 구조와 크기를 확인하세요.",
  editor_weekly_size: "취합할 자료의 전체 용량이 문서 처리 범위를 넘었습니다.",
  editor_weekly_busy: "다른 문서를 취합하고 있습니다. 잠시 후 다시 시도하세요.",
  editor_weekly_integrity: "취합본과 원본의 본문 또는 표가 일치하지 않아 전달을 중단했습니다.",
  different_work_scope: "현재 업무와 자료의 범위가 다릅니다. 자료의 연결을 확인하세요.",
  press_missing: "제목과 본문을 확인해 주세요. 채팅의 원문은 보존됩니다.",
  press_time: "이전 배치에 입력한 시각이 남아 있습니다. 보도시점을 확인해 주세요.",
  press_merge: "온편집이 병합표가 있는 문서를 준비하지 못했습니다(INVALID_SPEC). 문안과 원본은 그대로입니다. 일반 표로 다시 미리 볼 수 있습니다.",
  press_markup: "본문에 복합 목록, 그림 또는 지원되지 않는 표시가 있습니다. 일반 문단이나 표로 정리해 주세요.",
  press_changed: "온편집에서 원문 또는 표의 배치를 확인하지 못했습니다. 적용하지 않았습니다.",
  press_layout: "온편집이 미리보기를 준비하지 못했습니다(prepareDocument · INVALID_SPEC). 문안은 그대로입니다. 표와 본문을 확인한 뒤 다시 시도하세요.",
  report_version: "이 온편집 버전은 보고서의 줄 수를 확인할 수 없습니다. 일반 한글 문서로 열어 직접 확인하세요.",
  report_one_page: "한 쪽 맞춤을 확인할 수 없습니다. 본문과 줄 간격을 다시 미리 보세요.",
  report_fit: "문단 기호와 본문·표의 배치를 확인하고 다시 미리 보세요.",
  report_layout: "보고서 형식이나 표·문단의 페이지 배치를 확인하지 못했습니다. 본문을 유지했으니 고친 뒤 다시 미리 보세요.",
  edit_preview: "선택한 범위의 서식이나 문서의 페이지 배치를 확인할 수 없어 적용하지 않았습니다. 선택을 확인하거나 편집기에서 직접 수정하세요.",
  editor_empty_range: "읽을 수 있는 문단이 없습니다. 시작 위치를 바꾸거나 문서에서 글을 선택하세요.",
  editor_unknown_target: "원문이나 수정할 위치를 확인하지 못했습니다. 변경하지 않았습니다. 문서에서 해당 글을 선택하세요.",
  form_scan_invalid: "표나 문단의 전체 구조를 확인하지 못했습니다. 원본과 작성 범위를 확인하세요.",
  form_too_large: "한 번에 확인할 수 있는 범위를 넘었습니다. ‘작성 구역’에서 표가 포함된 블록을 나눠 다시 요청하세요. 예를 들어 1:1-2는 1구역의 처음 두 블록입니다.",
  form_stale: "서식이나 대화가 변경되었거나 시간이 지났습니다. 최신 서식을 다시 읽어 주세요.",
  form_no_targets: "이 범위에 작성 가능한 단일 문단이나 셀이 없습니다. 중첩표·복수 문단·혼합 서식은 직접 편집하거나 다른 위치를 선택하세요.",
  form_invalid_answer: "안전하게 연결할 수 있는 서식 작성안을 받지 못했습니다. 문서는 변경되지 않았습니다.",
  form_value: "빈 값, 원문과 같은 값, 줄바꿈 또는 편집할 수 없는 항목이 있습니다.",
  form_batch_limit: "한 제안에 최대 16건, 각 4,000자, 전체 16,000자까지 작성할 수 있습니다.",
  TRANSACTION_ROLLED_BACK: "편집기가 변경을 모두 되돌렸습니다. 서식을 다시 읽어 주세요.",
  RECOVERY_REQUIRED: "문서 복구 상태를 확인할 수 없어 편집을 중단했습니다. 저장본을 확인한 뒤 문서를 다시 여세요.",
  editor_release_changed: "온편집 버전이 바뀌었습니다. 작업을 저장하고 채팅 화면을 새로고침한 뒤 다시 여세요.",
  STALE_DOCUMENT: "문서가 변경되었습니다. 최신 문서에서 다시 선택하세요.",
  SOURCE_MISMATCH: "선택한 원문이 달라졌습니다. 수정할 부분을 다시 선택하세요.",
  UNSAVED_CHANGES: "먼저 작업 중인 문서를 저장하세요. 저장하지 않은 내용은 덮어쓰지 않습니다.",
  PREVIEW_EXPIRED: "미리보기 기한이 지났습니다. 최신 원문으로 다시 검토하세요.",
  NO_SELECTION: "글자를 선택하세요. 빈 셀은 편집기에서 직접 입력하세요.",
  UNSUPPORTED_SELECTION:
    "본문 한 영역 또는 최상위 표 한 셀에서 문단별로 글자 서식이 같은 부분을 선택하세요. 빈 셀은 편집기에서 직접 입력하세요. 중첩 표나 여러 셀은 함께 수정할 수 없습니다.",
  MIXED_FORMAT_UNSUPPORTED: "한 문단에 글자 서식이 섞여 있습니다. 같은 서식끼리 나누어 선택하세요.",
  COMPOSITION_IN_PROGRESS: "한글 입력을 마친 뒤 다시 선택하세요.",
  INVALID_APPROVAL: "검토한 판본과 일치하지 않습니다. 새 미리보기로 확인하세요.",
  FORMAT_MISMATCH: "파일 내용과 확장자가 다릅니다. 원본 HWP 또는 HWPX 파일을 확인하세요.",
  UNSUPPORTED_CAPABILITY: "현재 편집기에서 지원하지 않는 기능입니다.",
  TIMEOUT: "편집기 응답이 지연되고 있습니다. 문서 상태를 확인하세요.",
  OPERATION_NOT_FOUND: "적용 기록을 찾지 못했습니다. 문서 상태와 저장본을 확인하세요.",
  editor_quote_structure: "인용문을 일반 문단으로 옮길 수 없습니다. 원문의 인용 표시(>)를 풀고 표·목록·코드와 구분해 주세요.",
  editor_preview_changed: "기본 서식 미리보기에서 원문과 다른 내용이 발견되어 적용을 중단했습니다.",
  INVALID_SPEC:
    "지원하는 문서 형식을 확인하세요. 제목·문단·목록·일반 표를 사용할 수 있습니다. HTML과 코드 블록은 지원하지 않습니다.",
  editor_reference_changed: "이 문서가 참조한 자료의 권한이 바뀌었습니다. 업무공간에서 사용을 허용한 뒤 다시 확인하세요.",
  editor_access_changed: "접근 권한이 바뀌었습니다. 자료 권한을 확인하고 문서를 다시 여세요.",
  editor_changed: "문서가 바뀌었습니다. 최신 위치를 다시 선택하세요.",
  editor_selection: "선택 원문이나 문단 경계가 맞지 않습니다. 범위와 줄 수를 확인하세요.",
  editor_preview_expired: "검토 시간이 지났습니다. 문서를 다시 확인하세요.",
  editor_file_permission: "이 자료의 모델 전송이 허용되지 않았습니다. 내 대화 메뉴의 업무공간에서 확인하세요.",
  editor_filename: "파일명을 입력해 주세요. 특수문자나 경로 구분자는 사용할 수 없습니다.",
  editor_name_exists: "같은 이름의 파일이 있습니다. 다른 이름을 입력해 주세요.",
  editor_save_conflict: "다른 곳에서 먼저 저장했습니다. 새 파일명으로 저장하거나 다운로드한 뒤 최신 판본을 여세요.",
  editor_save_pending: "이전 저장 결과를 확인해야 합니다. 자료에서 저장본을 확인하세요.",
  editor_size: "온편집에서 한 번에 주고받을 수 있는 문서 크기는 30MiB입니다.",
  editor_too_long: "온편집 문서 생성 한도인 512KiB를 넘습니다. 내용을 나누어 주세요.",
  editor_session: "편집 연결이 종료됐습니다. 대화로 돌아가 ‘임시본 이어서 편집’에서 마지막 자동 저장본을 복구하세요.",
  login_required: "로그인이 만료됐습니다. 다시 로그인한 뒤 마지막 저장본이나 임시본을 복구하세요.",
  editor_export: "저장 파일의 길이, 해시 또는 HWPX 내용을 확인하지 못했습니다.",
  editor_index_failed: "자료 색인을 완료하지 못했습니다. 편집 내용을 보존한 채로 다시 시도하세요.",
  UNSUPPORTED_UNSAFE_FILE:
    "온편집이 이 파일을 안전하게 열 수 없습니다. 지원 형식, 암호 및 문서 손상을 확인하세요.",
  CONTENT_LIMIT_EXCEEDED:
    "문서 또는 선택 범위가 지원 한도를 초과했습니다. 선택은 4,000자·64문단까지 가능합니다.",
  PERMISSION_DENIED: "온편집 연결 권한을 확인할 수 없습니다. 로그인과 문서 권한을 확인하세요.",
};
// checked-open-v1 sends a safe explanation for each native refusal.
export function explain(e: unknown) {
  const x = e as { code?: string; message?: string } | null;
  const key = x?.code || x?.message || "";
  if (key === "UNSUPPORTED_UNSAFE_FILE" && x?.message==="파일에 아직 열기를 지원하지 않는 내용이 있습니다.")
    return "온편집이 지원하지 않는 요소가 있어 문서를 열지 못했습니다. 원본 파일은 그대로입니다.";
  if (key === "UNSUPPORTED_UNSAFE_FILE" && x?.code && typeof x.message === "string" &&
      /^(그림 한 장이 |그림 한 장의 화소 한도를 |미리보기를 포함한 그림의 합계가 |파일이 안전하게 |파일 내용과 |파일에 아직 |파일의 이미지 |파일의 문서 |파일의 내부 )/.test(x.message))
    return x.message;
  if (Object.hasOwn(friendly, key)) return friendly[key];
  return x?.message && typeof key === "string" && !key.startsWith("editor_")
    ? x.message : "온편집 요청을 확인하지 못했습니다. 문서 상태를 확인하세요.";
}
