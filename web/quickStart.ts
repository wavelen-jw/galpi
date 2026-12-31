// Actions available in the signed-in chat. The public landing has its own examples.
export const quickStarts = [
  {id:"report", icon:"pen", label:"회의록으로 보고서 초안", description:"예시 요청을 채웁니다. 회의록을 첨부하고 Enter로 시작하세요."},
  {id:"editor", icon:"editor", label:"한글 문서 열어 수정", description:"기기나 문서함의 한글 파일을 열어 편집합니다."},
  {id:"coauthor", icon:"people", label:"동료와 공동편집 시작", description:"새 문서의 제목과 초대 링크를 설정합니다."},
] as const;

export type QuickStartId = typeof quickStarts[number]["id"];
export const reportExample = "첨부한 회의록을 바탕으로 회의 개요, 주요 논의 사항, 결정 사항, 후속 조치 순으로 한 쪽 보고서 초안을 작성해 줘. 담당자와 기한은 회의록에 명시된 경우에만 적어 줘.";
