import {useCallback, useEffect, useRef, useState} from "react";
import {Icon, Modal} from "./ui";
import "./connectorSources.css";

type Binding = {id:string; revision:number};
type Input = {name:string; label:string; type:"string"|"number"|"integer"|"date"|"boolean"; required:boolean;
  default?:string|number|boolean; choices?:(string|number|boolean)[]};
type Values = Record<string,string>;
type Source = Binding & {name:string; description:string; host:string; kind:string; can_read:boolean; fixed:boolean;
  inputs?:Input[]; read_inputs?:Input[]; read_host?:string};
type Passage = {token:string; title:string; body:string; version:string; url?:string; updated:number; can_read:boolean};
export type ConnectorPick = Binding & {token:string; name:string; title:string; version:string; url?:string};
type Props = {onlyId?:string; account:string; model:string; workspace:string; close:()=>void; pick:(p:ConnectorPick)=>void};
type Request = {action:"list"} | (Binding & (
  {action:"search";query:string}|{action:"search";values:Values}|{action:"read";token:string;values?:Values}));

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

function Conditions({fields,initial,busy,read=false,focus=false,changed,submit}:{
  fields:Input[]; initial?:Values; busy:boolean; read?:boolean; focus?:boolean;
  changed:()=>void; submit:(values:Values)=>void;
}) {
  return <form className="connector-conditions" autoComplete="off" onChange={changed} onSubmit={e=>{
    e.preventDefault();
    if (busy) return;
    const data=new FormData(e.currentTarget);
    // Only declared inputs travel with this request. The server supplies the result identifier.
    submit(Object.fromEntries(fields.flatMap((field,i)=>{
      const value=String(data.get("condition-"+i)??"").trim();
      return value?[[field.name,value]]:[];
    })));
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
        {choices ? <select {...props}>
          <option value="">{fallback || (field.required?"선택하세요":"지정 안 함")}</option>
          {choices.map(value=><option key={String(value)} value={String(value)}>{choiceText(value)}</option>)}
        </select> : <input {...props} type={numeric?"number":field.type==="date"?"date":"text"}
          step={numeric?(field.type==="integer"?1:"any"):undefined}
          pattern={field.type==="string" && field.required ? ".*\\S.*" : undefined}
          placeholder={fallback || (numeric?(field.type==="integer"?"정수 입력":"숫자 입력"):"")}
          maxLength={field.type==="string"?500:undefined}/>}
      </label>;
    })}
    <button type="submit" className="primary" disabled={busy}>
      <Icon name={read?"book":"search"} size={17}/>
      {read?(busy?"조회 중":"원문 조회"):(busy?"검색 중":"검색")}
    </button>
  </form>;
}

function sourceUrl(raw?:string) {
  if (!raw) return;
  try {
    const url = new URL(raw);
    if (url.protocol==="https:" && !url.username && !url.password) return url;
  } catch { /* Keep the registered host visible even without a public link. */ }
}

function Provenance({source, row, original=false}:{source:Source; row:Passage; original?:boolean}) {
  const link = sourceUrl(row.url);
  return <div className="connector-meta">
    {link ? <a href={link.href} target="_blank" rel="noopener noreferrer" title={link.href}>
      출처 {link.host} <Icon name="external" size={14}/>
    </a> : <span>출처 {original && source.read_host || source.host}</span>}
    {row.version && <span>판본 {row.version}</span>}
    {row.updated>0 && <span>갱신 {new Date(row.updated*1000).toLocaleDateString("ko-KR",{timeZone:"Asia/Seoul"})}</span>}
  </div>;
}

// Switching account, model or workspace discards the old results and cancels their request.
export function ConnectorSources(props:Props) {
  return <SourceDialog key={JSON.stringify([props.account,props.model,props.workspace,props.onlyId])} {...props}/>;
}

