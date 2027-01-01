import {ToolMark} from "./ToolMark";
import {useCallback, useEffect, useRef, useState, type ReactNode} from "react";
import type {StatisticsPreview} from "./chatTypes";
import {StatisticsSummary} from "./StatisticsEvidence";
import {KosisNotice} from "./AutoSources";
import {Icon, Modal, useAction} from "./ui";
import "./connectorSources.css";

type Binding = {id:string; revision:number};
type Input = {name:string; label:string; type:"string"|"number"|"integer"|"date"|"boolean"|"object"|"array";structure?:unknown; required:boolean;
  default?:string|number|boolean; choices?:(string|number|boolean)[]};
type Values = Record<string,string>;
type Group = "series" | "period";
type Source = Binding & {personal?:boolean; oauth?:string; credentialExpires?:number; authLabel?:string; name:string; description:string; host:string; kind:string; can_read:boolean; fixed:boolean;
  clovanote?:boolean; guidance?:boolean; lawTools?:boolean; kosisDataId?:string; cursorInput?:string; inputs?:Input[]; read_inputs?:Input[]; read_host?:string; statistics?:{inputs:Input[]}};
type Passage = {token:string; selection_id:string; expires:number; title:string; body:string; version:string; url?:string; updated:number;
  can_read:boolean; can_analyze?:boolean; analysis_columns?:string[]; analysis_groups?:string[]; statistics?:StatisticsPreview};
export type ConnectorPick = Binding & Passage & {name:string; host:string; original?:boolean; guidance?:boolean};

function selectionTitle(item:ConnectorPick) {
  const kind=item.original?(item.guidance?"이용 안내 · ":"원문 · "):item.can_read?"검색 결과 · ":"";
  return kind+item.name+" · "+item.title;
}
type Props = {automaticControls?:ReactNode;features?:string[];uploadOriginal?:(file:File)=>void;openLibrary?:()=>void;recipient?:string;onlyId?:string; account:string; model:string; workspace:string; close:()=>void} & (
  {pick:(p:ConnectorPick)=>void; selection?:never; change?:never; review?:never; question?:never} |
  {pick?:never; selection:ConnectorPick[]; change:(p:ConnectorPick[])=>void; review?:string; question:string}
);
const maxPicks = 20;
const fileFields:Input[] = [
  {name:"filter_column", label:"필터 열", type:"string", required:false},
  {name:"filter_value", label:"필터 값", type:"string", required:false},
  {name:"group_by", label:"그룹 열", type:"string", required:false},
  {name:"numeric_column", label:"수치 열", type:"string", required:false},
];
const fileNotice = "파일 분석 시 포털에는 선택한 자료의 식별 정보만 보냅니다. 온AI가 파일을 임시로 내려받아 분석 조건을 적용하며, 첨부하면 집계 결과만 전달됩니다.";
type FileAnalysis = {action:"analyze_file";token:string;values:Values};
const lawDates:Input[] = [
  {name:"article", label:"비교할 조문", type:"string", required:false},
  {name:"from_date", label:"이전 기준일", type:"date", required:false},
  {name:"to_date", label:"이후 기준일", type:"date", required:false},
];
const noteFileHelp = "첨부 가능한 녹취록은 화자와 시각을 포함해 TXT·MD·DOCX 파일로 저장한 뒤 대화에 직접 첨부할 수 있습니다.";
type Request = (Binding & {action:"credential"|"disconnect"})|{action:"list";tokens?:string[];question?:string} | (Binding & (
  {action:"aggregate";values:Values;group:Group}|FileAnalysis|{action:"consult_law";token:string;values:Values}|
  {action:"search";query:string;cursor?:string}|{action:"search";values:Values}|{action:"read";token:string;values?:Values}|
  {action:"select";token:string}));

function fieldValue(field:Input, initial?:Values) {
  const fallback=String(field.default??"");
  if (!initial || !Object.hasOwn(initial,field.name)) return fallback;
  const value=initial[field.name];
  if (field.choices?.length && !field.choices.some(choice=>String(choice)===value)) return fallback;
  if (field.type==="boolean" && value!=="true" && value!=="false") return fallback;
  if (field.type==="integer" && !/^-?\d+$/.test(value)) return fallback;
  if (field.type==="number" && !Number.isFinite(Number(value))) return fallback;
  if (field.type==="date" && !/^\d{4}-\d{2}-\d{2}$/.test(value)) return fallback;
  return value;
}

function choiceText(value:string|boolean|number) {
  return typeof value==="boolean" ? (value?"예":"아니요") : String(value);
}

