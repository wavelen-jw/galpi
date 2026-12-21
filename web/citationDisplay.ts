export function cellText(location:string, body:string) {
  const row=/^(.+)\/row (\d+)$/.exec(location);
  if(!row)return body;
  try {
    const raw=JSON.parse(body);
    const cells:unknown=Array.isArray(raw)?raw:raw?.cells;
    if(!Array.isArray(cells))return body;
    return cells.flatMap((value,index)=>{
      let col="";
      for(let n=index+1;n>0;n=Math.floor((n-1)/26))col=String.fromCharCode(65+(n-1)%26)+col;
      const address=col+row[2];
      const formula=raw.cell_info?.[address]?.formula;
      if(!formula && (value===""||value==null))return [];
      const display=value===""||value==null?"값 없음":String(value);
      return [address+"  "+display+(formula?"  (수식 "+formula+" · 저장된 결과, 최신 여부 미확인)":"")];
    }).join("\n") || body;
  } catch {return body;}
}

export function sourceLocation(location:string) {
  const hwp=/^BodyText\/Section(\d+)@/.exec(location);
  if(hwp)return (Number(hwp[1])+1)+"구역 · 본문";
  const slide=/^ppt\/slides\/slide(\d+)\.xml\//.exec(location);
  if(slide) {
    const cell=/\/tbl\/r(\d+)c(\d+)\//.exec(location);
    return "슬라이드 원본 "+slide[1]+(cell?" · 표 "+(+cell[1]+1)+"행 "+(+cell[2]+1)+"열":"");
  }
  const part=/^Contents\/section(\d+)\.xml\/(\d+)\/p(?:\/(.*))?$/i.exec(location);
  if(!part)return /\.xml(?:\/|$)/i.test(location)?"문서 본문":location
    .replace(/^line (\d+)$/,"$1행").replace(/^(.+)\/row (\d+)$/,"$1 시트 · $2행")
    .replace(/^page (\d+)/,"$1쪽").replace(/^file$/,"파일 전체");
  const where=[(Number(part[1])+1)+"구역",(Number(part[2])+1)+"번째 문단"];
  if(part[3]?.includes("table"))where.push(part[3].includes("caption")?"표 설명":"표");
  return where.join(" · ");
}
