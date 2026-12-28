import type {HostDocumentSpec,Prepared} from "onedit-ai-host-sdk";

// Host comparison only. Never use this projection as the document request,
// original answer, preview, approval input, or exported document.
const symbols=new Map(Object.entries({
  rightarrow:"→",leftarrow:"←",leftrightarrow:"↔",uparrow:"↑",downarrow:"↓",
  Rightarrow:"⇒",Leftarrow:"⇐",Leftrightarrow:"⇔",times:"×",div:"÷",cdot:"⋅",
  pm:"±",mp:"∓",le:"≤",leq:"≤",ge:"≥",geq:"≥",ne:"≠",neq:"≠",approx:"≈",infty:"∞",
}));

export function symbolComparison(notes:readonly string[]|undefined,preview:Pick<Prepared,"warnings">) {
  return !!notes?.includes("inline-latex-symbols-v1") && preview.warnings.includes("LATEX_SYMBOLS");
}

// Walk complete spans, including unsupported ones. A nested command inside
// a compound expression must never become an independent allowed change.
export function expectedSymbols(text:string){
  if(!text.includes("$"))return text;
  const tokens=/\]\(|\/\/|www\.|mailto:|\x60+|~{3,}|\\+[$([]|\$/gi;
  let result="",cursor=0;
  for(let m; (m=tokens.exec(text));){
    const token=m[0],start=m.index;
    if(token==="]("){
      let depth=1;
      while(depth && tokens.lastIndex<text.length){
        const ch=text[tokens.lastIndex++];
        if(ch==="\n"||ch==="\r")break;
        if(ch==="\\" && /[()\\]/.test(text[tokens.lastIndex]))tokens.lastIndex++;
        else if(ch==="(")depth++;
        else if(ch===")")depth--;
      }
      continue;
    }
    if(token[0]==="\x60"||token[0]==="~"){
      const end=text.indexOf(token,tokens.lastIndex);
      if(end<0)break;
      tokens.lastIndex=end+token.length;
      continue;
    }
    if(token==="//" || /^[a-z]/i.test(token)){
      while(tokens.lastIndex<text.length && !/[\s<>"']/.test(text[tokens.lastIndex]))tokens.lastIndex++;
      continue;
    }
    const pair=token.endsWith("(")?"\\)":token.endsWith("[")?"\\]":"";
    const close=pair||(text[tokens.lastIndex]==="$"?"$$":"$");
    const from=tokens.lastIndex+Number(close==="$$");
    let end=from,depth=0;
    while(end<text.length && (depth||!text.startsWith(close,end))){
      const ch=text[end];
      if(close==="$" && /[\r\n]/.test(ch))break;
      if(ch==="\\" && (/[{}]/.test(text[end+1]) || token==="$" && text[end+1]==="$"))end++;
      else if(ch==="{")depth++;
      else if(ch==="}" && depth)depth--;
      end++;
    }
    const body=text.slice(from,end);
    if(close==="$"&&!depth&&!body.includes("\\")&&!/[{}_^*]/.test(body))continue;
    const closed=text.startsWith(close,end);
    tokens.lastIndex=end+(closed?close.length:0);
    if(token!=="$"||close!=="$"||!closed||depth)continue;
    if(text[end+1]==="$"&&!/^ *\\[a-zA-Z]+ *\$/.test(text.slice(end+2)))continue;
    const command=/^ *\\([a-zA-Z]+) *$/.exec(body);
    const value=command&&symbols.get(command[1]);
    if(value){result+=text.slice(cursor,start)+value;cursor=end+1;}
  }
  return cursor?result+text.slice(cursor):text;
}

export function comparisonSpec(input:HostDocumentSpec,enabled:boolean):HostDocumentSpec {
  if(!enabled)return input;
  return {...input,blocks:input.blocks.map(block=>{
    if(block.kind==="list")return {...block,items:block.items.map(expectedSymbols)};
    if(block.kind!=="table")return {...block,text:expectedSymbols(block.text)};
    if("rows" in block)return {...block,rows:block.rows.map(row=>row.map(expectedSymbols))};
    return {...block,grid:{...block.grid,cells:block.grid.cells.map(c=>({...c,text:expectedSymbols(c.text)}))}};
  })};
}
