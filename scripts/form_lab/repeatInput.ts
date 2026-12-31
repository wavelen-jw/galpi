// A reversible subset of the existing tableRows format. Never translate or truncate
// a free-form manuscript, a different header or a table with extra columns.
export function encodeRows(headers:string[],rows:string[][]){
  return [headers,headers.map(()=>"---"),...rows].map(row=>"| "+row.join(" | ")+" |").join("\n");
}

export function readRows(headers:string[],source:string):string[][]|undefined{
  if(!source)return [];
  const lines=source.split("\n");
  if(lines.length<3||lines.length>302)return;
  const rows:string[][]=[];
  for(const line of lines.slice(2)){
    if(!line.startsWith("| ")||!line.endsWith(" |"))return;
    const cells=line.slice(2,-2).split(" | ");
    if(cells.length!==headers.length||cells.some(v=>/[|\\\r]|<br\s*\/?>/i.test(v)))return;
    rows.push(cells);
  }
  return encodeRows(headers,rows)===source?rows:undefined;
}
