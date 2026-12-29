import type { Turn } from "./chatTypes";
import type { Ref } from "./chatTypes";

// A supplied count validates plain handles. A description also requires the
// actual issued passage. Never look up a document or allocate numbers by name.
export type CitationScope = number | readonly Pick<Ref, "source"|"title"|"location"|"version">[];
type Citation = {start:number;end:number;label:string;numbers:number[]};

function issued(scope:CitationScope,n:number) {
  if (typeof scope==="number") return n>=1 && n<=scope;
  const ref=scope[n-1];
  return !!ref?.source && !!ref.location && ref.location!=="unavailable";
}

function citationGroup(token:string,scope:CitationScope) {
  const parts=token.slice(1,-1).split(/[,，·ㆍ・]/).map(s=>s.trim());
  const mixed=parts.length>1 && !/^S\d/.test(parts[0]);
  const label=mixed ? parts.shift()! : "";
  if (mixed && (!label || typeof scope==="number")) return;
  const group=new Set<number>();
  let length=0;
  for (const part of parts) {
    // Older answers used a tilde or omitted the second S in a single range.
    const legacy=parts.length===1 && /^S([1-9]\d{0,6})(?:~S?|[–-])([1-9]\d{0,6})$/.exec(part);
    const range=legacy || /^S(\d+)(?:\s*[-–—]\s*S(\d+))?$/.exec(part);
    if (!range) return;
    const lo=Number(range[1]),hi=Number(range[2]??range[1]);
    length+=hi-lo+1;
    if (!Number.isSafeInteger(hi) || hi<lo || hi-lo>=(legacy?30:32) || length>64) return;
    for (let n=lo;n<=hi;n++) {
      if (!issued(scope,n)) return;
      group.add(n);
    }
  }
  const numbers=[...group];
  if (label && typeof scope!=="number") {
    const first=scope[numbers[0]-1];
    if (typeof first.title!=="string" || !first.source.startsWith("D") || numbers.some(n=>{
      const ref=scope[n-1];
      return ref.source!==first.source || ref.title!==first.title || ref.version!==first.version;
    })) return;
    const title=first.title.normalize("NFC"), stem=title.replace(/\.[a-zA-Z0-9]{1,8}$/,"");
    const name=label.normalize("NFC");
    if (name!==title && name!==stem && !(name.length>=2 && name===stem.split(/[\s_.-]+/).at(-1))) return;
  }
  return {label,numbers};
}

// Shared by link detection, source cleanup and the optional report copy.
function proseFilter() {
  let fence="";
  return (line:string) => {
    const content=line.replace(/^(?: {0,3}>[ \t]?)+/,"");
    const marker=content.match(/^ {0,3}(\x60{3,}|~{3,})/)?.[1];
    if (fence || marker) {
      if (!fence) fence=marker!;
      else if (marker?.startsWith(fence) && content.trim()===marker) fence="";
      return false;
    }
    return !/^(?: {4}|\t)/.test(content);
  };
}

// Only literal bracket tokens in prose. Keep positions so Markdown rendering
// and report copy cannot reinterpret an escaped token or a link as a citation.
export function linkDefinitions(text:string) {
  return new Set(Array.from(text.matchAll(/^ {0,3}\[([^[\]\n]+)\]:/gm),m=>m[1].trim().toLowerCase()));
}

