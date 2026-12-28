import type {Doc} from "./chatTypes";

const scanMessages: Record<string,string> = {
  preview_incomplete_body_used: "미리보기 대신 본문을 읽었습니다. 표와 배치는 원본에서 확인하세요.",
  review_boundary_unknown: "본문과 검토 메모의 경계가 불분명한 부분이 있습니다. 해당 문장은 원본을 확인하세요.",
  review_metadata_incomplete: "일부 검토 메모 정보를 읽지 못했습니다. 메모는 원본에서 확인하세요.",
  underline_metadata_incomplete: "일부 밑줄 정보를 읽지 못했습니다. 강조 표시는 원본에서 확인하세요.",
  visual_content_not_extracted: "그림·도형 속 글자는 본문 추출에서 제외됩니다. 그림은 원본에서 확인하세요.",
  speaker_notes_not_extracted: "발표자 노트는 제외됩니다.",
  hwp_layout_and_styles_unverified: "본문은 읽었지만 원본의 배치와 글자 서식은 확인하지 못했습니다.",
  ocr_pending: "남은 쪽을 인식하고 있습니다. 업무공간에서 진행 상황을 확인하세요.",
  ocr_grid_fallback: "표 검출기를 사용할 수 없어 선을 기준으로 셀을 추정했습니다.",
  ocr_cpu_fallback: "GPU를 사용할 수 없어 CPU에서 처리했습니다.",
  ocr_korean_v5: "한국어 PaddleOCR v5로 인식했습니다. 숫자와 표는 원본을 확인하세요.",
  ocr_text: "문자 인식(OCR) 결과입니다. 숫자와 표는 원본을 확인하세요.",
  ocr_empty: "글자를 인식하지 못한 이미지나 빈 쪽이 있습니다.",
  ocr_limit: "문자 인식 분량이나 처리 시간 한도에 도달했습니다. 파일을 나눠 첨부하세요.",
  ocr_busy: "문자 인식 요청이 많습니다. 잠시 후 다시 첨부하세요.",
  ocr_unavailable: "서버에서 문자 인식을 사용할 수 없습니다.",
  ocr_failed: "문자 인식에 실패한 부분이 있습니다. 더 선명한 원본을 첨부하세요.",
  archive_members_skipped: "압축 안의 미지원 형식이나 암호 파일은 제외했습니다.",
  archive_member_failed: "압축 안에 읽지 못한 파일이 있습니다. 개별 첨부해 확인하세요.",
  archive_member_partial: "압축 안에 일부만 읽은 문서가 있습니다.",
  archive_limit: "압축 해제 용량이나 항목 수가 한도를 넘었습니다. 나눠 첨부하세요.",
  invalid_archive_path: "압축 안에 잘못되거나 중복된 경로가 있습니다.",
  extraction_limit: "추출 한도를 넘었습니다. 나눠 첨부하세요.",
};

export function attachmentNotice(doc?: Doc) {
  if (!doc) return "";
  if (/\.(zip|pdf|png|jpe?g|webp|pptx|hwp|hwpx|docx)$/i.test(doc.name)) {
    const warnings: string[] = JSON.parse(doc.warnings);
    const info = warnings.filter(w => w !== "ocr_text" || !warnings.includes("ocr_korean_v5")).map(w => scanMessages[w]).filter(Boolean);
    if (warnings.includes("xlsx_display_cached_v1")) info.push("엑셀은 저장된 수식 결과만 읽으며 차트는 제외됩니다.");
    return info.join(" ") || (doc.status === "failed" ? "파일을 읽지 못했습니다. 형식과 암호 설정을 확인하세요." : "");
  }
  if (/\.(csv|tsv)$/i.test(doc.name) && doc.status !== "extracted") {
    const reason = doc.warnings.includes("table_encoding") ? "문자 인코딩을 읽지 못했습니다." : "파일 형식과 크기를 확인하세요.";
    return reason + " UTF-8과 CP949를 지원합니다. 엑셀에서 ‘다른 이름으로 저장 → CSV UTF-8’으로 저장한 뒤 다시 첨부하세요.";
  }
  if (!/\.xlsx$/i.test(doc.name)) return "";
  if (doc.status === "failed") return "엑셀 파일 형식과 크기를 확인한 뒤 다시 첨부하세요.";
  if (!doc.warnings.includes("xlsx_display_cached_v1")) return "이전 추출본입니다. 셀 표시 형식과 수식 저장값을 읽으려면 원본을 다시 첨부하세요. 차트는 제외됩니다.";
  return (doc.status === "partial" ? "일부만 읽었습니다. " : "") +
    "엑셀 수식은 저장된 결과만 읽으며 최신 여부는 확인할 수 없습니다. 일부 표시 형식과 차트는 지원하지 않습니다.";
}

