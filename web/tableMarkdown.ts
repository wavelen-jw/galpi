// A delimiter row carries column alignment only. Recover its width when the
// complete header and every data row agree. Never add or discard a data cell;
// leave pipes in code, links, escapes and ambiguous or ragged rows to GFM.
export function alignTableRules(text:string, mode:"width"|"default"="width") {
  if (!text.includes("|") || /^ *(?:\x60{3}|~{3})/m.test(text)) return text;
  const lines=text.split("\n");
  const cells=(line:string) => /^ {0,3}\|[^\\\x60]+\|\s*$/.test(line) && !line.includes("](")
    ? line.trim().slice(1,-1).split("|") : [];
  const rule=(s:string)=>/^\s*:?-{3,}:?\s*$/.test(s);
  for (let i=1;i+1<lines.length;i++) {
    const divider=cells(lines[i]);
    if (!divider.length || !divider.every(rule)) continue;
    const header=cells(lines[i-1]), width=header.length;
    if (width<2 || !header.every(s=>s.trim()) || header.every(rule)) continue;
    if (mode==="width" ? width===divider.length : width!==divider.length || !lines[i].includes(":")) continue;
    let j=i+1;
    while (j<lines.length && lines[j].includes("|")) {
      const row=cells(lines[j]);
      if (row.length!==width || row.every(rule)) break;
      j++;
    }
    if (j===i+1 || lines[j]?.includes("|")) continue;
    lines[i]=mode==="default" ? lines[i].replaceAll(":","") :
      "|"+header.map((_,n)=>divider[n] ?? "---").join("|")+"|";
    i=j-1;
  }
  return lines.join("\n");
}

// Keep an adjacent numbered heading and a footnote outside a pipe table.
// A lone pipe, example, ragged row or escaped delimiter is not evidence of
// a table boundary. Leave complex tables to GFM.
export function tableBoundaries(text:string) {
  if (!text.includes("|")) return text;
  const lines=alignTableRules(text).split("\n");
  const cells=(s:string)=>/^\|[^\\\x60]+\|\s*$/.test(s) ? s.trimEnd().slice(1,-1).split("|") : [];
  let fence="";
  for (let i=0;i<lines.length;i++) {
    const line=lines[i], marker=line.match(/^ {0,3}(\x60{3,}|~{3,})/)?.[1];
    if (fence || marker) {
      if (!fence) fence=marker!;
      else if (marker?.startsWith(fence) && line.trim()===marker) fence="";
      continue;
    }
    if (!i || i+1>=lines.length || !line.startsWith("|") || !line.includes("-")) continue;
    const divider=cells(line);
    if (divider.length<2 || !divider.every(s=>/^\s*:?-{3,}:?\s*$/.test(s))) continue;
    const heads=cells(lines[i-1]);
    if (heads.length!==divider.length || !heads.every(s=>s.trim()) || cells(lines[i+1]).length!==heads.length) continue;
    // Adjacent GFM tables are otherwise parsed as rows of the first table.
    // Require a complete header, delimiter and first row before splitting.
    const previous=lines[i-2]??"";
    if (!previous.endsWith("\n") && (cells(previous).length>=2 ||
        /^ {0,3}(?:\d{1,9}[.)]|[-*+] \[[ xX]\])[ \t]+\S/.test(previous))) lines[i-2]+="\n";
    let end=i+1;
    while (end+1<lines.length && cells(lines[end+1]).length===heads.length &&
        !cells(lines[end+1]).every(s=>/^\s*:?-{3,}:?\s*$/.test(s))) end++;
    if (/^ {0,3}(?:[※○□ㅇ]|[-*+] \[[ xX]\])[ \t]+[^|]+$/.test(lines[end+1] ?? "")) lines[end]+="\n";
    i=end;

  }
  return lines.join("\n");
}

// Keep breaks for newer Markdown importers. Use a folded copy for validation
// and for older kits that only support a single line per cell.
declare const __ONEDIT_CELL_BREAKS__:boolean;
export function editorCellBreaks(text:string) {
  return typeof __ONEDIT_CELL_BREAKS__ !== "undefined" && !__ONEDIT_CELL_BREAKS__ ? foldCellBreaks(text) : text;
}
// Fold only an attribute-free break
// between visible text in a table. Never enable HTML or change the answer.
export function foldCellBreaks(text:string) {
  if (!/<br[ \t]*\/?>/i.test(text) || /^ *(?:\x60{3}|~{3})/m.test(text)) return text;
  const lines=text.split("\n");
  const cells=(s:string)=>!/[\\\x60]|\]\(/.test(s) && s.includes("|") && !/^(?: {4}|\t)/.test(s)
    ? s.trim().replace(/^\||\|$/g,"").split("|") : [];
  for (let i=1;i<lines.length;i++) {
    const divider=cells(lines[i]);
    if (divider.length<2 || !divider.every(c=>/^:?-+:?$/.test(c.trim())) ||
        cells(lines[i-1]).length!==divider.length) continue;
    let j=i-1;
    while (j<lines.length && cells(lines[j]).length===divider.length) {
      lines[j]=lines[j].replace(/(?<=[^|\s<>])[ \t]*<br[ \t]*\/?>[ \t]*(?=[^|\s<>])/gi," ");
      j++;
    }
    i=j-1;
  }
  return lines.join("\n");
}