export function citationSpans(text:string,scope:CitationScope,definitions=linkDefinitions(text)) {
  const result:Citation[]=[];
  if (!text.includes("[") || !(typeof scope==="number" ? scope : scope.length)) return result;
  const prose=proseFilter();
  let offset=0;
  for (const line of text.split("\n")) {
    const base=offset;
    offset+=line.length+1;
    if (!prose(line)) continue;
    for (const match of line.matchAll(/(\x60+).*?\1|https?:\/\/\S+|\\.|!?\[(?:[^[\]]|\[[^[\]]*\])*\]\([^)]*\)|\[([^[\]]{1,256})\]/g)) {
      if (!match[2] || definitions.has(match[2].trim().toLowerCase())) continue;
      const start=match.index!,end=start+match[0].length;
      if (/[!\\a-zA-Z_[]/.test(line[start-1]??"") || /[a-zA-Z0-9_(]/.test(line[end]??"")) continue;
      const next=line.slice(end).match(/^\[([^[\]]*)\]/)?.[1];
      if (next!==undefined && (!/^S[0-9]/.test(next) || definitions.has(next.trim().toLowerCase()))) continue;
      const group=citationGroup(match[0],scope);
      if (group) result.push({start:base+start,end:base+end,...group});
    }
  }
  return result;
}

export function citedNumbers(answer:string,available:CitationScope=Number.MAX_SAFE_INTEGER) {
  return new Set(citationSpans(answer,available).flatMap(c=>c.numbers));
}

// Offer only a file handle delivered for a current attachment. Its presence
// does not mean that the model used it or that it supports a particular claim.
export function uncitedFiles(ids:readonly string[],refs:ReadonlyArray<{source:string;location:string}>,cited:Set<number>) {
  const remaining=new Set(ids);
  for (const n of cited) if (refs[n-1]) remaining.delete(refs[n-1].source);
  return refs.flatMap((r,i)=>r.location==="file" && r.source.startsWith("D") && remaining.delete(r.source) ? [i] : []);
}

// Drop only issued source mentions, including within tables and paragraphs.
export function reportCopy(text:string,available:CitationScope) {
  const spans=citationSpans(text,available);
  const prose=proseFilter();
  let offset=0,i=0;
  return text.split("\n").map(line=>{
    const base=offset;
    offset+=line.length+1;
    if (!prose(line)) return line;
    let result="",cursor=0;
    while(i<spans.length && spans[i].start<offset) {
      const span=spans[i++];
      result+=line.slice(cursor,span.start-base)+span.label;
      cursor=span.end-base;
      if(cursor===line.length||/[\s.,!?。:;)]/.test(line[cursor]))result=result.trimEnd();
    }
    return (result+line.slice(cursor)).trimEnd();
  }).join("\n");
}

