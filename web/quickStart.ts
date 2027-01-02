export const reportExample = "첨부한 회의록을 바탕으로 회의 개요, 주요 논의 사항, 결정 사항, 후속 조치 순으로 한 쪽 보고서 초안을 작성해 줘. 담당자와 기한은 회의록에 명시된 경우에만 적어 줘.";

export const quickStarts = [
  {id:"report", icon:"pen", label:"회의록으로 보고서 초안", prompt:reportExample},
  {id:"summary", icon:"file", label:"자료 핵심 요약", prompt:"첨부한 자료의 핵심 내용과 주요 수치를 세 가지로 요약하고, 각각의 근거를 표시해 줘."},
  {id:"review", icon:"check", label:"문안 검토", prompt:"아래 문안에서 모호한 표현이나 앞뒤가 맞지 않는 내용을 찾아 수정 전후를 비교해 줘.\n\n"},
] as const;
export type QuickStartId = typeof quickStarts[number]["id"];
