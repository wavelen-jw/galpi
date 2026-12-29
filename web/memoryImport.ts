export const MEMORY_SECTIONS = [
  "인구통계 정보",
  "관심분야 및 선호 사항",
  "인간관계",
  "날짜가 지정된 이벤트, 프로젝트, 계획",
  "요청 사항",
] as const;

export const MEMORY_IMPORT_PROMPT = `한 AI 어시스턴트에서 다른 AI 어시스턴트로 사용자의 맥락을 옮기려 해. 확인할 수 있는 과거 대화와 저장된 기억을 살펴보고 사용자에 대해 알고 있는 내용을 한국어로 요약해 줘.

1인칭과 2인칭 대명사 대신 ‘사용자’ 또는 중립적인 표현을 사용해 줘. 특히 요청 사항과 선호 사항은 가능한 한 사용자가 쓴 문구를 그대로 유지해 줘. 추측하거나 비밀번호, 인증번호, 민감한 개인정보, 비공개 업무자료를 포함하지 마.

다음 다섯 제목을 순서대로 그대로 사용해 줘. 확인된 각 항목을 별표(*)로 시작하는 한 줄로 적고, 확인할 내용이 없는 섹션은 비워 둬.

1. ${MEMORY_SECTIONS[0]}
선호하는 이름, 직업, 학력, 대략적인 거주지
2. ${MEMORY_SECTIONS[1]}
지속적이고 활발한 활동만 포함하고 단순한 물건 소유나 일회성 구매는 제외
3. ${MEMORY_SECTIONS[2]}
확인되었으며 지속적인 관계
4. ${MEMORY_SECTIONS[3]}
중요한 최근 활동의 기록
5. ${MEMORY_SECTIONS[4]}
앞으로 따라 달라고 명시한 규칙과 동작에 대한 수정 사항 중 저장된 기억에 있는 규칙만 포함하고, 대화에만 있는 요청은 제외

각 항목의 근거가 되는 사용자 문장을 그대로 인용해 줘. 다음 예시의 형식을 따르고 확인할 수 없는 인용문이나 날짜는 지어내지 말고 생략해 줘.
* 사용자의 이름은 <name>입니다.
    * 증거: 사용자가 "<name>(이)라고 불러 줘"라고 말했습니다. 날짜: [YYYY-MM-DD].

서론, 끝맺음말, 부연 설명은 생략해 줘. 마지막 줄에 ‘가져온 위치: <name>’을 적고 <name>에는 현재 AI 서비스 이름(ChatGPT, Claude, Gemini, Grok 등)을 넣어 줘.`;

type ImportedItem = {section:number, body:string, evidence:string, date:string};

const listMarker = /^(?:[-+*•▪◦○]|\d{1,3}[.)])\s+/;
const missing = /^(?:(?:확인된|저장된|기록된|알려진|해당|관련)?(?:정보|내용|사실|기록|항목|사항|요청사항|언급|근거)?(?:없음|이?없습니다|가없습니다)|미상|미확인|확인불가|알수없음|N\/A|[-—])$/i;
const citationLabel = /(?:^|\s)(?:\*\*)?(?:증거|근거)(?:\*\*)?\s*[:：](?:\*\*)?\s*/;
const plain = (value:string) => value.replace(/\*\*([^*]+)\*\*/g, "$1").trim();
const sectionKey = (label:string) => label.replace(/[\s,·:：]/g, "");
const headings = MEMORY_SECTIONS.map(sectionKey);

function addEvidence(item:ImportedItem, text:string) {
  const date = /(?:^|\s)(?:\*\*)?(?:날짜|일자)(?:\*\*)?\s*[:：](?:\*\*)?\s*\[?(\d{4}-\d{2}-\d{2})\]?[.。]?$/.exec(text);
  if (date) {
    item.date = date[1];
    text = text.slice(0, date.index).trimEnd();
  }
  if (text) item.evidence = item.evidence ? item.evidence + "\n" + text : text;
}

// Parse only the labeled list. Quotes and dates are review metadata, never memory bodies.
export function parseMemoryImport(text:string) {
  const items:ImportedItem[] = [];
  let source = "", section = 0, skipped = 0;
  let current:ImportedItem | undefined;
  const lines = text.split(/\r\n?|\n/).map(s=>s.trim().replace(/^>\s*/, "")).filter(Boolean);
  for (const [i, line] of lines.entries()) {
    if (/^(?:---+|\*\*\*+|```.*)$/.test(line)) continue;
    const heading = /^#{1,6}\s*/.test(line);
    const content = line.replace(/^#{1,6}\s*/, "");
    const value = content.replace(listMarker, "");
    const normalized = plain(value);
    const location = /^가져온\s*위치\s*[:：]\s*(.+)$/.exec(normalized);
    if (location) {
      source = location[1].replace(/[.。]$/, "").trim();
      break;
    }
    const label = normalized.replace(/^\d+[.)]\s*/, "").split(/[:：]/, 1)[0].replace(/\([^()]*\)\s*$/, "");
    const category = headings.indexOf(sectionKey(label)) + 1;
    if (category || heading) {
      section = category;
      current = undefined;
      continue;
    }
    if (!section) continue;
    const citation = citationLabel.exec(value);
    if (citation?.index === 0 || /^(날짜|일자)\s*[:：]/.test(normalized)) {
      if (current) addEvidence(current, value.slice(citation?.[0].length ?? 0));
      continue;
    }
    const body = plain(value.slice(0, citation?.index));
    current = undefined;
    // Browser text selections can lose bullet markers. Require an explicit quote in that case.
    const hasEvidence = !!citation || citationLabel.exec(lines[i+1]?.replace(listMarker, "") ?? "")?.index === 0;
    if ((!listMarker.test(content) && !hasEvidence) || !body || body.includes("<name>") ||
        missing.test(body.replace(/[\s.[\]()。]/g, ""))) {
      skipped++;
      continue;
    }
    current = {section, body, evidence:"", date:""};
    if (citation) addEvidence(current, value.slice(citation.index + citation[0].length));
    items.push(current);
  }
  return {source, items, skipped};
}
