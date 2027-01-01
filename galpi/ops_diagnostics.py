"""Request-scoped, content-free attributes for the Galpi host."""
import re

STAGES = {
    "origin":"호출 출처 검사", "identity":"로그인·업무공간 확인", "dispatch":"요청 처리",
    "editor":"편집 요청 처리", "editor_session":"편집 세션 확인", "editor_access":"편집 권한 확인",
    "editor_input":"편집 입력 검사", "storage":"저장소 접근", "delivery":"응답 전송",
}
SEND_DENIALS = {
    "external_transfer_not_approved":"대화 전송 승인 없음", "file_transfer_not_approved":"파일 전송 승인 없음",
    "plugin_unavailable":"플러그인 이용 불가", "editor_unavailable":"문서 연결 이용 불가",
    "previous_private":"비공개 이전 대화", "connected_source_unavailable":"연결 자료 사용 불가",
    "model_unavailable":"선택 모델 이용 불가", "ai_unavailable":"AI 요청 중지",
    "send_denied":"대화 전송 권한 검사 거절",
}
CAUSES = {
    **SEND_DENIALS,
    "cross_site":"허용되지 않은 사이트 호출", "origin_mismatch":"호출 출처 불일치",
    "no_login":"로그인 정보 없음", "no_workspace":"업무공간 정보 없음",
    "unverified":"로그인 또는 업무공간 확인 실패", "storage_unavailable":"저장소 이용 불가",
    "session_missing":"편집 세션 기록 없음", "session_expired":"편집 세션 유효시간 경과",
    "connect_timeout":"최초 연결 제한시간 60초 경과", "owner_mismatch":"편집 세션 소유자 불일치",
    "not_connected":"최초 연결 전 갱신 요청", "web_login_changed":"로그인 권한 변경",
    "chat_missing":"연결된 대화 접근 불가", "epoch_changed":"접근 권한 판본 변경",
    "user_missing":"사용자 확인 불가", "editor_release_changed":"편집기 버전 또는 연결 환경 변경",
    "editor_access_changed":"편집 권한 변경", "editor_changed":"편집 대상 변경",
    "editor_reference_changed":"참조 권한 변경", "editor_original_gone":"원본 확인 불가",
    "editor_save_verify":"저장본 확인 실패", "editor_input":"요청 형식 오류",
    "editor_denied":"편집 요청 거절", "editor_id":"식별자 형식 오류", "editor_shape":"항목 구성 오류",
    "editor_save_conflict":"저장 충돌", "editor_draft_conflict":"임시본 충돌",
    "editor_live_conflict":"공동편집 충돌", "editor_private_recovery":"개인 복구본 생성",
    "timeout":"처리 시간 초과", "cancelled":"처리 취소", "connection_error":"연결 오류",
    "unhandled":"처리 중 예외", "send_failed":"응답 전송 실패",
}
ATTRIBUTES = {"stage": STAGES, "cause": CAUSES,
              "sessionStore":{"database":"공유 DB","local":"서버 메모리"},
              "responsePhase":{"before_headers":"응답 시작 전","stream":"응답 전송 중","complete":"응답 전송 후"}}
LABELS = {"stage":"단계", "cause":"사유", "sessionStore":"세션 저장 위치", "requestRef":"요청 구분",
          "sessionAgeMs":"세션 경과(ms)", "overdueMs":"제한 초과(ms)", "headersMs":"응답 시작(ms)",
          "responsePhase":"예외 시점", "connected":"편집기 연결"}


def note(scope, **values):
    # Shared only by the outer request and its shallow ASGI scope copies.
    if "galpi.ops" in scope:
        scope["galpi.ops"].update(values)


def clean(data):
    result = {}
    for key, allowed in ATTRIBUTES.items():
        value = data.get(key)
        if isinstance(value,str) and value in allowed:
            result[key] = value
    for key in ("headersMs","sessionAgeMs","overdueMs"):
        value = data.get(key)
        if type(value) in (int,float) and 0 <= value <= 10**12:
            result[key] = value
    if type(data.get("connected")) is bool:
        result["connected"] = data["connected"]
    ref = data.get("requestRef")
    if isinstance(ref,str) and re.fullmatch("[a-f0-9]{12}",ref):
        result["requestRef"] = ref
    return result


def display(key, value):
    if key=="connected":
        return "연결됨" if value else "미연결"
    if key in ATTRIBUTES and isinstance(value,str):
        return ATTRIBUTES[key].get(value,value)
    return value
