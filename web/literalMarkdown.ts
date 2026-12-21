// Escape only intraword masks and numeric ranges. Fences, inline code and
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
    return line.replace(/(\x60+).*?\1|\]\([^)]*\)|https?:\/\/\S+|(?<=[\p{L}\d])\*+(?=[\p{L}\d])|(?<=\d)~(?=\d)/gu,
      (token,_code,index)=>!paired.has(index) && (token.startsWith("*") || token==="~") ? [...token].map(c=>"\\"+c).join("") : token);
  }).join("\n");
}
