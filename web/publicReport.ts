import { alignTableRules, editorCellBreaks, foldCellBreaks } from "./tableMarkdown";
import { strongBoundaries } from "./literalMarkdown";
import type { Turn } from "./chatTypes";
import type { Prepared } from "onedit-ai-host-sdk";
import { answerView, documentBody, citedNumbers, citationSpans, linkDefinitions, type CitationScope } from "./citations";
import { fencedMarkdown } from "./referenceMarkdown";

// Only the user's document copy is projected. The turn, sources and follow-up
// model context always use the original answer, including its citations.
export const REPORT_STYLE = "public-report-v1";
export type Report = {
  id: string;
  answer: string;
  markdown: string;
  planning?: boolean;
  detached: string[];
  uncertain: string[];
  // Manual preview, compilation requirement or a verified user instruction.
  // Never infer a page target from text in a generated answer or attachment.
  onePage?: "requested" | "summary" | "target";
};
type PageFit = {
  status:string; reason:string|null; adjusted:boolean; minPercent:number;
  originalPages:number; resultPages:number; originalPercent:number|null; resultPercent:number|null;
};
const fitReasons:Record<string,string> = {
  MIXED_SPACING:"문단마다 줄 간격이 다릅니다.",
  NON_PERCENT:"고정 간격 등 비율로 바꿀 수 없는 문단이 있습니다.",
  COMPLEX_STRUCTURE:"다단이나 배치가 복잡한 표·개체 등 자동 맞춤이 어려운 복합 구조가 있습니다.",
  EXPLICIT_BREAK:"기존 쪽 나눔이나 단 나눔이 있습니다.",
  LAYOUT_UNSAFE:"내용이 조판 영역을 벗어납니다.",
  REOPEN_MISMATCH:"저장 후 다시 열었을 때 배치가 달라집니다.",
  PRESERVATION_FAILED:"본문이나 다른 서식의 보존을 확인하지 못했습니다.",
};
// The editor does all layout work. Never infer a successful fit from the
// number of pages alone, including when the editor returns its original draft.
type PageReview={ok:boolean;title:string;note:string;allowOriginal?:boolean;adjusted?:boolean};
export function onePageReview(report:Report, layout:Prepared["layout"], supported:boolean):PageReview|null {
  if (!report.onePage) return null;
  const info=(layout as {pageFit?:PageFit}).pageFit;
  const fallback=report.onePage==="summary" && !supported && !info;
  const single=layout.pageCount===1 && layout.overflow===false;
  const target=report.onePage==="target";
  if (target && !supported && !info)
    return single ? {ok:true,title:"이미 한 쪽입니다",note:"원래 줄 간격을 유지합니다."} :
      {ok:false,title:"한 쪽 요청 · 실제 "+layout.pageCount+"쪽",note:"자동 맞춤을 사용할 수 없습니다.",
        allowOriginal:layout.pageCount>1 && layout.overflow===false};
  if (fallback) return single ? null : {ok:false,title:"요약 "+layout.pageCount+"쪽",note:"이 온편집 버전에서는 줄 간격을 자동으로 맞출 수 없습니다."};
  if (!info || !supported || info.resultPages!==layout.pageCount)
    return {ok:false,title:"한 쪽 맞춤 확인 불가",note:"온편집에서 미리보기를 다시 준비해 주세요."};
  const {originalPages:a,resultPages:b,originalPercent:x,resultPercent:y,minPercent,reason}=info;
  const fitted=info.status==="fitted" && info.adjusted===true && Number.isSafeInteger(a) && a>1 &&
    x!==null && y!==null && Number.isFinite(x) && Number.isSafeInteger(y) &&
    Number.isSafeInteger(minPercent) && minPercent>0 && y>=minPercent && y<x;
  const same=info.status==="unchanged" && info.adjusted===false && a===b && x===y;
  const ok=single && reason===null && (same || fitted);
  const title=ok && fitted ? `${a}쪽 → ${b}쪽 · 줄 간격 ${x}% → ${y}%` :
    ok ? "이미 한 쪽입니다" : `한 쪽 맞춤 불가 · 원본 ${a}쪽`;
  const note=ok ? (fitted ? "일반 문단의 줄 간격만 바꿉니다. 표와 문단 위아래 간격은 유지합니다." :
    "원래 줄 간격과 서식을 유지합니다.") :
    reason==="MINIMUM_REACHED" ? `줄 간격 하한 ${minPercent}%로도 한 쪽에 들어가지 않습니다.` :
    fitReasons[reason||""] || "한 쪽에 안전하게 들어가는지 확인하지 못했습니다.";
  // A requested length is a review target. Only a verified, unmodified
  // original may open after explicit approval if the layout cannot fit.
  const allowOriginal=target && a===b && b>1 && layout.overflow===false && info.adjusted===false &&
    x===y && ((info.status==="unfit" && reason==="MINIMUM_REACHED") ||
      (info.status==="unsupported" && ["COMPLEX_STRUCTURE","NON_PERCENT","MIXED_SPACING","EXPLICIT_BREAK"].includes(reason??"")));
  return {ok,title,note,allowOriginal,adjusted:ok && fitted};
}