// Preserve the provider record for continuity and approval hashes. Only project
// machine citation fragments; prose in a foreign language is still user content.
export function answerView(text:string, available:CitationScope) {
  let broken=false;
  const prose=proseFilter();
  const hasReferences=citedNumbers(text,available).size>0;
  const body=text.split("\n").map(line=>{
    if (!prose(line)) return line;
    // Only a trailing, explicitly self-editing citation note adjacent to
    // a provider control token. Never discard an ordinary English paragraph.
    const source=line.replace(/(\uE200(?:cite|filecite)[^\uE201\n]*\uE201)[ \t]+((?:wait\b|oops\b|i (?:need|should|must)\b|need to\b)[^\n]{1,420})$/i,
      (all,tag,note)=>!line.includes("\x60") && /\b(?:citations?|handles?)\b/i.test(note)
        && /\b(?:format|correct|fix|replace|use)\b/i.test(note) && !/[가-힣]/.test(note) ? tag : all);
    const cells=line.includes("|") ? new Set(line.split("|").map(c=>c.trim())) : undefined;
    const cleaned=source.replace(/(\x60+).*?\1|https?:\/\/\S+|\\.|!?\[[^\]\n]*\]\([^)\n]*\)|\uE200(?:cite|filecite)(?:[^\uE200\uE201\n]*\uE201|(?:\uE202[\w:-]*)*)|【\d+:\d+†[^】\n]*】|(?<![\\!])\[\s*S\d+(?:[\s,，–—-]+S\d+)*\s*(?:\](?!\(|\[(?!S\d))|$)/gu,
      (token,_code,index)=>{
        if (token.startsWith("\uE200")) {
          const handles=token.slice(1,-1).split("\uE202").slice(1);
          if (token.endsWith("\uE201") && handles.length) {
            const valid=handles.filter(h=>/^S[1-9]\d*$/.test(h) && issued(available,Number(h.slice(1))));
            if (valid.length!==handles.length) broken=true;
            return valid.map(h=>"["+h+"]").join("");
          }
        }
        if (token.includes("](")) return token;
        if (token.startsWith("[S") || /^\[\s+S/.test(token)) {
          if (citedNumbers(token,available).size) return token;
          // Preserve literal inventory IDs and standalone table cell values.
          if (cells?.has(token) || (token.endsWith("]") && (!hasReferences ||
              (source[index-1]!=="]" && source[index+token.length]!=="[")))) return token;
        } else if (!/^[\uE200【]/.test(token)) return token;
        broken=true;
        return "";
      });
    if (cleaned===line) return line;
    return cleaned.replace(/(?:^|\s)\*\*\s*$/,"").trimEnd();
  }).join("\n");
  return {body,broken};
}

// Display only. Keep the answer, downloads and future-turn authority unchanged.
export function displayCitations(text:string, refs:ReadonlyArray<{source:string;location:string}>, invalid?:()=>void) {
  if (!refs.length || !/[【(（]\s*S|\|\s*S\d+\s*\(line /i.test(text)) return text;
  let fence="", column=-1;
  return text.split("\n").map((line, i, lines)=>{
    const marker=line.match(/^ {0,3}(\x60{3,}|~{3,})/)?.[1];
    if (marker || fence || /^(?: {4}|\t)/.test(line)) {
      column=-1;
      if (marker) {
        if (!fence) fence=marker;
        else if (marker.startsWith(fence) && line.trim()===marker) fence="";
      }
      return line;
    }
    // Plain S numbers are also inventory codes. Require a GFM source
    // column and an exact location on the supplied file reference.
    if (!line.includes("|") || line.includes("\\|")) column=-1;
    else if (/^\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)+\|?\s*$/.test(line)) {
      column=lines[i-1]?.split("|").findIndex(c=>/^(?:근거|출처|원문 근거|source)$/i.test(c.trim())) ?? -1;
    } else if (column>=0) {
      const cells=line.split("|");
      const match=cells[column]?.trim().match(/^S([1-9]\d*)\s*\((line [1-9]\d*)\)$/i);
      if (match) {
        const ref=refs[Number(match[1])-1];
        if (ref?.source.startsWith("D") && ref.location===match[2].toLowerCase()) {
          cells[column]=cells[column].replace(/S\d+/i,"[S"+match[1]+"]");
          line=cells.join("|");
        }
      }
    }
    return line.replace(/(\x60+).*?\1|https?:\/\/\S+|\\.|!?\[[^\]\n]*\]\([^)\n]*\)|【(\s*S\d+(?:[\s,，·ㆍ・–—-]+S\d+)*\s*)】|(?<!\])\((\s*S\d+(?:\s*[,，·ㆍ・]\s*S\d+)+\s*)\)|（(\s*S\d+(?:\s*[,，·ㆍ・]\s*S\d+)+\s*)）/gu,
      (token,_,corner,round,wide)=>{
        const label=corner||round||wide;
        if (!label) return token;
        const numbers=citedNumbers("["+label+"]",refs.length);
        if (numbers.size && [...numbers].every(n=>refs[n-1]?.source)) return "["+label+"]";
        invalid?.();
        return token;
      });
  }).join("\n");
}

// A delivery notice has no place in a document, but a technical discussion
// of file formats or an ordinary introductory paragraph must survive.
export function documentBody(text:string) {
  const lines=text.trim().split(/\r?\n/);
  const notice=/^(?:(?:현재|이 대화|여기|죄송|직접|요청하신|제가|저는|한글|HWP|\.hwp|파일|지금)[^.!?]{0,80})?(?:\.?hwpx?|한글\s*(?:문서|파일)|파일)[^!?]{0,70}(?:첨부|제공|생성|전송|만들|내려받|다운로드)[^!?]{0,28}(?:없습니다|어렵습니다|못합니다|않습니다)[.。]?(?:\s*(?:아래|대신|다음|본문)[^.]{0,96}[.。:]?)?$/i;
  if (!notice.test(lines[0].replace(/\*\*|\x60/g,""))) return text;
  lines.shift();
  while (lines.length && /^(?:\s*|---|(?:아래|다음|대신).{0,60}(?:입니다|드립니다|같습니다)[.:]?)$/.test(lines[0].trim())) lines.shift();
  return lines.join("\n").trim();
}