export function sameDocument(a:Doc,b:Doc) {
  if(a.id===b.id)return true;
  if(a.workspace!==b.workspace || a.sharedTeam!==b.sharedTeam)return false;
  return (a.newest??a.id)===(b.newest??b.id) || (!!a.series && a.series===b.series);
}

export function exclusionNotice(doc:Doc,remaining:Doc[]) {
  const versions=remaining.filter(d=>sameDocument(doc,d)&&d.id!==doc.id).map(d=>"v"+d.version);
  return doc.name+" v"+doc.version+"를 첨부에서 제외했습니다. "+
    (versions.length?versions.join(", ")+"는 계속 첨부되어 있습니다. ":"")+
    (doc.approved ? "업무공간에는 남아 자동 참조될 수 있습니다."
      : "업무공간에 보관되며 현재 자동 참조되지 않습니다.");
}

// Display only. An extraction warning describes the reader, not a fact about
// the document. Keep Markdown source, identifiers, URLs and code examples intact.
const noticeToken=/(?<![\w./\\-])(`|\*\*|__|)([a-z][a-z0-9]*(?:_[a-z0-9]+)+)\1(?![\w/-]|\.\w)([ \t]*경고)?/g;

export function answerNotices(text:string) {
  if (!text.includes("_")) return text;
  let fence="";
  return text.split("\n").map(line=>{
    const marker=line.match(/^ {0,3}(`{3,}|~{3,})/)?.[1];
    if (fence) {
      if(marker?.startsWith(fence) && line.trim()===marker)fence="";
      return line;
    }
    if(marker){fence=marker;return line;}
    // Explain the preview fallback without claiming the body itself was truncated.
    line=line.replace(/(?:`preview_incomplete_body_used`|\bpreview_incomplete_body_used\b)[ \t]*경고가 있어,?[ \t]*(?:제공된 )?추출 블록 기준[ \t]*(비교|분석|요약)입니다[.]?/g,
      "미리보기에 없는 내용이 있어 추출된 본문을 기준으로 $1했습니다. 정확한 내용은 원문을 확인해 주세요.");
    let changed=false;
    const result=line.replace(noticeToken,(raw, _wrapper, code, warning)=>{
      if(!Object.hasOwn(scanMessages,code))return raw;
      changed=true;
      if(code==="preview_incomplete_body_used" && warning)
        return "미리보기에 일부 내용이 없어 본문을 직접 읽었다는 안내";
      return "‘"+scanMessages[code]+"’"+(warning?"라는 안내":"");
    });
    return changed ? result.replace(/(?:제공된 )?추출 블록 기준/g,"추출된 본문 기준") : line;
  }).join("\n");
}


// Search snippets can start or end inside an identifier. Omit the clipped
// token instead of guessing which warning it meant.
export function noticeExcerpt(text:string) {
  const cleaned=text.replace(/^…([a-z_]*_[a-z_]+)\b/, (raw,suffix)=>
    Object.keys(scanMessages).some(k=>k!==suffix && k.endsWith(suffix))?"…":raw)
    .replace(/\b([a-z]+_[a-z_]*)…$/, (raw,prefix)=>
      Object.keys(scanMessages).some(k=>k!==prefix && k.startsWith(prefix))?"…":raw);
  return answerNotices(cleaned);
}
