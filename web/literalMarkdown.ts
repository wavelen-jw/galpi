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
    return line.replace(/(\x60+).*?\1|\]\([^)]*\)|https?:\/\/\S+|(?<=[\p{L}\d])\*+(?=[\p{L}\d])|(?<=\d)~(?=\d)/gu,
      token=>token.startsWith("*") || token==="~" ? [...token].map(c=>"\\"+c).join("") : token);
  }).join("\n");
}