// Only adjacent, explicitly linked messages on the current branch qualify.
export function continuationParts(turns: Turn[], index: number) {
  let turn=turns[index];
  if(!turn || turn.status!=="completed" || !turn.answer) return;
  const parts=[turn];
  for (;;) {
    const link=turn.receipts?.find(r=>r.resumeOf)?.resumeOf;
    if(!link) break;
    const previous=turns[--index];
    if(!previous || previous.status!=="interrupted" || !previous.answer ||
       turn.parent!==link || previous.id!==link || turn.model!==previous.model) return;
    parts.push(previous);
    turn=previous;
  }
  if(parts.length>1) return parts.reverse();
}

// A model may prepend whitespace to the echoed join text. Suppress only
// a long exact overlap with an identical citation namespace, for display.
function remainder(previous:Turn, current:Turn) {
  const next=current.answer;
  const trimmed=next.trimStart();
  const tail=previous.answer.slice(-120);
  if(trimmed.length<32 || tail.length<32) return next;
  for(let size=Math.min(trimmed.length,tail.length);size>=32;size--){
    if(trimmed.startsWith(tail.slice(-size)) &&
       JSON.stringify(previous.refs)===JSON.stringify(current.refs)) return trimmed.slice(size);
  }
  return next;
}

// Source numbers are local to a turn. Assign display numbers only, retaining
// the original endpoint for every click. No excerpts are fetched or cached.
export function combinedAnswer(parts: Turn[]) {
  const targets:{turn:Turn; index:number; label:number}[]=[];
  const labels=new Map<string,number>();
  const used=new Set<number>();
  let extra=parts.reduce((n,t)=>Math.max(n,t.refs.length),0);
  const fragments=parts.map((t,i)=>i ? remainder(parts[i-1],t) : t.answer);
  if(!extra) return {body:fragments.join(""),targets,broken:false};
  const pieces=fragments.map((text,i)=>displayCitations(text,parts[i].refs));
  let end=0;
  const ends=pieces.map(piece=>end+=piece.length);
  let part=0, offset=0, fence="", broken=false;
  const text=pieces.join("").replaceAll("\uE100","\uFFFD");
  const body=text.split("\n").map(line=>{
    const start=offset;
    offset+=line.length+1;
    const marker=line.match(/^ {0,3}(\x60{3,}|~{3,})/)?.[1];
    if(fence || marker){
      if(!fence) fence=marker!;
      else if(marker?.startsWith(fence) && line.trim()===marker) fence="";
      return line;
    }
    if(/^(?: {4}|\t)/.test(line)) return line;
    return line.replace(/(\x60+).*?\1|https?:\/\/\S+|\\.|!?\[[^\]\n]*\]\([^\n)]*\)|(?<![!\\])(?:\[\s*S\d+[^[\]\n]{0,254}\]|【\s*S\d+[^】\n]{0,254}】|\uE200(?:cite|filecite)(?:\uE202S\d+)+\uE201)/gu,
      (token,code,i)=>{
        if(code || token.includes("](")) return token;
        const group=token.startsWith("【") ? "["+token.slice(1,-1)+"]" :
          token.startsWith("\uE200") ? "["+token.slice(1,-1).split("\uE202").slice(1).join(",")+"]" : token;
        const numbers=citedNumbers(group);
        if(!numbers.size) return token;
        // A tag divided by a crash belongs to the fragment that opened it.
        while(start+i>=ends[part]) part++;
        const turn=parts[part];
        if([...numbers].some(n=>!turn.refs[n-1]?.source)){
          broken=true;
          return "〔"+group.slice(1,-1)+" 연결 불가〕";
        }
        return [...numbers].map(n=>{
          const ref=turn.refs[n-1];
          const key=JSON.stringify([ref.source,ref.location,ref.version,ref.updated]);
          if(!labels.has(key)){
            const label=used.has(n) ? ++extra : n;
            labels.set(key,label);
            used.add(label);
          }
          targets.push({turn,index:n-1,label:labels.get(key)!});
          return "\uE100[S"+targets.length+"]";
        }).join("");
      });
  }).join("\n");
  return {body,targets,broken};
}
