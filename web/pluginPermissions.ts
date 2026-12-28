export const pluginPermissions:Record<string,string> = {
  "sheet.read":"표 파일 읽기", "sheet.write":"표 파일 내보내기",
  "ai":"AI 호출",
  "chat.read":"대화 읽기",
  "files.read":"첨부 읽기",
  "chat.write":"대화에 전달",
  "sources.read":"자료원 조회",
  "document.propose":"온편집 제안",
  "storage":"개인 저장소",
};

export const permissionHelp:Record<string,string> = {
  "sheet.read":"선택한 XLSX·CSV의 지정한 행과 열만 읽습니다.", "sheet.write":"검토한 표를 XLSX·CSV로 내려받습니다.",
  "ai":"앱이 제시한 요청을 AI에 보내고 답변을 받습니다.",
  "chat.read":"사용자가 선택한 대화 내용을 읽습니다.",
  "files.read":"사용자가 선택한 첨부파일의 내용을 읽습니다.",
  "chat.write":"앱의 실행 결과를 대화에 전달합니다.",
  "sources.read":"사용자가 이용할 수 있는 API·MCP 자료원을 조회합니다.",
  "document.propose":"온편집에 새 문서나 문서 수정을 제안합니다.",
  "storage":"내 계정에서 이 앱이 저장한 데이터를 읽고 변경합니다.",
};
