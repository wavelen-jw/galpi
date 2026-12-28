// Project simple TeX notation into document prose only. Never evaluate TeX
// or partially translate a formula containing an unsupported construct.
const symbols:Record<string,string>={
  rightarrow:"→",to:"→",leftarrow:"←",leftrightarrow:"↔",Rightarrow:"⇒",
  times:"×",div:"÷",pm:"±",cdot:"·",le:"≤",leq:"≤",ge:"≥",geq:"≥",neq:"≠",approx:"≈",
  downarrow:"↓",uparrow:"↑",
};
const amount=/^[ \t]*(\d+(?:,\d{3})*(?:\.\d+)?(?:[ \t]*(?:%[pP]?|퍼센트포인트|[조억만천백]\s*원|원|명|건|곳|개소|개|회|대|톤|시간|분|일|포인트))?)(?=$|[ \t|,.;:!?。)）\]*])/u;

function prose(text:string) {
  // Keep code, link destinations and escaped delimiters literal.
  const token=/(\x60+)[^\n]*?\1|https?:\/\/[^\s|]+|\]\([^\n)]*\)|\\[$\\]|\$\$([^$\n]+)\$\$|\$([^$\n]+)\$|\\\((.*?)\\\)|\\\[(.*?)\\\]/g;
  let out="", end=0;
  for(const match of text.matchAll(token)){
    const raw=match[2]??match[3]??match[4]??match[5];
    if(!raw?.includes("\\"))continue;
    const math=raw.trim().replace(/\\([A-Za-z]+|%)/g,(command,name)=>
      name==="%"?"%":Object.hasOwn(symbols,name)?symbols[name]:command);
    if(!/^[\d \t.,%()+\-=/→←↔⇒×÷±·≤≥≠≈↓↑]+$/.test(math))continue;
    out+=text.slice(end,match.index);
    end=match.index+match[0].length;
    const direction=math[0];
    if(direction==="↓"||direction==="↑"){
      const inside=math.slice(1).trim();
      const tail=text.slice(end);
      const value=amount.exec(inside||tail);
      if(value && (!inside||value[0]===inside)){
        if(!inside)end+=value[0].length;
        const word=direction==="↓"?"감소":"증가";
        out+=value[1]+(text.slice(end).trimStart().startsWith(word)?"":" "+word);
        continue;
      }
    }
    out+=math;
  }
  return out+text.slice(end);
}

export function documentMath(text:string) {
  if(!text.includes("\\"))return text;
  let fence="";
  return text.split("\n").map(line=>{
    const marker=line.match(/^ {0,3}(\x60{3,}|~{3,})/)?.[1];
    if(fence){
      if(marker?.startsWith(fence)&&marker===line.trim())fence="";
      return line;
    }
    if(marker){fence=marker;return line;}
    return /^(?: {4}|\t)/.test(line)?line:prose(line);
  }).join("\n");
}
