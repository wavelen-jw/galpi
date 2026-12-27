import {useCallback, useEffect, useRef, useState} from "react";
import {Icon, Modal} from "./ui";
import "./connectorSources.css";

type Binding = {id:string; revision:number};
type Source = Binding & {name:string; description:string; host:string; kind:string; can_read:boolean; fixed:boolean};
type Passage = {token:string; title:string; body:string; version:string; url?:string; updated:number; can_read:boolean};
export type ConnectorPick = Binding & {token:string; name:string; title:string; version:string; url?:string};
type Props = {onlyId?:string; account:string; model:string; workspace:string; close:()=>void; pick:(p:ConnectorPick)=>void};
type Request = {action:"list"} | (Binding & ({action:"search";query:string}|{action:"read";token:string}));

function sourceUrl(raw?:string) {
  if (!raw) return;
  try {
    const url = new URL(raw);
    if (url.protocol==="https:" && !url.username && !url.password) return url;
  } catch { /* Keep the registered host visible even without a public link. */ }
}

function Provenance({source, row}:{source:Source; row:Passage}) {
  const link = sourceUrl(row.url);
  return <div className="connector-meta">
    {link ? <a href={link.href} target="_blank" rel="noopener noreferrer" title={link.href}>
      출처 {link.host} <Icon name="external" size={14}/>
    </a> : <span>출처 {source.host}</span>}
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
  const [results, show] = useState<Passage[]>();
  const [detail, open] = useState<Passage>();
  const [busy, setBusy] = useState<Request|undefined>({action:"list"});
  const [error, warn] = useState("");
  const alert = useRef<HTMLDivElement|null>(null);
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
          setSources([]); select(""); show(undefined); setQuery("");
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
      else if (data.records.length) open(data.records[0]);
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

  function choose(id:string) {
    active.current?.abort();
    select(id); setBusy(undefined); setQuery(""); show(undefined); warn("");
  }

  function attach(s:Source, row:Passage) {
    pick({id:s.id, revision:s.revision, name:s.name, token:row.token,
      title:row.title, version:row.version, url:sourceUrl(row.url)?.href});
    close();
  }

  const notice = <small className="connector-consent">첨부는 30분간 유효합니다. 대화를 보낼 때 선택한 자료가 현재 모델에 전달됩니다.</small>;
  return <Modal title="자료원 검색" close={close} variant="connector-sources">
    <div className="panel-body" hidden={!!detail}>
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
            <span><b>{source.host}</b>{source.fixed ? "에서 등록된 주소의 자료를 불러옵니다." :
              source.kind==="worldbank" ? "에 연도 조건만 보냅니다." : "에 검색어만 보냅니다."} {source.can_read && "원문 조회 시 선택한 자료의 식별 정보만 보냅니다. "}
              대화 내용과 첨부파일은 보내지 않습니다.</span>
          </div>
          <form onSubmit={e=>{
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
          </form>
        </>}
      </>}
      {error && <div ref={alert} tabIndex={-1} role="alert">{error}</div>}
      {!sources.length && (busy ? <p role="status">이용할 수 있는 자료원을 확인하고 있습니다.</p> :
        <div className="connector-empty">
          {!error && <p role="status">현재 모델에서 이용할 수 있는 자료원이 없습니다. 관리자에게 이용 권한을 확인해 주세요.</p>}
          <button className="secondary" type="button" onClick={()=>void send({action:"list"})}>
            <Icon name="refresh" size={16}/>다시 불러오기
          </button>
        </div>)}
      {source && results && <>
        <div className="connector-count" role="status">{results.length ? "검색 결과 "+results.length+"건" : "검색 결과가 없습니다."}</div>
        {!!results.length && notice}
        {results.map(row=><article key={row.token}>
          <h3>{row.title}</h3>
          <Provenance source={source} row={row}/>
          <div className="connector-text" tabIndex={0}>{row.body}</div>
          <div className="connector-actions">
            {row.can_read && <button className="secondary" type="button" disabled={!!busy} onClick={e=>{
              opener.current=e.currentTarget;
              void send({action:"read",id:source.id,revision:source.revision,token:row.token});
            }}><Icon name="book" size={16}/>{busy?.action==="read" && busy.token===row.token?"조회 중":"원문 조회"}</button>}
            <button type="button" className="connector-attach" disabled={!!busy} onClick={()=>attach(source,row)}>
              <Icon name="clip" size={16}/>대화에 첨부
            </button>
          </div>
        </article>)}
      </>}
    </div>
    {source && detail && <div className="panel-body connector-detail">
      <div className="connector-actions">
        <button type="button" autoFocus className="secondary" onClick={()=>{
          open(undefined);
          requestAnimationFrame(()=>opener.current?.focus());
        }}><Icon name="undo" size={16}/>검색 결과로</button>
        <button type="button" className="primary" onClick={()=>attach(source,detail)}>
          <Icon name="clip" size={16}/>대화에 첨부
        </button>
      </div>
      {notice}
      <article>
        <h3>{detail.title}</h3>
        <Provenance source={source} row={detail}/>
        <div className="connector-text">{detail.body}</div>
      </article>
    </div>}
  </Modal>;
}
