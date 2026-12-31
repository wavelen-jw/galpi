// Actions available in the signed-in chat. The public landing has its own examples.
export const quickStarts = [
  {id:"editor", icon:"editor", label:"한글 문서 편집", description:"기기나 문서함의 한글 파일을 열어 편집합니다."},
  {id:"report", icon:"pen", label:"보고서 작성", description:"예시 요청을 입력합니다. 수정한 뒤 Enter로 시작하세요."},
  {id:"coauthor", icon:"people", label:"공동편집", description:"동료를 초대해 한 문서를 함께 편집합니다."},
  {id:"collection", icon:"report", label:"문서 취합", description:"기관별 자료를 받아 한 번에 정리합니다."},
] as const;

export type QuickStartId = typeof quickStarts[number]["id"];
export const reportExample = "공공기관의 민원 처리 시간을 단축하기 위한 개선 방안을 추진 배경, 현황과 문제점, 개선 방안, 향후 계획 순으로 한 쪽 보고서로 작성해 줘.";
