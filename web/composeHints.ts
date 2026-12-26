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

// Only one explicitly quoted edit in the linked document. Never trim or
// normalize the two strings, or take a target from a previous assistant turn.
export function quotedChange(question:string) {
  const quotes = [...question.matchAll(/“([^“”\r\n]+)”|‘([^‘’\r\n]+)’|"([^"\r\n]+)"|'([^'\r\n]+)'/gu)];
  if (quotes.length !== 2) return;
  const [a,b] = quotes;
  const prefix = question.slice(0,a.index).trim();
  const middle = question.slice(a.index!+a[0].length,b.index).trim();
  const suffix = question.slice(b.index!+b[0].length).trim();
  if (prefix && !/^(?:(?:지금|현재|이|열린|편집 중인)\s*)?(?:문서|작업본|파일|본문|표|온편집)(?:에서|의)?$/u.test(prefix)) return;
  if (!/^(?:을|를|만|에서|→|->)$/u.test(middle)) return;
  const [instruction, qualifier, ...rest] = suffix.split(/[.!]\s+/u);
  if (rest.length || !/^(?:으로|로)?\s*(?:바꿔|고쳐|(?:변경|수정|교체|정정|치환)(?:해)?)(?:\s*(?:줘|주세요|주십시오))?[.!]?$/u.test(instruction)) return;
  if (qualifier && !/^(?:(?:다른|나머지|기존)\s*)?(?:내용|문구|서식|형식)(?:과\s*서식)?(?:은|을)?\s*(?:유지|보존)(?:해)?(?:\s*(?:줘|주세요))?[.!]?$/u.test(qualifier)) return;
  const [before,after] = [a,b].map(m=>m[1]??m[2]??m[3]??m[4]);
  if (before===after || [before,after].some(v=>!v.trim()||[...v].length>4000||/[\p{Cc}\p{Cs}\p{Zl}\p{Zp}]/u.test(v))) return;
  if (prefix.includes("표")) return {before,after,kind:"cell" as const};
  if (prefix.includes("본문")) return {before,after,kind:"body" as const};
  return {before,after};
}