export function onePageRequested(receipts:Turn["receipts"]) {
  return !!receipts?.some(r=>r.operation==="policy_format" && r.result==="completed" && r.onePage===true);
}
type Metric = { index: number; lineCount: number | null; firstPage: number | null };
const mark = /(?:\[(?:[^[\]\n,，]{1,240}[,，])?\s*S\d+(?:[ ,，–—~-]+S?\d+)*\s*\]|\(\s*S\d+(?:[ ,，–—-]+S\d+)*\s*\))/g;
const adminTitle = /^(?:#{1,6}\s+)?(?:\*\*)?(?:AI 작성 안내|작성자 메모|작성 한계|작성상 한계|변환 안내|검토자 메모|응답 안내)(?:\*\*)?\s*[:：]?$/;
const checkTitle = /^(?:#{1,6}\s+|[□○※-]\s*)?(?:\*\*)?(?:한계|안내|참고자료|참고문헌|출처|자료 출처|자료 기준|작성 안내|근거|근거 자료|작성자 메모|검토자 메모|AI 작성 안내|변환 안내|작성 한계|응답 안내)(?:\*\*)?(?:$|\s*[:：])/;
const pipeRow = (line:string) => /^\s*\|.*\|\s*$/.test(line);
const bold = (s:string) => /\*\*/.test(s) ? s : "**" + s + "**";

// A GFM table may omit its outside pipes. Do not double-space the rows
// or mistake the delimiter for a list item in that case.
function closeTableRows(lines:string[]) {
  const row = (s:string) => /(?<!\\)\|/.test(s);
  for (let i=1; i<lines.length; i++) {
    const divider=lines[i].trim();
    if (!row(divider) || !row(lines[i-1]) ||
        !divider.replace(/^\||\|$/g,"").split("|").every(c=>/^:?-+:?$/.test(c.trim()))) continue;
    let j=i-1;
    while (j<lines.length && row(lines[j])) {
      let s=lines[j].trim();
      if (!s.startsWith("|")) s="| "+s;
      if (!/(?<!\\)\|$/.test(s)) s+=" |";
      lines[j++]=s;
    }
    i=j-1;
  }
}

// Chat and raw downloads keep their source text. Only editor copies use these
// substitutions. Complex equations, URLs, escapes and inline code stay literal.
const symbols:Record<string,string> = {
  rightarrow:"→", Rightarrow:"⇒", leftarrow:"←", leftrightarrow:"↔",
  times:"×", div:"÷", uparrow:"↑", downarrow:"↓", leq:"≤", geq:"≥",
};
function plainSymbols(line:string) {
  return line.replace(/(`+).*?\1|https?:\/\/\S+|\\.|\$\$[^$]*\$\$|\$\s*\\([a-zA-Z]+)\s*\$|\\\(\s*\\([a-zA-Z]+)\s*\\\)/g,
    (token,_code,inline,paren)=>Object.hasOwn(symbols,inline??paren) ? symbols[inline??paren] : token);
}

// A generated report can be reopened without its source list. Do not mint
// references or change the turn. Only recognise bracketed numeric handles.
function editorScope(refs:CitationScope, planning:boolean) {
  return planning && typeof refs!=="number" && !refs.length ? Number.MAX_SAFE_INTEGER : refs;
}

export function editorMarkdown(text:string, refs:CitationScope, planning=false) {
  const scope=editorScope(refs,planning);
  const definitions=linkDefinitions(text);
  let fence="";
  return text.split("\n").map(line=>{
    const marker=line.trimStart().match(/^(`{3,}|~{3,})/)?.[0];
    if (marker || fence) {
      if (!fence) fence=marker!;
      else if (marker?.startsWith(fence) && line.trim()===marker) fence="";
      return line;
    }
    const converted=plainSymbols(line);
    const tags:string[]=[];
    const clean=withoutCitations(converted,scope,tags,[],definitions);
    return tags.length && clean ? (line.match(/^[ \t]*/)?.[0]??"")+clean : tags.length ? "" : converted;
  }).join("\n");
}

