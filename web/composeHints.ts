// Only intercept short, explicit UI requests. Pasted material and ordinary
// instructions stay on the regular chat path.
export function composeHint(input:string, hasSource:boolean) {
  const q=input.trim();
  if (q.length>300 || /\n|[:：]\s*\S/.test(q)) return;
  if (/어디|어떻게|못\s*찾|방법|어느\s*(메뉴|버튼)/.test(q) &&
      !/기안|작성해|정리해|알려진|방법을\s*(?:제안|비교)|다른\s*서비스/.test(q)) {
    if (/(?:파일|자료)\s*(?:을|를)?\s*(?:첨부|올리|업로드)|첨부\s*(?:버튼|메뉴|방법)/.test(q) &&
        !/첨부한|첨부된|첨부해서|첨부해\s*둔/.test(q)) return "attach";
    if (/다운로드|내려받|파일로\s*받|저장하/.test(q)) {
      if (/원본/.test(q)) return "original";
      if (/편집기|온편집|작업본|오른쪽|열린\s*문서|열어\s*둔/.test(q)) return "download";
    }
  }
  if (!hasSource && !/이전|예전|지난|저장한|앞서|다른\s*대화|업무공간|첨부\s*없이|첨부할/.test(q)
    && /첨부(?:한|된|해\s*둔|해\s*놓은|드린|하신|해\s*준|\s*(?:파일|문서|자료))|(?:방금|지금)\s*올린/.test(q)
    && /요약|정리|분석|비교|검토|보고|알려|찾아|계산|작성|수정|확인|고쳐|바꿔|추출|번역|합계|읽어|뽑아/.test(q))
    return "missing";
}

export function editingOriginal(q:string) {
  return /바[꾸꿔]|고[쳐치]|교체|수정|정정|변경|치환|삭제/.test(q) &&
    /원본|그대로|파일에서|문서에서|만\s*(?:수정|고|변경|바|교체|삭제)|수정본|한글\s*파일|hwpx/i.test(q);
}

// An optional shortcut for one explicit literal substitution. Neither the
// assistant's answer nor another document supplies the two values.
export function literalChange(question:string) {
  const pairs=[...question.matchAll(/(?:^|\s)([0-9][\d,.]*(?:[가-힣]{1,4}?|%)?)(?:만|을|를|에서)\s+([0-9][\d,.]*(?:[가-힣]{1,4}?|%)?)(?:으로|로)\s*(?:바꿔|바꾸|변경|고쳐|수정|교체|정정)/gu)];
  if (pairs.length!==1) return;
  const [,before,after]=pairs[0];
  if (before===after || before.replace(/^[\d,.]+/,"")!==after.replace(/^[\d,.]+/,"")) return;
  return {before,after};
}
