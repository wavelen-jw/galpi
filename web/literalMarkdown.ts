// Normalize intraword masks and numeric ranges. Fences, inline code and
// link destinations must remain byte-for-byte intact.
export function literalMarkdown(text:string) {
  let fence="";
  return text.split("\n").map(line=>{
    const marker=line.match(/^ {0,3}(\x60{3,}|~{3,})/)?.[1];
    if (fence) {
      if (marker?.startsWith(fence) && line.trim()===marker) fence="";
      return line;
    }
    if (marker) { fence=marker; return line; }
    // Keep paired strong delimiters in Korean phrases such as **3곳**에서.
    // A mask in a name (김**수) has no opening delimiter at a word boundary.
    const paired=new Set<number>();
    for(const pair of line.matchAll(/(?<![\p{L}\d*])\*\*(?!\s)([^*\x60]+?)(?<!\s)\*\*(?!\*)/gu)){
      paired.add(pair.index!+pair[0].length-2);
    }
    const protectedLine=line.replace(/(\x60+).*?\1|\]\([^)]*\)|https?:\/\/\S+|(?<=[\p{L}\d])\*+(?=[\p{L}\d])|(?<=\d)~(?=\d)/gu,
      (token,_code,index)=>!paired.has(index) && (token.startsWith("*") || token==="~") ? [...token].map(c=>"\\"+c).join("") : token);
    return strongBoundaries(protectedLine);
  }).join("\n");
}

export function strongBoundaries(literal:string, adjacent=/[가-힣]/g) {
  if (!literal.includes("**")) return literal;
  // GFM punctuation boundaries: **25%**임 can otherwise paint the stars.
  // Represent the adjacent letter by its exact GFM character reference.
  // No added whitespace, invisible characters, or change in emphasis span.
  const escapes = new Set<number>();
  for (const m of literal.matchAll(/(\x60+).*?\1|\]\([^)\n]*\)|https?:\/\/[^\s|]+|(?<![\\*])\*\*(?!\s)([^*\n]+?)(?<!\s)\*\*(?!\*)/g)) {
    if (!m[2]) continue;
    if (/^[\p{P}\p{S}]/u.test(m[2])) escapes.add(m.index! - 1);
    if (/[\p{P}\p{S}]$/u.test(m[2])) escapes.add(m.index! + m[0].length);
  }
  if (!escapes.size) return literal;
  return literal.replace(adjacent, (c,i) => escapes.has(i) ? "&#"+c.charCodeAt(0)+";" : c);
}
