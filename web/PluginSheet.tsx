import {useEffect,useMemo,useRef,useState} from "react";
import {pluginRequest} from "./PluginService";
import {privateData,privacyWarning} from "./pluginDraft";

import {readLocalSheet,type Grid} from "./localSheet";
type Props={account:string;run:string;read:boolean;args:Record<string,unknown>;blocked:boolean;
  live:()=>Promise<void>;done:(result:unknown)=>void;cancel:()=>void;signal:AbortSignal};

export function validSheet(read:boolean,args:Record<string,unknown>){
  const strings=(v:unknown,max:number)=>Array.isArray(v)&&v.length>0&&v.length<=40&&
    v.every(s=>typeof s==="string"&&s.length<=max);
  if(read)return strings(args.columns,80)&&new Set(args.columns as string[]).size===(args.columns as string[]).length;
  if(args.types!==undefined&&(!Array.isArray(args.types)||args.types.length>40||
    !args.types.every(t=>t==="date"||t==="number"||t==="text")))return false;
  return Array.isArray(args.rows)&&args.rows.length>0&&args.rows.length<=2001&&
    args.rows.every(row=>strings(row,6000))&&new TextEncoder().encode(JSON.stringify(args)).length<512*1024;
}

export function PluginSheet({account,run,read,args,live,done,cancel,signal,blocked}:Props){
  const [policy,setPolicy]=useState<string>();
  const [accept,ack]=useState(false);
  async function checkPolicy(){
    const data=await pluginRequest<{sheet:string}>(account,{action:"authorize",method:"sheet.read",run,policy:true},signal);
    if(!["basic","warn","block"].includes(data.sheet))throw Error("기관의 표 반입 정책을 확인할 수 없습니다.");
    return data.sheet;
  }
  useEffect(()=>{
    if(!read)return;
    pluginRequest<{sheet:string}>(account,{action:"authorize",method:"sheet.read",run,policy:true},signal)
      .then(data=>setPolicy(data.sheet)).catch(()=>fail("기관의 표 반입 정책을 확인할 수 없습니다."));
  },[account,run,read,signal]);
  const [grid,setGrid]=useState<Grid>();
  const [sheet,pick]=useState(0);
  const [start,from]=useState(2),[end,to]=useState(0);
  const [mapping,map]=useState<number[]>([]);
  const [format,formatAs]=useState("xlsx");
  const [error,fail]=useState("");
  const [busy,wait]=useState(false);
  const [saved,remember]=useState(false);
  const [key,identify]=useState("");
  const [headers,label]=useState<string[]>([]);
  const [skip,skipTotals]=useState(false);
  const file=useRef<File|null>(null);
  const columns=read?args.columns as string[]:[];
  async function load(source:File|undefined,index:number){
    setGrid(undefined);fail("");ack(false);skipTotals(false);map([]);
    if(!source){file.current=null;return;}
    file.current=source;
    if(source.size>2097152)return fail("2 MiB 이하의 파일을 선택하세요.");
    wait(true);
    try{
      const data=await readLocalSheet(source,index);
      if(!data.rows.some(row=>row.some(Boolean))){
        setGrid(data);pick(index);fail("빈 시트입니다. 다른 시트를 선택하세요.");return;
      }
      const clean=(v:string)=>v.replace(/\s/g,"").replace(/[(（](원|건|%)[）)]$/,"");
      const width=data.rows.reduce((w,r)=>Math.max(w,r.length),0);
      const labels=Array.from({length:width},(_,i)=>data.rows.slice(0,12).map(r=>r[i]?.trim()).filter(Boolean)[0]??"");
      const match=columns.map(()=>-1);
      let header=0,best=0;
      for(const [n,r] of data.rows.slice(0,12).entries()){
        const score=columns.filter(c=>r.some(v=>clean(v)===clean(c))).length;
        if(score>best){best=score;header=n;}
      }
      if(best){
        for(let n=0;n<=Math.min(header+1,11,data.rows.length-1);n++){
          const r=data.rows[n].map(clean);
          if(n>header&&(!r.some(v=>columns.some(c=>clean(c)===v))||r.some(v=>/^[-+]?\d/.test(v))))break;
          for(const [j,column] of columns.entries()){
            const i=r.indexOf(clean(column));
            if(i>=0&&i===r.lastIndexOf(clean(column))){match[j]=i;labels[i]=data.rows[n][i];}
          }
          if(n>header)header=n;
        }
      }
      if(best)for(let j=0;j<width;j++){
        labels[j]=data.rows.slice(0,header+1).map(r=>r[j]?.trim()).filter(Boolean).join(" / ");
      }
      const startRow=best?header+2:1;
      const fingerprint=JSON.stringify([account,columns,width,data.rows.slice(0,startRow-1)]);
      let id="";
      if(best&&crypto.subtle){
        const hash=await crypto.subtle.digest("SHA-256",new TextEncoder().encode(fingerprint));
        id="galpi:columns:"+Array.from(new Uint8Array(hash)).join("-");
      }
      let prior;
      try{prior=id&&JSON.parse(sessionStorage.getItem(id)??"null");}catch{/* optional */}
      const reuse=Array.isArray(prior)&&prior.length===match.length&&prior.every(i=>Number.isInteger(i)&&i>=-1&&i<width);
      identify(id);remember(reuse);label(labels);
      pick(index);setGrid(data);to(data.rows.length);from(startRow);
      map(reuse?prior:match);
    }catch(e){
      fail(e instanceof Error&&/[가-힣]/.test(e.message)?e.message:"파일을 읽을 수 없습니다. XLSX 또는 CSV 사본을 확인하세요.");
    }
    finally{wait(false);}
  }
  const width=grid?.rows.reduce((w,r)=>Math.max(w,r.length),0)??0;
  const {rows,risks,totals}=useMemo(()=>{
    const rows:string[][]=[],risks=new Map<number,number>();
    let totals=0;
    for(const [index,r] of (grid?.rows??[]).entries()){
      if(index+1<start||index+1>end||!r.some(Boolean))continue;
      const values=mapping.map(i=>r[i]??"");
      if(/^(계|합계|소계|총계)$/.test(values[0]?.trim())){
        totals++;if(skip)continue;
      }
      r.forEach((v,i)=>{if(!risks.has(i)&&privateData(v))risks.set(i,index+1);});
      rows.push(values);
    }
    return {rows:read?rows:args.rows as string[][],risks,totals};
  },[grid,start,end,mapping,skip,read,args]);
  const invalid=read&&(!grid||!Number.isInteger(start)||!Number.isInteger(end)||start<1||end<start||
    end>grid.rows.length||mapping.every(i=>i<0)||!rows.length);
  const sensitive=privateData(rows);
  const personal=mapping.filter(i=>i>=0&&/(성명|사번|직원번호|개인주소|자택주소|생년월일|성별|이름|인사번호|주소)/.test(headers[i]?.replace(/\s/g,"")));
  const restricted=read&&personal.length>0&&policy!=="basic";
  async function submit(){
    if(blocked||busy||invalid||sensitive)return;
    wait(true);
    try{
      await live();
      if(read){
        const current=await checkPolicy();
        if(current!==policy){setPolicy(current);ack(false);throw Error("기관 정책이 변경됐습니다. 다시 확인하세요.");}
        if(restricted&&(current==="block"||!accept))throw Error("기관 정책을 확인하세요.");
        try{if(key){if(saved)sessionStorage.setItem(key,JSON.stringify(mapping));else sessionStorage.removeItem(key);}}catch{/* optional */}
        done({rows});return;
      }
      const data=await pluginRequest<{base64:string}>(account,{action:"sheet.write",run,format,rows,types:args.types},signal);
      await live();
      const link=document.createElement("a");
      link.href=URL.createObjectURL(new Blob([Uint8Array.from(atob(data.base64),ch=>ch.charCodeAt(0))]));
      link.download="galpi-table."+format;
      link.click();setTimeout(()=>URL.revokeObjectURL(link.href),30000);
      done(true);
    }catch(e){fail((e as Error).message);wait(false);}
  }
  return <>
    {read?<><p>브라우저에서만 파일을 읽고 확인한 값만 앱에 전달합니다. 민감한 자료는 미리 제거하세요.</p>
      <label className="sheet-file">표 파일 <input type="file" aria-label="표 파일" accept=".xlsx,.csv" disabled={busy}
        onChange={e=>void load(e.target.files?.[0],0)}/></label>
      {grid&&<div className="pl-stack sheet-fields">
        <label>시트 <select value={sheet} onChange={e=>void load(file.current!,Number(e.target.value))}>
          {grid.sheets.map((s,i)=><option key={i} value={i}>{s}</option>)}</select></label>
        <label>시작 행 <input type="number" min="1" max={grid.rows.length} value={start} onChange={e=>{ack(false);from(Number(e.target.value));}}/></label>
        <label>끝 행 <input type="number" min={start} max={grid.rows.length} value={end} onChange={e=>{ack(false);to(Number(e.target.value));}}/></label>
        {restricted&&<div role="alert">기관 점검 대상 열 · {personal.map(i=>i+1).join(", ")}
          {policy==="block"?" · 전달 차단":<label><input type="checkbox" checked={accept} onChange={e=>ack(e.target.checked)}/> 반입 가능한 자료임을 확인했습니다.</label>}
          <button className="secondary" onClick={()=>{ack(false);map(mapping.map(i=>personal.includes(i)?-1:i));}}>점검 열 제외</button></div>}
        {key&&<label><input type="checkbox" checked={saved} onChange={e=>remember(e.target.checked)}/> 이 탭에서 같은 머리글의 열 선택 기억</label>}
        {totals>0&&<label><input type="checkbox" checked={skip} onChange={e=>{ack(false);skipTotals(e.target.checked);}}/> 합계·소계 {totals}행 제외</label>}
        {risks.size>0&&<div role="alert">개인정보 의심 위치 · {Array.from(risks,([i,n])=>n+"행 "+(i+1)+"열").join(", ")}
          {sensitive&&<button className="secondary" onClick={()=>map(mapping.map(i=>risks.has(i)?-1:i))}>의심 열 제외</button>}</div>}
        {columns.map((c,j)=><label key={c}>{c} <select value={mapping[j]} onChange={e=>{ack(false);map(mapping.map((v,k)=>k===j?Number(e.target.value):v));}}>
          <option value="-1">제외 (빈 값)</option>
          {Array.from({length:width},(_,i)=><option key={i} value={i}>{i+1}열 · {privateData(headers[i])?"[가림]":headers[i]?.slice(0,50)}</option>)}
        </select></label>)}
      </div>}</>:<label>내보낼 형식 <select value={format} disabled={busy} onChange={e=>formatAs(e.target.value)}>
        <option value="xlsx">엑셀 XLSX</option><option value="csv">CSV (UTF-8)</option></select></label>}
    {rows.length>0&&<><p>{rows.length}행 · {read?"앱에 전달할 값":"파일에 기록할 값"}을 확인하세요.</p>
      <pre style={{maxHeight:200,overflow:"auto"}}>{read&&columns.join(" │ ")+"\n"}{rows.map(r=>r.map(v=>privateData(v)?"[가림]":v).join(" │ ")).join("\n")}</pre></>}
    {(error||(sensitive&&!risks.size))&&<p role="alert">{error||privacyWarning}</p>}
    <div className="plugin-actions"><button className="secondary" onClick={cancel}>취소</button>
      <button className="primary" disabled={busy||blocked||invalid||sensitive||(read&&!policy)||(restricted&&(policy==="block"||!accept))} onClick={()=>void submit()}>
        {busy?"처리 중…":read?"선택한 값 전달":"파일 내려받기"}</button></div>
  </>;
}
