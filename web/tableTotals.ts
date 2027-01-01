import type {Element,ElementContent} from "hast";

function plain(node:ElementContent):string{
  if(node.type==="text")return node.value;
  if(node.type!=="element" || node.tagName==="button")return "";
  return node.children.map(plain).join("");
}

// Only compare an explicit grand total against complete, homogeneous integer columns.
export function totalWarnings(table:Element){
  const rows=table.children.flatMap(section=>section.type==="element"?
    section.children.flatMap(row=>row.type==="element"&&row.tagName==="tr"?
      [row.children.filter(cell=>cell.type==="element"&&["th","td"].includes(cell.tagName)).map(cell=>plain(cell).trim())]:[]):[]);
  const header=rows.shift(),total=rows.pop();
  if(!header||!total||rows.length<2||!/^(합계|총계)(?:\s*[(（][^()（）]+[)）])?$/.test(total[0])||
    rows.some(r=>!r[0]||/합계|총계|소계|누계/.test(r[0])))return [];
  return total.flatMap((value,i)=>{
    if(!i)return [];
    const numbers=[...rows.map(r=>r[i]??""),value].map(v=>v.match(/^(-?(?:\d+|\d{1,3}(?:,\d{3})+))\s*(원|만\s*원|천\s*원|억\s*원|명|개|건|곳)?$/));
    const unit=numbers[0]?.[2]?.replace(/\s/g,"")??"";
    if(numbers.some(n=>!n||(n[2]?.replace(/\s/g,"")??"")!==unit))return [];
    const amounts=numbers.map(n=>Number(n![1].replace(/,/g,"")));
    const stated=amounts.pop()!;
    const sum=amounts.reduce((a,b)=>a+b,0);
    if(![sum,stated,...amounts].every(Number.isSafeInteger)||sum===stated)return [];
    return [`${header[i]||i+1+"열"}의 세부 합은 ${sum.toLocaleString("ko-KR")}${unit}입니다. 기재 합계 ${value}와 대조하세요.`];
  });
}
