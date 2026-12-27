import {useMemo, useState} from "react";
import type {Statistics, StatisticsPreview, StatisticsTable} from "./chatTypes";
import {Icon} from "./ui";

// Only a citation lookup returns the full row set. Do not cache it in turns or selections.
export type ConnectorEvidence = {url?:string; statistics?:Statistics};
const pageSize = 25;

function csvCell(value:string) {
  // Neutralize spreadsheet formulas in both labels and values, preserving signed numbers.
  const unsafe=/^\s*[=+\-@＝＋－＠]/u.test(value) && !/^[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?$/.test(value);
  return '"'+(unsafe?"'":"")+value.replaceAll('"','""')+'"';
}

function csv(data:Statistics) {
  const lines=[data.columns,...data.rows].map(row=>row.map(csvCell).join(",")+"\r\n");
  return new Blob(["\ufeff",...lines],{type:"text/csv;charset=utf-8"});
}

// Format summary values as text to preserve decimal precision. Raw rows and the
// exact model excerpt remain unchanged. The first column is an identifier or date.
function readable(cell:string) {
  return cell.replace(/(^|=)([+-]?)([0-9]{4,})(?=\.|$)/, (_,prefix,sign,digits:string)=>
    prefix+sign+digits.replace(/\B(?=(\d{3})+(?!\d))/g,","));
}

function Grid({label,columns,rows,summary=false}:StatisticsTable & {label:string; summary?:boolean}) {
  return <div className="statistics-grid" tabIndex={0}>
    <table aria-label={label}>
      <thead><tr>{columns.map((name,i)=><th scope="col" key={i}>{name}</th>)}</tr></thead>
      <tbody>{rows.map((row,i)=>
        <tr key={i}>{row.map((value,j)=><td key={j}>{summary && j>0 ? readable(value) : value}</td>)}</tr>)}</tbody>
    </table>
  </div>;
}

export function StatisticsSummary({data,body,collapsed=false}:{data?:StatisticsPreview; body?:string; collapsed?:boolean}) {
  const plain=body ? <div className="connector-text" tabIndex={0}>{body}</div> : null;
  if (!data?.tables?.length) return plain;
  const table=<div className="statistics-preview">
    <div>{data.caption}</div>
    {data.tables.map((table,i)=><div key={i}>
      <strong>{table.label}</strong>
      <Grid {...table} summary/>
    </div>)}
    {plain && <details>
      <summary>집계표를 텍스트로 보기</summary>
      {plain}
    </details>}
  </div>;
  return collapsed ? <details className="statistics-full">
    <summary>전체 집계표 보기</summary>
    {table}
  </details> : table;
}

export function StatisticsEvidence({data,save}:{data:Statistics; save:(blob:Blob,name:string)=>void}) {
  const [query,setQuery] = useState("");
  const [page,setPage] = useState(0);
  const rows=useMemo(()=>{
    const terms=query.toLowerCase().trim().split(/\s+/).filter(Boolean);
    if (!terms.length) return data.rows;
    return data.rows.filter(row=>{
      const text=row.join(" ").toLowerCase();
      return terms.every(term=>text.includes(term));
    });
  },[query,data]);
  const start=page*pageSize;
  const end=Math.min(start+pageSize,rows.length);
  return <section className="statistics-evidence">
    <div className="statistics-heading">
      <div>
        <h3>집계 원자료</h3>
        <small>전체 {data.count.toLocaleString("ko-KR")}행 · 결측 {data.missing.toLocaleString("ko-KR")}행 · 조회 {data.pages}페이지</small>
      </div>
      <button type="button" className="secondary" onClick={()=>save(csv(data),"집계-원자료.csv")}>
        <Icon name="download" size={16}/>원자료 CSV 저장
      </button>
    </div>
    <input type="search" aria-label="집계 원자료 검색" placeholder="대상, 시점, 값 등을 띄어쓰기로 함께 검색"
      autoComplete="off" maxLength={160} value={query} onChange={e=>{setQuery(e.target.value);setPage(0);}}/>
    <div className="statistics-pages">
      <span role="status">{rows.length ?
        <>{rows.length.toLocaleString("ko-KR")}행 중 {start+1}–{end}행</> : "조건에 맞는 행이 없습니다."}</span>
      <button type="button" className="secondary" disabled={!page} onClick={()=>setPage(page-1)}>이전</button>
      <button type="button" className="secondary" disabled={end===rows.length} onClick={()=>setPage(page+1)}>다음</button>
    </div>
    {!!rows.length && <Grid key={page} label="집계 원자료" columns={data.columns} rows={rows.slice(start,end)}/>}
    <small>CSV에는 검색과 관계없이 집계에 사용한 모든 행이 포함됩니다.</small>
    <details>
      <summary>원자료 검증값</summary>
      <code>{data.digest}</code>
    </details>
  </section>;
}
