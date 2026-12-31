// Filename suggestions only. A document's actual text and its signed preview are independent.
const sensitive=/@|(?:\d[().\s-]*){9}|https?:\/\/|주민등록번호|계좌번호|비밀번호|(?:성명|연락처|전화번호|주소|사번)\s*[:：]/iu;
const structure=/[|｜]|^(?:[-*+]\s|[□■○●•※>\x60]|(?:\d+[.)]|\(\d+\))\s)/u;
const reserved=/^(?:con|prn|aux|nul|com\d|lpt\d)(?:\.|$)/i;

function safe(text:string) {
  const value=text.normalize("NFC").trim().replace(/\.hwpx?$/i,"");
  if(sensitive.test(value) || structure.test(value))return "";
  const clean=value.replace(/\[S\d+(?:[ ,]+S\d+)*\]/gi,"")
    .replace(/[^\p{L}\p{N} .()_-]+/gu," ").replace(/\s+/g," ").replace(/^[ ._-]+/,"");
  const title=Array.from(clean).slice(0,55).join("").replace(/[ ._-]+$/,"");
  return /[\p{L}\p{N}]/u.test(title) && !reserved.test(title) ? title : "";
}

// Preserve punctuation in document fields. Filename sanitization comes later.
export function openingTitle(line:string,following:boolean) {
  const header=line.trim();
  if(!header || structure.test(header) || /^[-=_]{3,}$/.test(header))return "";
  const marked=/^#{1,6}\s+|^\*\*.+\*\*$/.test(header);
  if(!marked && (!following || header.length>100 || /[.!?。:：]$/.test(header)))return "";
  return header.replace(/^#{1,6}\s+/,"").replace(/\*\*([^*\n]+)\*\*/g,"$1").trim();
}

export function documentTitle(body:string,topic="",question="",genre="") {
  const request=question.slice(0,1024);
  const named=request.match(/(?:파일\s*(?:이름|명)|문서명)\s*(?:은|는|을|를|[:：])?\s*(?:["'“‘「]([^"'”’」\r\n]{1,160})["'”’」]|([^\r\n]{1,160}?\.hwpx?))/i)
    ?? request.match(/(?:^|\n)\s*(?:파일\s*(?:이름|명)|문서명)\s*[:：]\s*([^\n\r]{1,160})(?:$|\n)/);
  const explicit=named && safe(named[1]||named[2]);
  if(explicit)return explicit;

  const subjectLine=body.slice(0,2048).replace(/\*\*/g,"").match(/^(?:#{1,3} )?제\s*목(?:[ \t]*[:：][ \t]*|[ \t]+)([^\r\n]{1,180})$/m);
  if(subjectLine && safe(subjectLine[1]))return safe(subjectLine[1]);

  // A short introduction or a divider can precede the actual manuscript.
  const heading=body.slice(0,4096).match(/^#{1,2}[^\S\r\n]+([^\r\n]{1,180})$/m);
  if(heading){
    const title=safe(heading[1].replace(/\*\*/g,""));
    if(title)return title;
  }
  const [line="",next]=body.trim().split(/\r?\n/,2);
  const title=safe(openingTitle(line,next!==undefined));
  if(title)return title;
  const fallback=safe(genre)||"새 문서";
  // A follow-up can concern a different document from the first turn.
  if(request.trim()){
    const subject=request.trim().split(/[\r\n]/,1)[0]
      .replace(/^(?:첨부(?:한|된)?\s*(?:파일|자료|문서)(?:만|을|를)?\s*(?:보고|참고해|바탕으로)\s*)/u,"")
      .replace(/(?:을|를)?\s*(?:(?:표|목록|한글 문서)(?:로|으로)\s*)?(구분|비교|분석|검토|요약|정리|작성|생성|만들어|보여)(?:해)?\s*(?:줘|주세요|주십시오)[.!?。]*$/u,
        (_,verb:string)=>["구분","비교","분석","검토","요약"].includes(verb)?" "+verb:"")
      .trim();
    if(subject && subject.length<=40 && !/(?:해줘|해주세요|작성해|알려줘|다음과 같이|^(?:위 내용|이것|다시|한글 문서|아래|다음)$)/.test(subject))
      return safe(subject)||fallback;
    return fallback;
  }
  // A conversation title can be an automatically truncated request. Keep just the topic.
  const original=topic.slice(0,256).split(/[\n\r]/,1)[0].trim();
  const shorter=original
    .replace(/(?:로|으로)?\s*(?:한글\s*)?(?:문서|표|목록|표와 목록)(?:로|으로|만)?\s*(?:작성|정리|요약|생성|만들어|보여|출력).*$/u,"")
    .replace(/\s*(?:작성|정리|요약|생성|만들어|보여)(?:해)?\s*(?:줘|주세요|주십시오)[.!]?$/u,"");
  const subject=shorter===original ? original : shorter.trim().replace(/[을를]$/,"");
  if(/^(?:새 대화|새 채팅|대화|한글 문서|질문|아래|다음|위 내용)$/.test(subject))return "새 문서";
  if(subject.length>40 || /(?:해줘|해주세요|작성해|알려줘|다음과 같이)/.test(subject))return "새 문서";
  return safe(subject) || "새 문서";
}