function Conditions({fields,initial,busy,read=false,aggregate=false,analyze=false,focus=false,changed,submit,submitLabel}:{
  submitLabel?:string;
  fields:Input[]; initial?:Values; busy:boolean; read?:boolean; aggregate?:boolean; analyze?:boolean; focus?:boolean;
  changed:()=>void; submit:(values:Values,group:Group)=>void;
}) {
  return <form className="connector-conditions" autoComplete="off" onChange={changed} onSubmit={e=>{
    e.preventDefault();
    if (busy) return;
    const data=new FormData(e.currentTarget);
    // Only declared inputs travel with this request. The server supplies the result identifier.
    submit(Object.fromEntries(fields.flatMap((field,i)=>{
      const value=String(data.get("condition-"+i)??"").trim();
      return value?[[field.name,value]]:[];
    })),data.get("group")==="period" ? "period" : "series");
  }}>
    {fields.map((field,i)=>{
      const label=field.label||field.name;
      const props={name:"condition-"+i, "aria-label":label, defaultValue:fieldValue(field,initial),
        required:field.required, disabled:busy, autoFocus:focus && i===0};
      const choices=field.choices?.length ? field.choices : field.type==="boolean" ? [true,false] : undefined;
      const numeric=field.type==="number" || field.type==="integer";
      const fallback=field.default!=null ? "기본값 "+choiceText(field.default) : "";
      return <label key={field.name} className="connector-label">
        <span>{label} <small>{field.required?"필수":"선택"}</small></span>
        {field.structure!==undefined?<><small>JSON 구조 · required는 필수 항목</small>
          <code style={{overflowWrap:"anywhere"}}>{JSON.stringify(field.structure)}</code>
          <textarea {...props} maxLength={4096} rows={3} placeholder={field.type==="array"?"[ ]":"{ }"}/></>:choices ? <select {...props}>
          <option value="">{fallback || (field.required?"선택하세요":"지정 안 함")}</option>
          {choices.map(value=><option key={String(value)} value={String(value)}>{choiceText(value)}</option>)}
        </select> : <input {...props} type={numeric?"number":field.type==="date"?"date":"text"}
          step={numeric?(field.type==="integer"?1:"any"):undefined}
          pattern={field.type==="string" && field.required ? ".*\\S.*" : undefined}
          placeholder={fallback || (numeric?(field.type==="integer"?"정수 입력":"숫자 입력"):"")}
          maxLength={field.type==="string"?(analyze?80:500):undefined}/>}
      </label>;
    })}
    {aggregate && <label className="connector-label">집계 기준
      <select name="group" aria-label="집계 기준" disabled={busy}>
        <option value="series">대상별 추이</option>
        <option value="period">시점별 합계·평균</option>
      </select>
    </label>}
    <button type="submit" className="primary" disabled={busy}>
      <Icon name={read?"book":aggregate||analyze?"report":"search"} size={17}/>
      {submitLabel?(busy?"조회 중":submitLabel):analyze?(busy?"분석 중":"다시 분석"):read?(busy?"조회 중":"원문 조회"):aggregate?(busy?"집계 중":"집계 실행"):(busy?"검색 중":"검색")}
    </button>
  </form>;
}

export function sourceUrl(raw?:string) {
  if (!raw) return;
  try {
    const url = new URL(raw);
    if (url.protocol==="https:" && !url.username && !url.password) return url;
  } catch { /* Keep the registered host visible even without a public link. */ }
}

function Provenance({host, row, compact}:{host:string; row:Passage;compact?:boolean}) {
  const link = sourceUrl(row.url);
  return <div className="connector-meta">
    {link ? <a href={link.href} target="_blank" rel="noopener noreferrer" title={link.href}>
      출처 {link.host} <Icon name="external" size={14}/>
    </a> : <span>출처 {host}</span>}
    {row.version && <span title={compact?row.version:undefined}>버전 {compact?row.version.slice(0,12):row.version}</span>}
    {row.updated>0 && <span>갱신 {new Date(row.updated*1000).toLocaleDateString("ko-KR",{timeZone:"Asia/Seoul"})}</span>}
  </div>;
}

export function ConnectorPicks({items,blocked,review,remove}:{
  items:ConnectorPick[]; blocked:boolean; review:(token:string)=>void; remove:(token:string)=>void;
}) {
  return <div className="source-picks" role="group" aria-label="선택한 자료원">
    <button type="button" className="source-total" disabled={blocked} onClick={()=>review("")}>
      <Icon name="clip" size={15}/>자료 {items.length}건
    </button>
    <div className="source-chips">
      {items.map(item=>{
        const title=selectionTitle(item);
        return <div className="source-chip" key={item.token}>
          <button type="button" title={title+" · 버전 "+item.version} disabled={blocked}
            aria-label={title+" 확인"} onClick={()=>review(item.token)}>
            <span>{title}</span>
          </button>
          <button type="button" aria-label={title+" 첨부 해제"} disabled={blocked} onClick={()=>remove(item.token)}>
            <Icon name="cross" size={14}/>
          </button>
        </div>;
      })}
    </div>
  </div>;
}

// Switching account, model or workspace discards the old results and cancels their request.
export function ConnectorSources(props:Props) {
  return <SourceDialog key={JSON.stringify([props.account,props.model,props.workspace,props.onlyId])} {...props}/>;
}