// Remove only whitespace belonging to a detached citation, not other
// punctuation or deliberate spacing in the source.
export function withoutCitations(original:string, refs:CitationScope, detached:string[], uncertain:string[], definitions?:Set<string>) {
  let line = "", start = 0;
  // A complete cell value can be an identifier. Do not empty a cell solely
  // because its value also happens to match one of the answer's citations.
  const cells = pipeRow(original) ? new Set(original.split("|").map(s => s.trim())) : null;
  const spans = new Map(citationSpans(original,refs,definitions).map(c=>[c.start,c]));
  for (const match of original.matchAll(mark)) {
    const tag = match[0], pos = match.index!;
    const span = spans.get(pos);
    const bound = tag[0]==="(" ? citedNumbers("["+tag.slice(1,-1)+"]",refs).size>0 : !!span;
    const left = original[pos-1] || "", right = original[pos+tag.length] || "";
    if (!bound || cells?.has(tag) || (tag[0]==="(" && (original.includes("`") || refs===Number.MAX_SAFE_INTEGER)) || /[\\!]/.test(left) || right==="("
      || (right==="[" && !/^\[S\d/.test(original.slice(pos+tag.length)))
      || (tag[0]==="(" && (!/^(?:[\s.,;。!?)])?$/.test(left) ||
        !/^(?:\s*$|\s*[.,;:。!?|]|\s*[([]S\d)/.test(original.slice(pos+tag.length))))
      || (right && !/[\s|.,;:。!?)[(]/.test(right))) {
      uncertain.push(tag);
      continue;
    }
    line += original.slice(start,pos)+(span?.label??"");
    if (/[\s.,，。;!?]/.test(right)) line = line.trimEnd();
    start = pos + tag.length;
    detached.push(tag);
  }
  return (line + original.slice(start)).trim();
}

// The report importer treats an initial digit as an existing list number.
// Group only a leading calendar label in the review copy. This keeps the
// authored bullet, emphasis and date together without changing the chat.
const month = String.raw`(?:\d{4}\.[ \t]*)?(?:0?[1-9]|1[0-2])\.[ \t]*`;
const day = String.raw`(?:0?[1-9]|[12]\d|3[01])\.(?:\([월화수목금토일]\))?`;
const calendarLabel = new RegExp(String.raw`^(\*\*)?(${month}${day}(?:[ \t]*[~–][ \t]*(?:${month})?${day})?)(?=$|\*\*|[ \t:：,])`);

// Onedit also interprets a leading digit inside a bold Korean calendar
// heading as a list number. Protect only the label on the preview copy.
// Plain dates in sentences, numeric facts, and existing labels stay intact.
const krMonth = /(?:0?[1-9]|1[0-2])월/.source;
const krDay = /(?:0?[1-9]|[12]\d|3[01])/.source;
const krRange = krDay + "(?:일?[ \\t]*[~–][ \\t]*(?:" + krMonth + "[ \\t]*)?" + krDay + ")?일";
const krDateLabel = "((?:\\d{4}년[ \\t]*)?" + krMonth + "(?:[ \\t]*" + krRange + "(?:\\([월화수목금토일]\\))?)?)";
const koreanDateHeading = new RegExp(
  "^\\*\\*" + krDateLabel +
  "(?=\\*\\*|[ \\t]+[^\\s*\\d][^*\\n]*\\*\\*)"
);
// The same importer drops ○ or ㅇ before a bare month or date. Protect the
// calendar label only on the Onedit copy, also when the draft is re-previewed.
const plainCalendarBullet = new RegExp(
  "^([○ㅇ][ \\t]+)" + krDateLabel + "(?=$|[ \\t]+[^\\s\\d])", "gm"
);

export function singleDocument(method:{delivery?:string}) {
  return method.delivery!=="revision" && method.delivery!=="multiple";
}

// Only the delivered method (or a verified continuation) carries the planning
// rules. Shared presentation, an attempted lookup or a partial edit do not.
export function planningReport(receipts:Turn["receipts"]) {
  return !!receipts?.some(r=>!!r.reportMethodSha256 ||
    (r.operation==="policy_format" && r.result==="completed" && (!r.method || r.method==="policy-report")) ||
    (!r.writingUnavailable && !r.writingSkills?.length && r.writingSkill?.kind==="builtin" &&
     r.writingSkill.key==="policy-report" && singleDocument(r.writingSkill)));
}

// A standalone label immediately above a top-level heading belongs with
// that heading. Do not consume the title and demote it to a chapter. Accept
// an unmarked standalone lead only when an outline follows, and do not
// guess a title from a bullet, a sentence, a cell or an introduction.
function titleLine(text:string) {
  const first=text.match(/^([^\n]+)\n(?:[ \t]*\n)*/);
  if (!first) return text;
  const lead=first[1].trim(), rest=text.slice(first[0].length);
  if (/^\*\*[^*]+\*\*$/.test(lead) && /^#[ \t]+\S/.test(rest))
    return rest.replace(/^#[ \t]+/,()=>"# "+lead+" ");
  if (first[0].endsWith("\n\n") && /^[\p{L}\d]/u.test(lead) && !/[|\x60*<>]|[.!?。:：]$/.test(lead) &&
      !/^(?:ㅇ\s|\d+[.)]\s)/.test(lead) && !/^#{1,2}\s/m.test(rest) &&
      /^(?:###|○|□|\d+[.)])[ \t]+\S/m.test(rest))
    return "## "+text;
  return text;
}

// Keep the projection strictly typographic. For example, a word like "한계"
// may describe a policy constraint; it is not grounds to drop the paragraph.
export function publicReport(turn:{id:string;answer:string;refs?:Turn["refs"];question?:string;receipts?:Turn["receipts"]}): Report {
  const {id, answer} = turn;
  // Retain a matching, literal marker in the user's format. Never manufacture
  // a different marker for a paragraph which did not already use it.
  const keepIeung=/(?:^|[^ㅇ])ㅇ(?!ㅇ)/u.test(turn.question ?? "");
  const body=documentBody(answerView(answer,turn.refs ?? []).body);
  const raw = (fencedMarkdown(body) || body).replace(/\r\n?/g, "\n").trim();
  const detached:string[] = [], uncertain:string[] = [], out:string[] = [];
  let previousRow = false;
  let titleDepth = 2, chapterDepth = 3;
  const planning=planningReport(turn.receipts);
  const scope=editorScope(turn.refs ?? [], planning);
  const definitions=linkDefinitions(raw);
  const lines = editorCellBreaks(alignTableRules(planning ? titleLine(raw) : raw)).split("\n");
  closeTableRows(lines);
  for (let i=0; i<lines.length; i++) {
    const original = lines[i].trim();
    if (!original) { previousRow = false; continue; }
    if (out.length && adminTitle.test(original)) {
      const note = [original];
      while (i+1<lines.length && !lines[i+1].trim()) i++;
      // Only the adjacent plain-text note. Retain further sections, lists,
      // business constraints and tables for the author's review.
      while (lines[i+1]?.trim() && !/^(?:#{1,6}\s|[-□○※|■]|[ㅇ*+]\s|\d+[.)]\s)/.test(lines[i+1].trim())) note.push(lines[++i]);
      detached.push(note.join("\n"));
      continue;
    }
    if (/^(?:-{3,}|\*{3,}|_{3,})$/.test(original) && !lines[i-1]?.trim() && !lines[i+1]?.trim()) {
      detached.push(original);
      continue;
    }
    if (checkTitle.test(original)) uncertain.push(original);
    // Inline code, links, embedded identifiers, unbound codes and ranges
    // outside the turn's evidence are not silently deleted from the document.
    let line = withoutCitations(plainSymbols(original), scope, detached, uncertain, definitions);
    if (!line) continue;
    const row = pipeRow(line);
    if (!row) {
      if (!out.length && /^\*\*[^*]+\*\*$/.test(line)) line="## "+line;
      if (/^[■ㅁ]\s+/.test(line)) line="□ "+line.slice(1).trim();
      const heading = /^(#{1,6})\s+(.+)$/.exec(line);
      if (heading) {
        const depth = heading[1].length;
        const body = heading[2].replace(/^\*\*([□○ㅇ※-])\s+([^*]+)\*\*$/, "$1 **$2**");
        if (!out.length) {
          titleDepth = depth;
          // A document may skip a level (# Title, then ### Chapters).
          // Use the nearest present level below the title, not a fixed depth.
          chapterDepth = 7;
          for (const candidate of lines.slice(i+1)) {
            const next = /^(#{1,6})\s+(?![□○※]|ㅇ\s)/.exec(candidate.trim())?.[1].length;
            if (next && next > titleDepth) chapterDepth = Math.min(chapterDepth, next);
          }
          line = "## " + body;
        } else if (/^[□○※]|^[ㅇ-]\s/.test(body)) {
          line = body;
        } else if (depth === chapterDepth || (depth === titleDepth && /^(?:\*\*)?(?:\d+|[IVXLCDM]+)[.)]\s/.test(body))) {
          // Keep the chapter above its square subheadings in the review copy.
          line = "### " + body;
        } else {
          // Preserve the existing flat convention for peer headings.
          line = "□ " + bold(body);
        }
      }
      if (!keepIeung && /^ㅇ\s+/.test(line)) line="○ "+line.slice(1).trim();
      const item = /^([□○※]|[-*+]\s)\s*(.+)$/.exec(line);
      if (item) {
        const symbol = /[-*+]/.test(item[1]) ? "-" : item[1];
        // Some authors use a bold field and a colon instead of a bracketed
        // subheading. Only unambiguous list labels on the review copy change.
        let body = symbol==="○" || symbol==="-"
          ? item[2].replace(/^\*\*([^\s*():：[\]\x60<>|][^*():：[\]\x60<>|]*?)\*\*[：:][ \t]+(?=\S)/,
              (full, key:string) => key.trim()===key ? "**("+key+")** " : full)
          : item[2];
        if (symbol==="○" || symbol==="-") body=body.replace(calendarLabel, "$1[$2]");
        if (symbol==="○") body=body.replace(koreanDateHeading, "**[$1]");
        const label = body.match(/^(\([^()\n]+\))(?=\s|$)/)?.[0];
        const value = symbol==="□" ? bold(body) :
          label ? bold(label) + body.slice(label.length) : body;
        line = (symbol==="-" || symbol==="※" ? "  " : "") + symbol + " " + value;
      }
    }
    if (out.length && !(row && previousRow)) out.push("");
    out.push(line);
    previousRow = row;
  }
  return {id, answer, markdown:out.join("\n"), planning,
    onePage:onePageRequested(turn.receipts) ? "target" : undefined,
    detached, uncertain:[...new Set(uncertain)]};
}

// Old automatic revisions can lack a presentation receipt. Only recognize
// complete report markup when opening a copy. Never infer a writing method.
export function archivedReport(turn:Turn) {
  const {receipts,answer}=turn;
  if (turn.status!=="completed" || !receipts?.some(r=>r.writingMode==="auto") ||
      receipts.some(r=>r.documentMode || r.presentation || r.writingMode==="off" ||
        r.requestedWriting || r.writingUnavailable || r.writingSkill || r.writingSkills?.length || r.operation==="policy_format")) return;
  if (!reportTitle(answer) || /\n#{1,2} /.test(answer) ||
      (answer.match(/^### \S/gm)?.length ?? 0)<2 ||
      (answer.match(/^○ \*\*\([^)\n]+\)/gm)?.length ?? 0)<2 || reportProblem(answer)) return;
  const report=publicReport(turn);
  if (!report.detached.length && !report.uncertain.length) return report;
}

export function reportTitle(markdown:string) {
  const title = markdown.trimStart().split("\n",1)[0].match(/^##[ \t]+(.+)$/)?.[1].replace(/\*\*/g,"").trim();
  return title && Array.from(title).slice(0,96).join("");
}

// Single tildes in date, word and open-ended ranges can form an unintended
// GFM strikethrough when they occur on one line. Keep deliberate double
// tildes, existing escapes, inline code and URLs intact.
export function reportSource(markdown:string) {
  // In public-report-v1 the initial H2 is an unnumbered title. Subsequent
  // H2s get automatic Roman numerals. Keep authored numbers on H3 headings
  // so the editor can lay them out as headings without renumbering them.
  const chapters = [...markdown.matchAll(/^###[ \t]+(.+)$/gm)];
  const numbered = chapters.length>0 && chapters.every(c=>/^(?:\*\*)?\d{1,3}[.)][ \t]+\S/.test(c[1]));
  const bare = chapters.length > 1 && chapters.every((c,i) => c[1].startsWith(String(i+1)+" "));
  // The importer removes ○/ㅇ in front of a digit, even inside bold runs.
  // Group the leading measure only on this preview copy. Keep already
  // bracketed labels, embedded numbers, link text, cells and the turn intact.
  const sections = markdown.replace(plainCalendarBullet, "$1[$2]")
    .replace(/^([○ㅇ][ \t]+(?:\*\*)?)(\d[\p{L}\d.,%‰~–—:/+-]*)(?=\*\*|\s|$)/gmu, "$1[$2]")
    .replace(/^###[ \t]+(.+)$/gm, (_,name:string) =>
    numbered || bare ? "### " + name : "## " + name);
  const literal = sections.replace(/`[^`\n]*`|https?:\/\/[^\s|]+|(?<![\\~])~(?!~)/g,
    text => text==="~" ? "\\~" : text);
  return strongBoundaries(literal, /[가-힣A-Za-z0-9]/g);
}

export function reportProblem(markdown:string) {
  if (!reportTitle(markdown)) return "첫 줄에 ‘## 문서 제목’을 적어 주세요.";
  if (!markdown.trim().includes("\n")) return "제목 아래에 보고서 본문을 적어 주세요.";
  if (/(?:^|\n)\s*(?:`{3}|~{3})|<\/?[a-zA-Z][^<>\n]*>|<!--/.test(foldCellBreaks(markdown))) return "HTML과 코드 울타리는 빼고 GFM 본문만 남겨 주세요.";
  if (new TextEncoder().encode(reportSource(markdown)).byteLength>524288) return "온편집의 한 문서 입력 크기를 넘었습니다. 작성 범위를 나눠 주세요.";
  return "";
}

// Do not substitute a character count for the layout of the *prepared* copy.
// SDK 1.5.0 has no blockLines. Capability discovery and a conservative result
// make the same host safe with both builds.
export function reportFit(draft:Prepared, markdown?:string) {
  const lines=(draft.layout as {blockLines?:Metric[]}).blockLines;
  const measured=Array.isArray(lines) && lines.length===draft.blocks.length && lines.every((x,i)=>x?.index===i);
  const bullets=draft.blocks.flatMap((b,index)=>{
    if (b.kind!=="paragraph" || !/^\s*(?:[○□※]|[ㅇ•-]\s)/.test(b.text)) return [];
    const line=measured ? lines![index] : undefined;
    const count=line?.lineCount;
    return [{index, text:b.text.trim(), page:line?.firstPage ?? null,
      count:typeof count==="number" && Number.isSafeInteger(count) && count>0 ? count : null}];
  });
  // Count rendered lines, including the label. A three-line exception is
  // distinct from a paragraph that needs the author's attention before opening.
  const overTarget=bullets.filter(b=>b.count!==null && b.count>2);
  const overLimit=overTarget.filter(b=>b.count!==3);
  const threeLines=overTarget.length-overLimit.length;
  const marks = (v:string) => v.trim()[0]==="•" ? "-" : v.trim()[0];
  const copy=markdown?.split("\n");
  if (copy) closeTableRows(copy); // A local edit may have omitted the outer pipes.
  // The editor sees the visible marker even when a strong span starts
  // before it. Compare the same sequence without changing the styled text.
  const source = copy?.map(v=>v.replace(/^(\s*)\*\*([□○ㅇ※-])\s+([^*\n]+)\*\*/, "$1$2 **$3**")).filter(v=>/^\s*(?:[○□※]|[ㅇ-]\s)/.test(v));
  const missing = source!==undefined && source.map(marks).join("")!==bullets.map(b=>marks(b.text)).join("");
  // Review the current copy while emphasis is still visible. Plain SDK text
  // cannot distinguish a bold group heading from the body following it.
  const issues:{kind:"mixed"|"label";text:string}[]=[];
  if (source) for (const text of source) {
    if (/^\s*□\s+\*\*[^*]+\*\*(?:\s+|[:：]\s*)\S/.test(text)) issues.push({kind:"mixed",text});
    if (/^\s*○\s/.test(text) && !/^\s*○\s+\*\*\([^*\n]+\)\*\*(?:\s|$)/.test(text))
      issues.push({kind:"label",text});
  }
  const needsReview=issues.length>0;
  return {bullets, overTarget, overLimit, threeLines, issues, needsReview, missing,
    valid:measured && !missing && bullets.every(b=>b.count!==null)};
}
