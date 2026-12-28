import {useRef,useState} from "react";
import {pluginRequest} from "./PluginService";
import {privateData,privacyWarning} from "./pluginDraft";

type Grid={rows:string[][];sheets:string[]};
type Props={account:string;run:string;read:boolean;args:Record<string,unknown>;blocked:boolean;
  live:()=>Promise<void>;done:(result:unknown)=>void;cancel:()=>void;signal:AbortSignal};

export function validSheet(read:boolean,args:Record<string,unknown>){
  const strings=(v:unknown,max:number)=>Array.isArray(v)&&v.length>0&&v.length<=40&&
    v.every(s=>typeof s==="string"&&s.length<=max);
  if(read)return strings(args.columns,80)&&new Set(args.columns as string[]).size===(args.columns as string[]).length;
  return Array.isArray(args.rows)&&args.rows.length>0&&args.rows.length<=2001&&
    args.rows.every(row=>strings(row,6000))&&JSON.stringify(args.rows).length<512*1024;
}

export function PluginSheet({account,run,read,args,live,done,cancel,signal,blocked}:Props){
  const [grid,setGrid]=useState<Grid>();
  const [sheet,pick]=useState(0);
  const [start,from]=useState(2),[end,to]=useState(0);
  const [mapping,map]=useState<number[]>([]);
  const [format,formatAs]=useState("xlsx");
  const [error,fail]=useState("");
  const [busy,wait]=useState(false);
  const file=useRef<File|null>(null);
  const columns=read?args.columns as string[]:[];
  async function load(source:File|undefined,index:number){
    setGrid(undefined);fail("");
    if(!source){file.current=null;return;}
    file.current=source;
    if(source.size>2097152)return fail("2 MiB 이하의 파일을 선택하세요.");
    wait(true);
    try{
      const form=new FormData();
      form.append("action","sheet.read");form.append("run",run);form.append("file",source,"table");
      form.append("format",source.name.split(".").pop()?.toLowerCase()??"");
      form.append("index",String(index));
      const data=await pluginRequest<Grid>(account,form,signal);
      pick(index);setGrid(data);to(data.rows.length);
      const headers=data.rows[0].map(s=>s.trim());
      const match=columns.map(c=>headers.indexOf(c)===headers.lastIndexOf(c)?headers.indexOf(c):-1);
      from(match.some(i=>i>=0)?2:1);
      map(match);
    }catch(e){fail((e as Error).message);}
    finally{wait(false);}
  }
  const width=grid?.rows.reduce((w,r)=>Math.max(w,r.length),0)??0;
  const rows=read?(grid?.rows.slice(start-1,end).map(r=>mapping.map(i=>r[i]??""))??[]):args.rows as string[][];
  const invalid=read&&(!grid||!Number.isInteger(start)||!Number.isInteger(end)||start<1||end<start||
    end>grid.rows.length||mapping.every(i=>i<0));
  const sensitive=privateData(rows);
  async function submit(){
    if(blocked||busy||invalid||sensitive)return;
    wait(true);
    try{
      await live();
      if(read){done({rows});return;}
      const data=await pluginRequest<{base64:string}>(account,{action:"sheet.write",run,format,rows},signal);
      await live();
      const link=document.createElement("a");
      link.href=URL.createObjectURL(new Blob([Uint8Array.from(atob(data.base64),ch=>ch.charCodeAt(0))]));
      link.download="galpi-table."+format;
      link.click();setTimeout(()=>URL.revokeObjectURL(link.href),30000);
      done(true);
    }catch(e){fail((e as Error).message);wait(false);}
  }
  return <>
    {read?<><p>파일을 갈피 서버에서 임시로 읽습니다. 원본은 보관하지 않으며 아래에서 고른 값만 앱에 전달합니다. 민감한 자료는 미리 제거하세요.</p>
      <label className="sheet-file">표 파일 <input type="file" accept=".xlsx,.csv" disabled={busy}
        onChange={e=>void load(e.target.files?.[0],0)}/></label>
      {grid&&<div className="pl-stack sheet-fields">
        <label>시트 <select value={sheet} onChange={e=>void load(file.current!,Number(e.target.value))}>
          {grid.sheets.map((s,i)=><option key={i} value={i}>{s}</option>)}</select></label>
        <label>시작 행 <input type="number" min="1" max={grid.rows.length} value={start} onChange={e=>from(Number(e.target.value))}/></label>
        <label>끝 행 <input type="number" min={start} max={grid.rows.length} value={end} onChange={e=>to(Number(e.target.value))}/></label>
        {columns.map((c,j)=><label key={c}>{c} <select value={mapping[j]} onChange={e=>map(mapping.map((v,k)=>k===j?Number(e.target.value):v))}>
          <option value="-1">제외 (빈 값)</option>
          {Array.from({length:width},(_,i)=><option key={i} value={i}>{i+1}열 · {grid.rows[0][i]?.slice(0,50)}</option>)}
        </select></label>)}
      </div>}</>:<label>내보낼 형식 <select value={format} disabled={busy} onChange={e=>formatAs(e.target.value)}>
        <option value="xlsx">엑셀 XLSX</option><option value="csv">CSV (UTF-8)</option></select></label>}
    {rows.length>0&&<><p>{rows.length}행 · {read?"앱에 전달할 값":"파일에 기록할 값"}을 확인하세요.</p>
      <pre style={{maxHeight:200,overflow:"auto"}}>{read&&columns.join(" │ ")+"\n"}{rows.map(r=>r.join(" │ ")).join("\n")}</pre></>}
    {(error||sensitive)&&<p role="alert">{error||privacyWarning}</p>}
    <div className="plugin-actions"><button className="secondary" onClick={cancel}>취소</button>
      <button className="primary" disabled={busy||blocked||invalid||sensitive} onClick={()=>void submit()}>
        {busy?"처리 중…":read?"선택한 값 전달":"파일 내려받기"}</button></div>
  </>;
}