function SourceDialog({account, model, workspace, close, pick, onlyId}:Props) {
  const [sources, setSources] = useState<Source[]>([]);
  const [selected, select] = useState("");
  const [query, setQuery] = useState("");
  const [conditions, setConditions] = useState<Values>({});
  const [results, show] = useState<Passage[]>();
  const [reading, confirmRead] = useState<Passage>();
  const [detail, open] = useState<Passage>();
  const [busy, setBusy] = useState<Request|undefined>({action:"list"});
  const [error, warn] = useState("");
  const alert = useRef<HTMLDivElement|null>(null);
  const count = useRef<HTMLDivElement|null>(null);
  const active = useRef<AbortController|null>(null);
  const opener = useRef<HTMLButtonElement|null>(null);
  const source = sources.find(s=>s.id===selected);
  const optional = source?.kind==="worldbank" || source?.kind==="get";

  const send = useCallback(async (request:Request)=>{
    active.current?.abort();
    const controller = new AbortController();
    active.current = controller;
    setBusy(request);
    warn("");
    try {
      const response = await fetch("/work/connectors", {
        method:"POST", cache:"no-store", redirect:"error", signal:controller.signal,
        headers:{"X-Galpi-Workspace":account,"Content-Type":"application/json"},
        body:JSON.stringify({model,workspace,...request}),
      });
      const data = await response.json();
      if (controller.signal.aborted) return;
      if (!response.ok) {
        if ([401,403,404,409,410].includes(response.status)) {
          setSources([]); select(""); show(undefined); setQuery(""); setConditions({}); confirmRead(undefined);
        }
        warn(typeof data.error==="string" && data.error || "자료원 접근 권한과 연결 상태를 확인해 주세요.");
      } else if (request.action==="list") {
        const visible:Source[] = onlyId ? data.items.filter((s:Source)=>s.id===onlyId) : data.items;
        setSources(visible);
        if (onlyId) {
          select(visible.length ? onlyId : "");
          if (!visible.length) warn("이 스킬의 자료원을 이용할 수 없습니다. 허용 모델과 이용 권한을 확인하세요.");
        }
      }
      else if (request.action==="search") show(data.records);
      else if (data.records.length) { confirmRead(undefined); open(data.records[0]); }
      else warn("선택한 자료의 원문을 찾을 수 없습니다. 다시 검색해 주세요.");
    } catch {
      if (!controller.signal.aborted) warn("자료원을 불러오지 못했습니다. 잠시 후 다시 시도해 주세요.");
    } finally {
      if (!controller.signal.aborted) setBusy(undefined);
    }
  }, [account,model,workspace,onlyId]);

  useEffect(()=>{
    void send({action:"list"});
    return ()=>active.current?.abort();
  }, [send]);

  useEffect(()=>{ if (error) alert.current?.focus(); }, [error]);
  useEffect(()=>{
    if (results && source?.inputs) count.current?.scrollIntoView({block:"nearest"});
  }, [results,source]);

  function choose(id:string) {
    active.current?.abort();
    select(id); setBusy(undefined); setQuery(""); setConditions({}); show(undefined); warn("");
  }

  function back() {
    confirmRead(undefined); open(undefined); warn("");
    requestAnimationFrame(()=>opener.current?.focus());
  }

  function attach(s:Source, row:Passage) {
    pick({id:s.id, revision:s.revision, name:s.name, token:row.token,
      title:row.title, version:row.version, url:sourceUrl(row.url)?.href});
    close();
  }

  const notice = <small className="connector-consent">첨부는 30분간 유효합니다. 대화를 보낼 때 선택한 자료가 현재 모델에 전달됩니다.</small>;
  const issue = error && <div ref={alert} tabIndex={-1} role="alert">{error}</div>;
  const returnButton = <button type="button" autoFocus={!!detail} className="secondary" disabled={!!busy} onClick={back}>
    <Icon name="undo" size={16}/>검색 결과로
  </button>;
  return <Modal title="자료원 검색" close={close} variant="connector-sources">
    <div className="panel-body" hidden={!!detail || !!reading}>
      {!!sources.length && <>
        <label className="connector-label">자료원
          <select disabled={!!onlyId} autoFocus={!onlyId} aria-label="자료원" value={selected} onChange={e=>choose(e.target.value)}>
            <option value="">검색할 자료원을 선택하세요</option>
            {sources.map(s=><option key={s.id} value={s.id}>{s.name}</option>)}
          </select>
        </label>
        {!source && <p className="connector-description">자료원을 선택한 뒤 검색할 내용을 직접 입력하세요. 검색 전에는 외부에 요청을 보내지 않습니다.</p>}
        {source && <>
          <p className="connector-description">{source.description}</p>
          <div className="connector-destination"><Icon name="shield" size={18}/>
            <span><b>{source.host}</b>{source.inputs?.length ? "에 검색 조건을 보냅니다." :
              source.fixed || source.inputs ? "에서 등록된 주소의 자료를 불러옵니다." :
              source.kind==="worldbank" ? "에 연도 조건만 보냅니다." : "에 검색어만 보냅니다."} {source.can_read && <>
              원문 조회 시 {source.read_host && source.read_host!==source.host && <><b>{source.read_host}</b>에 </>}
              선택한 자료의 식별 정보{source.read_inputs?.length ? "와 조회 조건을" : "만"} 보냅니다. </>}
              대화 내용과 첨부파일은 보내지 않습니다.</span>
          </div>
          {source.inputs ? <Conditions key={source.id} fields={source.inputs} focus={!!onlyId}
            busy={!!busy} changed={()=>{show(undefined);warn("");}} submit={values=>{
              show(undefined);
              setConditions(values);
              void send({action:"search",id:source.id,revision:source.revision,values});
            }}/> : <form onSubmit={e=>{
            e.preventDefault();
            if (busy || (!optional && !query.trim())) return;
            show(undefined);
            void send({action:"search",id:source.id,revision:source.revision,query:query.trim()});
          }}>
            <input autoFocus={!!onlyId} aria-label="검색어" type="search" autoComplete="off" maxLength={500}
              disabled={!!busy || source.fixed} value={query} onChange={e=>{setQuery(e.target.value);show(undefined);warn("");}}
              placeholder={source.fixed?"등록한 주소로 조회":source.kind==="worldbank"?"연도 입력 (빈칸은 최근 자료)":
                optional?"검색어 입력 (선택)":"검색어를 입력하세요"}/>
            <button type="submit" className="primary" disabled={!!busy || (!optional && !query.trim())}>
              <Icon name="search" size={17}/>{busy?.action==="search"?"검색 중":"검색"}
            </button>
          </form>}
        </>}
      </>}
      {!reading && issue}
      {!sources.length && (busy ? <p role="status">이용할 수 있는 자료원을 확인하고 있습니다.</p> :
        <div className="connector-empty">
          {!error && <p role="status">현재 모델에서 이용할 수 있는 자료원이 없습니다. 관리자에게 이용 권한을 확인해 주세요.</p>}
          <button className="secondary" type="button" onClick={()=>void send({action:"list"})}>
            <Icon name="refresh" size={16}/>다시 불러오기
          </button>
        </div>)}
      {source && results && <>
        <div className="connector-count" ref={count} role="status">{results.length ? "검색 결과 "+results.length+"건" : "검색 결과가 없습니다."}</div>
        {!!results.length && notice}
        {results.map(row=><article key={row.token}>
          <h3>{row.title}</h3>
          <Provenance source={source} row={row}/>
          <div className="connector-text" tabIndex={0}>{row.body}</div>
          <div className="connector-actions">
            {row.can_read && <button className="secondary" type="button" disabled={!!busy} onClick={e=>{
              opener.current=e.currentTarget;
              if (source.read_inputs?.length) { warn(""); confirmRead(row); }
              else void send({action:"read",id:source.id,revision:source.revision,token:row.token,
                values:source.inputs?{}:undefined});
            }}><Icon name="book" size={16}/>{busy?.action==="read" && busy.token===row.token?"조회 중":"원문 조회"}</button>}
            <button type="button" className="connector-attach" disabled={!!busy} onClick={()=>attach(source,row)}>
              <Icon name="clip" size={16}/>대화에 첨부
            </button>
          </div>
        </article>)}
      </>}
    </div>
    {source && reading && source.read_inputs && <div className="panel-body connector-reading">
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
      {issue}
    </div>}
    {source && detail && <div className="panel-body connector-detail">
      <div className="connector-actions">
        {returnButton}
        <button type="button" className="primary" onClick={()=>attach(source,detail)}>
          <Icon name="clip" size={16}/>대화에 첨부
        </button>
      </div>
      {notice}
      <article>
        <h3>{detail.title}</h3>
        <Provenance source={source} row={detail} original/>
        <div className="connector-text">{detail.body}</div>
      </article>
    </div>}
  </Modal>;
}
