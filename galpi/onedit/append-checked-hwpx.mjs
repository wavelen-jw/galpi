// Native-runtime integration example for a trusted local caller. Never expose
// the editor handle or pass model-generated coordinates. No working-copy writes.
export async function appendCheckedHwpx(HwpDocument, inputs) {
  if (!Array.isArray(inputs) || inputs.length < 2) throw Error("두 개 이상의 HWPX가 필요합니다.");
  const open = bytes => HwpDocument.openExternalDocument(bytes, "hwpx");
  const digest = async value => {
    const bytes = new TextEncoder().encode(value);
    const hash = await crypto.subtle.digest("SHA-256", bytes);
    return Array.from(new Uint8Array(hash), n => n.toString(16).padStart(2, "0")).join("");
  };
  // Empty boundary heads create invisible caret runs and can renumber SVG
  // clip paths. Preserve the id-to-reference bijection, every clip rectangle,
  // glyph, style and position. Do not rewrite text or image data.
  function canonicalClips(svg) {
    const ids = new Map();
    return svg.replace(/(<clipPath id="|clip-path="url\(#)((?:body|cell)-clip-)(\d+)(?="|\)")/g,
      (_, prefix, type, id) => {
        const key = type + id;
        if (!ids.has(key)) ids.set(key, ids.size);
        return prefix + type + ids.get(key);
      });
  }
  async function page(doc, i, sectionBase) {
    const svg = doc.renderPageSvg(i);
    const raw = doc.getPageTextLayout(i);
    const layout = JSON.parse(raw);
    layout.runs = layout.runs.filter(r => r.text !== "" || r.secIdx != null);
    for (const run of layout.runs) {
      if (run.secIdx != null) run.secIdx += sectionBase;
      // Style indices are local to a file. Compare resolved run formatting
      // and actual SVG instead of comparing indices in different palettes.
      delete run.charShapeId;
      delete run.paraShapeId;
    }
    return {
      text: await digest(doc.getPageText(i)), svg: await digest(svg),
      visual: await digest(canonicalClips(svg)), layout: await digest(JSON.stringify(layout)),
      rawLayout: await digest(raw),
    };
  }
  let dest, reopened;
  const pages = [];
  // A visual match alone cannot detect an unused margin or binding change.
  function sectionSignature(doc, index) {
    const def = JSON.parse(doc.getPageDef(index));
    if (!def || !['width','height','marginLeft','marginRight','marginTop','marginBottom',
        'marginHeader','marginFooter','marginGutter'].every(k => Number.isSafeInteger(def[k])))
      throw Error("구역의 용지 또는 여백 확인 실패");
    return JSON.stringify([doc.getParagraphCount(index), Object.entries(def).sort(([a],[b]) => a < b ? -1 : a > b ? 1 : 0)]);
  }
  const sections = [];
  const staged = [];
  async function verify(doc, stage) {
    if (doc.getSectionCount() !== sections.length ||
        sections.some((expected, i) => sectionSignature(doc, i) !== expected) || doc.pageCount() !== pages.length)
      throw Error(stage + " 구역, 용지, 여백 또는 쪽 수 불일치");
    for (let i = 0; i < pages.length; i++) {
      const got = await page(doc, i, 0), ref = pages[i];
      if (ref.visual !== got.visual || ref.text !== got.text || ref.layout !== got.layout)
        throw Error(stage + " 입력 " + ref.input + "의 " + ref.page + "쪽 원문 또는 표시 불일치");
      if (staged[i] && (staged[i].svg !== got.svg || staged[i].rawLayout !== got.rawLayout))
        throw Error(stage + " 입력 " + ref.input + "의 " + ref.page + "쪽 저장 전후 배치 불일치");
      staged[i] = got;
    }
  }
  try {
    for (const [index, bytes] of inputs.entries()) {
      let source;
      try {
        source = open(bytes);
        const count = source.getSectionCount(), base = sections.length;
        if (!count) throw Error("구역이 없습니다.");
        for (let s = 0; s < count; s++) sections.push(sectionSignature(source, s));
        for (let i = 0; i < source.pageCount(); i++)
          pages.push({input:index+1, page:i+1, ...await page(source, i, base)});
        if (!dest) { dest = source; source = undefined; continue; }
        const targetSection = dest.getSectionCount()-1;
        const request = {sourceSection:0, sourceStart:0, sourceEnd:source.getParagraphCount(0),
          targetSection, insertBefore:dest.getParagraphCount(targetSection), count:1};
        // An exact count opts into the whole submission. Core stages
        // all sections and remaps their dependencies before committing.
        dest.importParagraphBlock(source, JSON.stringify({request, appendDocumentSections:count}));
      } catch (cause) {
        throw new Error("입력 " + (index+1) + " 취합 실패", {cause});
      } finally { source?.free(); }
    }
    await verify(dest, "취합 직후");
    const bytes = dest.exportHwpx();
    reopened = open(bytes);
    await verify(reopened, "재열기");
    return {bytes, pages};
  } finally { reopened?.free(); dest?.free(); }
}