function SourceDialog({automaticControls,features,uploadOriginal,openLibrary,account, model, workspace, close, pick, recipient, onlyId, selection=[], change, review, question=""}:Props) {
  const [inspecting,inspect] = useState(review!==undefined);
  const [preview,setPreview] = useState<{question:string; bodies:Record<string,string>}>();
  const [invalid, setInvalid] = useState(new Set<string>());
  const [at,setAt] = useState(()=>Date.now()/1000);
  const [sources, setSources] = useState<Source[]>([]);
  const [offline, setOffline] = useState(false);
  const [selected, select] = useState("");
  const [aggregateMode,setAggregateMode] = useState(false);
  const [query, setQuery] = useState("");
  const [binary,setBinary]=useState<{ext:string;base64:string;token:string}>();
  const [nextCursor,setCursor]=useState("");
  const [previous,setPrevious]=useState<Values[]>([]);
  const [conditions, setConditions] = useState<Values>({});
  const [results, show] = useState<Passage[]>();
  const [reading, confirmRead] = useState<Passage>();
  const [detail, open] = useState<Passage>();
  const [analysis,setAnalysis] = useState<FileAnalysis>();
  const [busy, setBusy] = useState<Request|undefined>({action:"list"});
  const [error, warn] = useState("");
  const alert = useRef<HTMLDivElement|null>(null);
  const count = useRef<HTMLDivElement|null>(null);
  const active = useRef<AbortController|null>(null);
  const opener = useRef<HTMLButtonElement|null>(null);
  const source = sources.find(s=>s.id===selected);
  const kosisTarget = source?.kosisDataId && sources.find(s=>s.id===source.kosisDataId && s.statistics);
  const aggregate = aggregateMode && source?.statistics;
  const fields = aggregate ? aggregate.inputs : source?.cursorInput?
    source.inputs?.filter(f=>f.name!==source.cursorInput):source?.inputs;
  const signedIn=!!source?.personal && (source.credentialExpires??0)>at;
  const optional = source?.kind==="worldbank" || source?.kind==="get";
  const cursorInput = source?.clovanote ? "cursor" : source?.cursorInput;

  const send = useCallback(async (request:Request,secret?:string):Promise<Passage[]|undefined>=>{
    active.current?.abort();
    const controller = new AbortController();
    active.current = controller;
    if(request.action==="read"||request.action==="search"||request.action==="analyze_file"||request.action==="consult_law")setBinary(undefined);
    setBusy(request);
    warn("");
    const failed=(message:string)=>warn(source?.clovanote && ["search","read","select"].includes(request.action)
      ? message+" "+noteFileHelp : message);
    try {
      const response = await fetch("/work/connectors", {
        method:"POST", cache:"no-store", redirect:"error", signal:controller.signal,
        headers:{"X-Galpi-Workspace":account,"Content-Type":"application/json"},
        body:JSON.stringify({model,workspace,...request,secret}),
      });
      const data = await response.json();
      if (controller.signal.aborted) return;
      if (!response.ok) {
        const message=typeof data.error==="string" && data.error || "자료원 접근 권한과 연결 상태를 확인해 주세요.";
        if ([401,403,404,409,410].includes(response.status)) {
          setOffline(false);
          setSources([]); select(""); show(undefined); open(undefined); setQuery(""); setConditions({}); confirmRead(undefined);
          warn(message);
        } else failed(message);
      } else if (request.action==="credential" || request.action==="disconnect") {
        setSources(list=>list.map(s=>s.id===request.id?{...s,credentialExpires:data.credentialExpires}:s));
        show(undefined); open(undefined); confirmRead(undefined);
        setInvalid(old=>new Set([...old,...selection.filter(p=>p.id===request.id).map(p=>p.token)]));
      } else if (request.action==="list") {
        // Recheck the actual tokens, including expiry, workspace and model grants,
        // before showing the locally held content of a previous selection.
        setInvalid(new Set(request.tokens?.filter(t=>!data.valid?.includes(t))));
        setPreview(request.question && data.previews ? {question:request.question,bodies:data.previews} : undefined);
        const visible:Source[] = data.items.filter((s:Source)=>{
          if (s.clovanote && (recipient!==undefined || !s.personal || !s.oauth)) return false;
          return !onlyId || (features?.includes(s.id)??(s.id===onlyId));
        });
        setOffline(data.offline===true && (!onlyId || !visible.length));
        if (source && !visible.some(item=>item.id===source.id && item.revision===source.revision)) {
          select(""); show(undefined); open(undefined); setQuery(""); setConditions({}); confirmRead(undefined);
        }
        setSources(visible);
        if (onlyId) {
          const initial=visible.find(item=>item.id===onlyId);
          const previous=visible.find(item=>item.id===source?.id);
          select(previous?.id??initial?.id??"");
          if (!initial && !data.offline) warn("선택한 자료원을 이용할 수 없습니다. 허용 모델과 이용 권한을 확인하세요.");
        }
      }
      else if (request.action==="search" || request.action==="aggregate"){
        show(data.records);
        setCursor(data.nextCursor??"");
        return data.records;
      }
      else if (request.action==="select") {
        if (data.records?.length===1 && data.records[0]?.token) return data.records;
        failed("녹취록을 선택할 수 없습니다. 다시 조회하세요.");
      }
      else if (data.records.length) {
        confirmRead(undefined);
        setAnalysis(request.action==="analyze_file"?request:undefined);
        open(data.records[0]);
        setBinary(request.action==="read" && data.file?{...data.file,token:data.records[0].token}:undefined);
      }
      else if (request.action==="analyze_file") failed("분석할 수 있는 공개 파일이 없습니다. 이용 안내를 확인해 주세요.");
      else if (request.action==="consult_law") failed("조건에 맞는 조문이나 시행본을 찾을 수 없습니다.");
      else failed("선택한 자료의 원문을 찾을 수 없습니다. 다시 검색해 주세요.");
    } catch {
      if (!controller.signal.aborted) failed("자료원을 불러오지 못했습니다. 잠시 후 다시 시도해 주세요.");
    } finally {
      if (!controller.signal.aborted) {
        setAt(Date.now()/1000);
        setBusy(undefined);
      }
    }
  }, [account,model,workspace,onlyId,features,source,selection,recipient]);

  // A list refresh can revalidate grants, but the portal never gets the question.
  const refresh = useAction((reviewing=inspecting)=>{
    const tokens=selection.length ? selection.map(p=>p.token) : undefined;
    const include=reviewing && selection.some(p=>p.statistics && p.expires>Date.now()/1000 && !invalid.has(p.token))
      && question.trim() && Array.from(question).length<=12000;
    return send({action:"list",tokens,question:include?question:undefined});
  });
  useEffect(()=>{
    void refresh();
    return ()=>active.current?.abort();
  }, [refresh]);
  useEffect(()=>{
    if(!source?.oauth) return;
    const channel=new BroadcastChannel("galpi-source-login");
    channel.onmessage=()=>{show(undefined);open(undefined);void refresh();};
    return ()=>channel.close();
  },[source?.oauth,refresh]);

  async function downloadText(row:Passage,attach=false){
    if(busy||!source||expired(row))return;
    const controller=new AbortController();
    active.current=controller;
    setBusy({action:"list"});
    try{
      const response=await fetch("/work/connectors",{method:"POST",cache:"no-store",credentials:"same-origin",
        redirect:"error",signal:controller.signal,headers:{"X-Galpi-Workspace":account,"Content-Type":"application/json"},
        body:JSON.stringify({action:"list",model,workspace,tokens:[row.token]})});
      const data=await response.json();
      if(!response.ok||!data.valid?.includes(row.token))throw Error();
      if(controller.signal.aborted)return;
      const link=document.createElement("a");
      if(binary?.token===row.token){
        const bytes=Uint8Array.from(atob(binary.base64),s=>s.charCodeAt(0));
        const file=new File([bytes],"galpi-"+row.version+"."+binary.ext,{type:binary.ext==="pdf"?"application/pdf":"application/hwp+zip"});
        if(attach){uploadOriginal?.(file);return;}
        link.href=URL.createObjectURL(file);link.download=file.name;
        link.click();setTimeout(()=>URL.revokeObjectURL(link.href),30000);return;
      }
      const text=[source.name,row.title,row.url,row.version&&"버전 "+row.version,"",row.body].join("\n");
      link.href=URL.createObjectURL(new Blob([text],{type:"text/plain;charset=utf-8"}));
      link.download="galpi-source.txt";
      link.click();setTimeout(()=>URL.revokeObjectURL(link.href),30000);
    }catch{
      if(!controller.signal.aborted){warn("원문 접근 권한을 확인할 수 없습니다. 다시 조회하세요.");open(undefined);}
    }finally{
      if(!controller.signal.aborted){setBusy(undefined);active.current=null;}
    }
  }

  async function authorize(item:Source){
    const popup=window.open("","_blank","popup,width=540,height=720");
    if(!popup){warn("기관 로그인 창을 열 수 있도록 팝업을 허용해 주세요.");return;}
    popup.opener=null;
    try {
      const response=await fetch("/work/connectors",{method:"POST",cache:"no-store",redirect:"error",
        headers:{"X-Galpi-Workspace":account,"Content-Type":"application/json"},
        body:JSON.stringify({action:"authorize",model,workspace,id:item.id,revision:item.revision})});
      const result=await response.json();
      if(!response.ok || !result.authorize) throw Error();
      popup.location.replace(result.authorize);
      warn("");
    } catch {
      popup.close();
      warn("기관 인증을 시작하지 못했습니다. 연결 상태와 권한을 확인하세요.");
    }
  }
  const rows = [...selection,...(results??[]),detail];
  const expires = Math.min(signedIn?source!.credentialExpires!:Infinity,
    ...rows.map(p=>p?.expires??0).filter(seconds=>seconds>at));
  useEffect(()=>{
    if (!Number.isFinite(expires)) return;
    const timer=window.setTimeout(()=>setAt(Date.now()/1000),Math.max(0,expires*1000-Date.now())+10);
    return ()=>clearTimeout(timer);
  },[expires]);

  useEffect(()=>{ if (error) alert.current?.focus(); }, [error]);
  useEffect(()=>{
    if (results && fields) count.current?.scrollIntoView({block:results[0]?.statistics?"start":"nearest"});
  }, [results,fields]);

  function choose(id:string,initial:Values={}) {
    active.current?.abort();
    setAggregateMode(false);
    setPrevious([]);setBinary(undefined);select(id); setBusy(undefined); setQuery(""); setConditions(initial); show(undefined); warn("");
  }

  function tableAction(row:Passage) {
    if (!kosisTarget || expired(row)) return null;
    const code=/^https:\/\/kosis\.kr\/statHtml\/statHtml\.do\?orgId=([0-9]{1,12})&tblId=([A-Za-z0-9_-]{1,100})$/.exec(row.url||"");
    if (!code) return null;
    return <button className="secondary" type="button" disabled={!!busy} title={kosisTarget.name}
      onClick={()=>choose(kosisTarget.id,{orgId:code[1],tblId:code[2]})}>통계값 조회 조건 채우기</button>;
  }

  function back() {
    setBinary(undefined);setAnalysis(undefined);confirmRead(undefined); open(undefined); warn("");
    requestAnimationFrame(()=>opener.current?.focus());
  }

  async function turnPage(forward:boolean) {
    if (!source || !cursorInput || busy) return;
    const values=forward?{...conditions,[cursorInput]:nextCursor}:previous.at(-1);
    if (!values) return;
    const binding={id:source.id,revision:source.revision};
    const success=await send(source.clovanote
      ? {...binding,action:"search",query:query.trim(),cursor:values[cursorInput]}
      : {...binding,action:"search",values});
    if (success) {
      setPrevious(forward?[...previous,conditions]:previous.slice(0,-1));
      setConditions(values);
    }
  }

  const expired = (item:Passage)=>invalid.has(item.token) || item.expires<=at;
  const fileSource = results?.find(row=>row.token===analysis?.token && row.can_analyze);
  const remove = (item:ConnectorPick)=>change?.(selection.filter(p=>p!==item));
  function attachButton(s:Source,row:Passage,original=false,analyzed=false) {
    if (s.clovanote && (!original || recipient!==undefined)) return null;
    const existing=selection.find(p=>p.id===s.id && (row.selection_id ? p.selection_id===row.selection_id : p.token===row.token));
    const chosen=existing && !expired(existing);
    const limit=!existing && selection.length>=maxPicks;
    if (!chosen && expired(row)) return <small role="status">만료된 자료입니다. 다시 검색하세요.</small>;
    const attach=async()=>{
      if (chosen) {remove(existing);return;}
      let record=row;
      if (s.clovanote) {
        const confirmed=(await send({action:"select",id:s.id,revision:s.revision,token:row.token}))?.[0];
        if (!confirmed) return;
        if (confirmed.token===row.token || confirmed.selection_id!==row.selection_id || confirmed.title!==row.title ||
            confirmed.body!==row.body || confirmed.version!==row.version || confirmed.updated!==row.updated) {
          open(undefined);
          warn("녹취록이 변경되었습니다. 다시 조회한 뒤 내용을 확인하세요.");
          return;
        }
        record=confirmed;
      }
      const item={...record,id:s.id, revision:s.revision, name:s.name, original, guidance:s.guidance,
        host:original && s.read_host || s.host, url:sourceUrl(record.url)?.href};
      if (pick) { pick(item); close(); return; }
      if (existing) change(selection.map(p=>p===existing ? item : p));
      else if (!limit) change([...selection,item]);
    };
    return <button type="button" className="connector-attach" disabled={!!busy || limit}
      aria-pressed={pick?undefined:!!chosen} onClick={attach}>
      <Icon name={chosen?"check":"clip"} size={16}/>
      {busy?.action==="select"?"선택 중":chosen?"선택 해제":existing?"다시 선택":s.clovanote?"이 녹취록 선택":pick?(recipient?"앱에 전달":"대화에 첨부"):analyzed?"파일 분석 선택":original?(s.guidance?"이용 안내 선택":"원문 선택"):row.can_read?"검색 결과 선택":"자료 선택"}
    </button>;
  }

  const notice = source?.clovanote ? <small className="connector-consent">
    {detail?"화자와 시각, 발언 내용을 확인하고 전송이 허용된 녹취록만 선택하세요. ":"녹취록을 미리 본 뒤 선택할 수 있습니다. "}
    녹취록은 이번 질문에만 첨부됩니다. 전송할 때 다시 확인하며, 선택은 최대 30분간 유효합니다.
  </small> : <small className="connector-consent">{
    results?.[0]?.statistics && (change
      ? "질문을 입력한 뒤 입력창에서 자료 이름을 누르면 모델에 전달할 집계 내용을 미리 볼 수 있습니다. "
      : "답변의 출처 원문에서 전체 행을 확인하고 저장할 수 있습니다. ")
  }{
    (detail ? analysis : results?.some(row=>row.can_analyze)) && fileNotice+" "
  }{
    !detail && results?.some(row=>row.can_read) && (source?.guidance ?
      "이용 안내에는 실제 데이터나 원문이 포함되지 않습니다. " : "검색 결과만 선택하면 표시된 내용만 전달됩니다. 전문이 필요하면 원문을 조회해 선택하세요. ")
  }{
    change && "다른 자료원을 검색해도 선택은 유지됩니다. "
  }조회 후 30분 동안 유효하며 이번 질문을 보낼 때 현재 모델에 전달됩니다.</small>;
  const issue = error && <div ref={alert} tabIndex={-1} role="alert">{error}</div>;
  const returnButton = <button type="button" autoFocus={!!detail} className="secondary" disabled={!!busy} onClick={back}>
    <Icon name="undo" size={16}/>검색 결과로
  </button>;
  return <Modal title={recipient?"자료원 검색 · "+recipient+"에 전달":"자료원 검색"} close={close} variant="connector-sources">
    <div className="panel-body" hidden={inspecting || !!detail || !!reading}>
      {automaticControls}
      {(offline || (error && !!sources.length)) && <div className="connector-actions">
        {offline && <small role="status">연결이 끊긴 외부 자료원은 복구 후 다시 조회할 수 있습니다.</small>}
        {!!sources.length && <button className="secondary" type="button" disabled={!!busy} onClick={()=>void refresh()}>
          <Icon name="refresh" size={16}/>목록 새로고침
        </button>}
      </div>}
      {!!sources.length && <>
        <label className="connector-label">{automaticControls?"직접 조회할 자료원":"자료원"}
          <span className="connector-choice">
            {source&&<ToolMark kind="connector" name={source.name}/>}
            <select disabled={!!onlyId&&sources.length<2} autoFocus={!onlyId} aria-label="자료원" value={selected} onChange={e=>choose(e.target.value)}>
              <option value="">검색할 자료원을 선택하세요</option>
              {sources.map(s=><option key={s.id} value={s.id}>{s.name}</option>)}
            </select>
          </span>
        </label>
        {!source && <p className="connector-description">자료원을 선택한 뒤 검색할 내용을 직접 입력하세요. 검색을 실행할 때만 조회 조건을 보냅니다.</p>}
        {source && <>
          <p className="connector-description">{source.description}</p>
          <KosisNotice host={source.host}/>
          {source.personal && (signedIn ? <div className="connector-actions">
            <span>{source.oauth?"기관 계정 연결 · 자동 갱신":"본인 인증값 사용"} · {new Date((source.credentialExpires??0)*1000).toLocaleTimeString("ko-KR")}까지</span>
            <button className="secondary" type="button" disabled={!!busy} onClick={()=>{
              if(window.confirm("이 자료원의 개인 인증을 해제할까요? 이전 조회 결과와 인용 원문 접근도 중단됩니다."))
                void send({action:"disconnect",id:source.id,revision:source.revision});
            }}>인증 해제</button>
          </div> : source.oauth ? <section key={source.id}>
            <p>{source.oauth} · {source.host}</p>
            <small>{source.clovanote?"본인 계정의 내 노트 읽기 권한(ainote.read)을 승인하세요.":"기관에서 동의한 범위만 조회합니다."} 인증은 최대 8시간 동안 갱신됩니다.</small>
            <div className="connector-actions">
              <button type="button" className="primary" disabled={!!busy} onClick={()=>void authorize(source)}>기관 계정으로 연결</button>
              <button type="button" className="secondary" disabled={!!busy} onClick={()=>void refresh()}>연결 확인</button>
            </div>
          </section> : <section key={source.id}>
            <p><b>{source.host}</b>{source.read_host && source.read_host!==source.host && <> · <b>{source.read_host}</b></>}에 사용할 본인의 {source.authLabel}을 입력하세요. 조회할 때 원천 서비스가 확인합니다.</p>
            <small>계정에 1시간 연결됩니다. 인증 만료·해제 시 이전 조회 자료를 다시 사용할 수 없습니다.</small>
            <form autoComplete="off" onSubmit={event=>{
              event.preventDefault();
              const field=event.currentTarget.querySelector("input")!;
              const value=field.value;
              field.value="";
              void send({action:"credential",id:source.id,revision:source.revision},value);
            }}>
              <input type="password" aria-label="개인 인증값" placeholder={source.authLabel}
                disabled={!!busy} autoComplete="new-password" maxLength={4096} required/>
              <button className="primary" disabled={!!busy}>인증값 연결</button>
            </form>
          </section>)}
          {(!source.personal || signedIn) && <>
          {source.statistics && <div role="group" aria-label="조회 방식" className="connector-modes">
            {[false,true].map(all=><button key={String(all)} type="button" disabled={!!busy}
              aria-pressed={aggregateMode===all} onClick={()=>{
                if (all===aggregateMode) return;
                setAggregateMode(all); show(undefined); warn("");
              }}>{all?"전체 집계":"개별 조회"}</button>)}
          </div>}
          <div className="connector-destination"><Icon name="shield" size={18}/>
            <span><b>{source.host}</b>{source.clovanote ? "에서 본인 계정의 내 노트만 조회합니다. 검색어를 입력하면 해당 기관에 검색어를 보냅니다." :
              aggregate ? "에 조회 조건을 보내고, 온AI가 모든 행을 집계합니다. 질문을 보내면 온AI가 필요한 계산 결과를 골라 모델에 전달합니다." :
              source.inputs?.length ? "에 검색 조건을 보냅니다." :
              source.fixed || source.inputs ? "에서 등록된 주소의 자료를 불러옵니다." :
              source.kind==="worldbank" ? "에 연도 조건만 보냅니다." : "에 검색어만 보냅니다."} {!aggregate && source.can_read && <>
              {source.clovanote?"녹취록 미리보기":source.guidance?"이용 안내 확인":"원문 조회"} 시 {source.read_host && source.read_host!==source.host && <><b>{source.read_host}</b>에 </>}
              선택한 자료의 식별 정보{source.read_inputs?.length ? "와 조회 조건을" : "만"} 보냅니다. </>}
              대화 내용과 첨부파일은 보내지 않습니다.</span>
          </div>
          {fields ? <Conditions key={source.id+":"+aggregateMode} fields={fields} focus={!!onlyId}
            aggregate={!!aggregate} initial={conditions}
            busy={!!busy} changed={()=>{show(undefined);warn("");}} submit={(values,group)=>{
              show(undefined);
              setPrevious([]);setConditions(values);
              const request={id:source.id,revision:source.revision,values};
              void send(aggregate ? {...request,action:"aggregate",group} : {...request,action:"search"});
            }}/> : <form onSubmit={e=>{
            e.preventDefault();
            if (busy || (!optional && !query.trim())) return;
            show(undefined);
            setPrevious([]);setConditions({});
            void send({action:"search",id:source.id,revision:source.revision,query:query.trim()});
          }}>
            <input autoFocus={!!onlyId} aria-label="검색어" type="search" autoComplete="off" maxLength={500}
              disabled={!!busy || source.fixed} value={query} onChange={e=>{setQuery(e.target.value);show(undefined);warn("");}}
              placeholder={source.clovanote?"검색어를 비우면 내 노트 목록을 조회합니다":source.fixed?"등록한 주소로 조회":source.kind==="worldbank"?"연도 입력 (빈칸은 최근 자료)":
                optional?"검색어 입력 (선택)":"검색어를 입력하세요"}/>
            <button type="submit" className="primary" disabled={!!busy || (!optional && !query.trim())}>
              <Icon name="search" size={17}/>{busy?.action==="search"?"검색 중":source.clovanote&&!query.trim()?"내 노트 조회":"검색"}
            </button>
          </form>}
          </>}
        </>}
      </>}
      {!inspecting && !reading && !detail && issue}
      {openLibrary && !onlyId && !inspecting && <p className="connector-description">업무공간 파일은 별도로 검색합니다. 파일을 직접 지정하려면
        {" "}<button type="button" className="secondary" onClick={openLibrary}>문서함에서 선택</button></p>}
      {!sources.length && (busy ? <p role="status">이용할 수 있는 자료원을 확인하고 있습니다.</p> :
        <div className="connector-empty">
          {!error && !offline && <p role="status">현재 모델에 연결된 외부 자료원이 없습니다.</p>}
          <button className="secondary" type="button" onClick={()=>void refresh()}>
            <Icon name="refresh" size={16}/>다시 불러오기
          </button>
        </div>)}
      {source && (!source.personal||signedIn) && results && <>
        <div className="connector-count" ref={count} role="status">{results[0]?.statistics ? "전체 집계 완료" :
          results.length ? "검색 결과 "+results.length+"건" : "검색 결과가 없습니다."}</div>
        {!aggregate&&cursorInput&&(!source.clovanote||nextCursor||previous.length>0)&&<div className="connector-actions">
          <button className="secondary" disabled={!!busy||!previous.length} onClick={()=>void turnPage(false)}>이전 페이지</button>
          <span>{previous.length+1}쪽</span>
          <button className="secondary" disabled={!!busy||!nextCursor||previous.length>=99} onClick={()=>void turnPage(true)}>다음 페이지</button>
        </div>}
        {!aggregate&&!source.cursorInput&&fields?.filter(f=>f.type==="integer"&&!f.choices&&/^(page|pageNo|pageNumber|offset)$/i.test(f.name)).slice(0,1).map(f=>{
          const offset=f.name.toLowerCase()==="offset";
          const stepField=fields.find(v=>/^(pageSize|limit|per_page|size)$/i.test(v.name));
          const step=offset&&stepField?Number(conditions[stepField.name]??stepField.default):offset?0:1;
          const current=Number(conditions[f.name]??f.default);
          if(!Number.isSafeInteger(current)||!Number.isSafeInteger(step)||step<1)return null;
          function move(delta:number){
            const input=document.querySelector<HTMLFormElement>("dialog.connector-sources form.connector-conditions");
            const control=input?.elements.namedItem("condition-"+fields!.indexOf(f));
            if(control instanceof HTMLInputElement){control.value=String(current+step*delta);input?.requestSubmit();}
          }
          return <div className="connector-actions" key={f.name}>
            <button type="button" className="secondary" disabled={!!busy||current-step<(offset||f.default===0?0:1)} onClick={()=>move(-1)}>이전 페이지</button>
            <span>{f.label} {current}</span>
            <button type="button" className="secondary" disabled={!!busy||!results.length} onClick={()=>move(1)}>다음 페이지</button>
          </div>;
        })}
        {!!results.length && notice}
        {results.map(row=><article key={row.token}>
          <h3>{row.title}</h3>
          <Provenance host={source.host} row={row} compact={source.clovanote}/>
          <StatisticsSummary data={row.statistics} body={row.body}/>
          <div className="connector-actions">
            {row.can_read && !expired(row) && <button className="secondary" type="button" disabled={!!busy} onClick={e=>{
              opener.current=e.currentTarget;
              if (source.read_inputs?.length) { warn(""); confirmRead(row); }
              else void send({action:"read",id:source.id,revision:source.revision,token:row.token,
                values:source.inputs?{}:undefined});
            }}><Icon name="book" size={16}/>{busy?.action==="read" && busy.token===row.token?"조회 중":source.clovanote?"녹취록 미리보기":source.lawTools?"조문 조회·신구 비교":source.guidance?"이용 안내":"원문 조회"}</button>}
            {source.clovanote && expired(row) && <small>조회 기한이 지났습니다. 다시 검색하세요.</small>}
            {row.can_analyze && !expired(row) && <button className="secondary" type="button" disabled={!!busy} onClick={e=>{
              opener.current=e.currentTarget;
              void send({action:"analyze_file",id:source.id,revision:source.revision,token:row.token,values:{}});
            }}><Icon name="report" size={16}/>{busy?.action==="analyze_file" && busy.token===row.token?"분석 중":"파일 분석"}</button>}
            {tableAction(row)}
            {attachButton(source,row)}
          </div>
        </article>)}
      </>}
    </div>
    {!inspecting && source?.personal && !signedIn && (reading||detail) && <div className="panel-body">
      {returnButton}<p>개인 인증이 만료되었습니다. 다시 연결하고 조회하세요.</p></div>}
    {!inspecting && source && (!source.personal||signedIn) && reading && source.read_inputs && <div className="panel-body connector-reading">
      {returnButton}
      <h3>원문 조회 조건</h3>
      <b>{reading.title}</b>
      <div className="connector-destination"><Icon name="shield" size={18}/>
        <span><b>{source.read_host || source.host}</b>에 이 자료의 식별 정보와 아래 조건을 보냅니다.
          검색할 때 입력한 조건을 확인하고 필요하면 바꾸세요.</span>
      </div>
      <Conditions read focus fields={source.read_inputs} initial={conditions} busy={!!busy}
        changed={()=>warn("")} submit={values=>{
          void send({action:"read",id:source.id,revision:source.revision,token:reading.token,values});
        }}/>
      {source.lawTools && <>
        <details>
          <summary>검색어로 조문 찾기</summary>
          <Conditions read fields={[{name:"query",label:"조문 검색어 (2~40자)",type:"string",required:true}]}
            busy={!!busy} submitLabel="조문 찾기" changed={()=>warn("")} submit={values=>{
              void send({action:"consult_law",id:source.id,revision:source.revision,token:reading.token,values});
            }}/>
        </details>
        <details>
          <summary>신구 조문 비교</summary>
          <p>특정 조문은 제3조처럼 입력하세요. 조문을 비우면 법령 전체를 비교합니다.
            두 날짜를 비우면 선택한 시행본과 직전 시행본을 비교합니다.
            이후 기준일만 지정하면 그날과 직전 시행본을, 이전 기준일만 지정하면 그날과 오늘을 비교합니다.</p>
          <Conditions read fields={lawDates} busy={!!busy} submitLabel="신구 비교" changed={()=>warn("")} submit={values=>{
            void send({action:"consult_law",id:source.id,revision:source.revision,token:reading.token,values});
          }}/>
        </details>
      </>}
      {issue}
    </div>}
    {!inspecting && source && (!source.personal||signedIn) && detail && <div className="panel-body connector-detail">
      <div className="connector-actions">
        {returnButton}
        {!source.clovanote&&binary?.token===detail.token?<><small>저장하거나 첨부한 사본에는 이후 자료원 권한 회수가 적용되지 않습니다.</small>{uploadOriginal&&<button type="button" className="secondary"
          disabled={!!busy||expired(detail)} onClick={()=>void downloadText(detail,true)}>원본 파일을 대화에 첨부</button>}</>:attachButton(source,detail,true)}
        {!pick&&!source.clovanote&&<button type="button" className="secondary" disabled={!!busy||expired(detail)}
          onClick={()=>void downloadText(detail)}>{binary?.token===detail.token?"원본 파일 저장":analysis?"분석 결과 저장":source.guidance?"이용 안내 TXT 저장":"표시한 원문 TXT 저장"}</button>}
      </div>
      {issue}
      {notice}
      <article>
        <h3>{detail.title}</h3>
        <Provenance host={source.read_host || source.host} row={detail} compact={source.clovanote}/>
        <div className="connector-text" tabIndex={analysis?0:undefined}
          style={analysis?{maxHeight:"min(35dvh, 18em)",overflow:"auto"}:undefined}>{detail.body}</div>
      </article>
      {analysis && !!detail.analysis_columns?.length && (fileSource && !expired(fileSource) ? <>
        <div className="connector-destination">
          <Icon name="report" size={18}/>
          <span>파일에서 분석할 열을 선택하세요. 그룹 열로 건수를 나누고 수치 열로 합계와 평균을 구합니다.
            필터를 쓰려면 열과 값을 함께 입력하세요. 조건을 바꾼 뒤 다시 분석하면 위 결과가 갱신됩니다.</span>
        </div>
        <Conditions analyze key={detail.token} fields={fileFields.map(field=>field.name==="filter_value"
          ? field : {...field,choices:field.name==="group_by"
            ? [...(detail.analysis_groups??[]),...(detail.analysis_columns??[])] : detail.analysis_columns})} initial={analysis.values} busy={!!busy}
          changed={()=>warn("")} submit={values=>{
            if (!!values.filter_column !== !!values.filter_value) { warn("필터 열과 필터 값을 함께 입력하세요."); return; }
            void send({action:"analyze_file",id:source.id,revision:source.revision,token:fileSource.token,values});
          }}/>
      </> : <p role="status">검색 결과가 만료되었습니다. 조건을 바꾸려면 다시 검색하세요.</p>)}
      {issue}
    </div>}
    {inspecting && <div className="panel-body connector-review">
      <h3>선택한 자료 {selection.length}건</h3>
      {!selection.length ? <p>선택한 자료가 없습니다.</p> :
        busy ? <p role="status">자료별 이용 권한을 확인하고 있습니다.</p> :
        error ? <>{issue}<button className="secondary" type="button" onClick={()=>void refresh()}>다시 확인</button></> :
        <>
          <small>전송 시 현재 모델과 업무공간의 이용 권한을 다시 확인합니다.</small>
          {selection.map(item=>{
            const unavailable=expired(item);
            const projection=!unavailable && item.statistics && preview?.question===question && preview.bodies[item.token];
            return <section key={item.token} className="connector-review-row">
              <details open={!unavailable && (item.token===review || (!review && !!projection && selection.length===1))} ref={node=>{
                if(node && item.token===review) node.scrollIntoView({block:"start"});
              }}>
                <summary>{selectionTitle(item)}</summary>
                {!unavailable && <>
                  <Provenance host={item.host} row={item} compact={sources.find(s=>s.id===item.id)?.clovanote}/>
                  {item.statistics && (projection ? <>
                    <h4>질문에 맞춘 전달 내용</h4>
                    <div className="connector-text statistics-projection" tabIndex={0}>{projection}</div>
                    <small>질문을 바꾸면 전송할 계산 결과도 달라질 수 있습니다. 전체 행은 답변의 출처 원문에서 확인할 수 있습니다.</small>
                  </> : <p className="connector-description">{!question.trim()
                    ? "질문을 입력하고 이 자료를 다시 열면 모델에 전달할 집계 내용을 볼 수 있습니다."
                    : Array.from(question).length>12000 ? "질문이 12,000자 이내일 때 전달 내용을 미리 볼 수 있습니다."
                    : "현재 질문의 전달 내용을 미리 볼 수 없습니다. 아래에서 전체 집계표를 확인하세요."}</p>)}
                  <StatisticsSummary data={item.statistics} body={item.body} collapsed={!!projection}/>
                </>}
              </details>
              <small>{unavailable?"만료되었거나 권한이 변경되었습니다. 제거 후 다시 검색하세요.":
                <>사용 가능<span className="review-version"> · 버전 {item.version}</span></>}</small>
              <button type="button" className="icon-btn" aria-label={selectionTitle(item)+" 첨부 해제"} onClick={()=>remove(item)}>
                <Icon name="cross" size={16}/>
              </button>
            </section>;
          })}
        </>}
    </div>}
    {change && (inspecting || !!selection.length) && <div className="connector-footer">
      {inspecting ? <button className="secondary" type="button" disabled={!!busy} onClick={()=>inspect(false)}>
        <Icon name="search" size={16}/>검색 계속
      </button> : <button className="secondary" type="button" disabled={!!busy} onClick={()=>{inspect(true);void refresh(true);}}>
        <Icon name="book" size={16}/>
        <span aria-live="polite">선택한 자료 {selection.length}건{selection.length>=maxPicks?" (최대)":""}</span>
      </button>}
      <button type="button" className="primary" disabled={busy?.action==="select"} onClick={close}>선택 완료</button>
    </div>}
  </Modal>;
}
