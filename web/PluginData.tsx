import {localTime} from "./versionLabel";
import {useEffect,useRef,useState} from "react";
import {Icon,Modal} from "./ui";
import {pluginRequest} from "./PluginService";
import {AccountWorkDialog} from "./AccountWorkDialog";
import "./pluginData.css";

type Dataset={
  id:string;dataset:string;name:string;updated:number;count:number;bytes:number;revision:string;
  connected:boolean;canRestore:boolean;app?:string;version?:number;
};
type Listing={items:Dataset[]};
type Content=Dataset & {entries:{key:string;value:unknown;updated:number}[]};
type Choice={method:"restore"}|{method:"delete";key?:string};
const status=(item:Dataset)=>item.connected?"앱에 연결됨":"보관 중";
const date=(timestamp:number)=>localTime(timestamp*1000);
const size=(bytes:number)=>bytes<1024?bytes+" B":(bytes/1024).toFixed(1)+" KiB";
const errorText=(e:unknown)=>e instanceof Error?e.message:"데이터를 확인하지 못했습니다. 새로고침해 주세요.";
const match=(name:string,query:string)=>name.normalize("NFKC").toLowerCase().includes(query.trim().normalize("NFKC").toLowerCase());

function download(item:Content){
  // Exclude account, internal dataset identifiers, grants, and revision markers.
  const data={plugin:item.name,updated:item.updated,entries:item.entries};
  const file=new Blob([JSON.stringify(data,null,2)],{type:"application/json;charset=utf-8"});
  const link=document.createElement("a");
  link.href=URL.createObjectURL(file);
  link.download="모두의 행정AI-"+item.name.replace(/[\\/:*?"<>|]/g,"_")+"-"+item.updated+".json";
  link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),30000);
}

export function PluginData({account,back,changed}:{account:string;back:()=>void;changed:()=>void}){
  const [items,list]=useState<Dataset[]>();
  const [record,view]=useState<Content>();
  const [choice,confirm]=useState<Choice>();
  const [work,showWork]=useState(false);
  const [query,search]=useState("");
  const [limit,extend]=useState(20);
  const [busy,wait]=useState(true);
  const [error,fail]=useState("");
  const [notice,say]=useState("");
  const top=useRef<HTMLFieldSetElement>(null);
  useEffect(()=>{
    const controller=new AbortController();
    pluginRequest<Listing>(account,{action:"personal",method:"list"},controller.signal)
      .then(data=>list(data.items)).catch(e=>{if(!controller.signal.aborted)fail(errorText(e));})
      .finally(()=>{if(!controller.signal.aborted)wait(false);});
    return ()=>controller.abort();
  },[account]);
  useEffect(()=>{
    top.current?.closest(".panel-body")?.scrollTo(0,0);
    search("");extend(20);
  },[record]);
  async function load(row?:Dataset){
    if(busy)return;
    wait(true);fail("");say("");
    try{
      if(row)view(await pluginRequest<Content>(account,{action:"personal",method:"read",id:row.id,dataset:row.dataset}));
      else list((await pluginRequest<Listing>(account,{action:"personal",method:"list"})).items);
    }catch(e){fail(errorText(e));}finally{wait(false);}
  }
  async function apply(item:Content,change:Choice){
    if(busy)return;
    wait(true);fail("");say("");confirm(undefined);
    try{
      const next=await pluginRequest<Listing>(account,{
        action:"personal",...change,id:item.id,dataset:item.dataset,revision:item.revision,
        ...(change.method==="restore"?{version:item.version}:{}),confirm:true,
      });
      list(next.items);view(undefined);changed();
      say(change.method==="restore"?"저장한 데이터를 연결했습니다. 앱을 다시 열어 주세요.":
        (change.key===undefined?"이 저장본을 삭제했습니다.":"선택한 항목을 삭제했습니다.")+
        (item.connected?" 데이터를 다시 쓰려면 앱을 다시 열어 주세요.":""));
    }catch(e){fail(errorText(e));}finally{wait(false);}
  }
  const available=items?.filter(item=>match(item.name,query));
  const entries=record?.entries.filter(entry=>match(entry.key,query))??[];
  const filter=record?"항목 이름 검색":"플러그인 이름 검색";
  return <fieldset className="pl-data" ref={top} disabled={busy} aria-busy={busy}>
    <div className="pl-line">
      <button className="pl-back" onClick={()=>{
        if(!record)return back();
        view(undefined);fail("");say("");
      }}><Icon name="undo" size={16}/>{record?"저장 데이터 목록":"목록으로"}</button>
      <button className="icon-btn" aria-label="저장 데이터 새로고침" title="새로고침" onClick={()=>void load(record)}>
        <Icon name="refresh" size={17}/>
      </button>
    </div>
    {!record?<><p>공유가 끝나거나 앱이 삭제돼도 내 작업과 앱에서 저장한 값을 확인하고 내려받을 수 있습니다.</p>
      <div className="pl-line"><b>작업 결과와 미완성 입력</b>
        <button className="secondary" onClick={()=>showWork(true)}>저장한 작업</button></div>
      {work&&<AccountWorkDialog account={account} close={()=>showWork(false)} changed={changed}/>}
      <b>앱에서 저장한 값</b></>:
      <>
        <div className="pl-heading"><span className="pl-badge"><Icon name="archive"/></span>
          <div><h3>{record.name}</h3><small>{status(record)} · {record.count}개 · {size(record.bytes)} · {date(record.updated)}</small></div>
        </div>
        <div className="pl-actions">
          <button className="pl-text-danger" onClick={()=>confirm({method:"delete"})}><Icon name="trash" size={16}/>전체 삭제</button>
          <button className="secondary" onClick={()=>download(record)}><Icon name="download" size={16}/>JSON 내려받기</button>
          {record.canRestore&&<button className="primary" onClick={()=>confirm({method:"restore"})}>앱에 다시 연결</button>}
        </div>
        {!record.connected&&<small>{record.canRestore?
          "다시 연결하기 전까지 앱에서 이 내용을 읽을 수 없습니다.":
          "같은 앱을 다시 추가하고 개인 저장소 권한을 허용하면 이 데이터를 연결할 수 있습니다."}</small>}
      </>}
    {(record?record.entries.length>5:(items?.length??0)>5)&&<label className="search-field"><Icon name="search" size={18}/>
      <input type="search" aria-label={filter} placeholder={filter} value={query}
        onChange={e=>{search(e.target.value);extend(20);}}/>
    </label>}
    {notice&&<div role="status" className="pl-feedback">{notice}</div>}
    {record?<div className="pl-data-entries">
      {entries.slice(0,limit).map(({key,value,updated},i)=><details key={key} open={i===0}>
        <summary><bdi>{key}</bdi></summary>
        <pre>{typeof value==="string"?value:JSON.stringify(value,null,2)}</pre>
        <div className="pl-line"><small>{date(updated)}</small>
          <button className="pl-text-danger" aria-label={key+" 삭제"} onClick={()=>confirm({method:"delete",key})}>
            <Icon name="trash" size={16}/>항목 삭제
          </button>
        </div>
      </details>)}
      {!entries.length&&<small>일치하는 항목이 없습니다.</small>}
      {entries.length>limit&&<button className="secondary" onClick={()=>extend(limit+20)}>항목 더 보기</button>}
    </div>:available&&(!available.length?<div className="pl-empty">
      <Icon name="archive" size={28}/><b>{query?"일치하는 저장 데이터가 없습니다.":"아직 저장한 데이터가 없습니다."}</b>
    </div>:available.map(item=><button className="pl-data-row" key={item.dataset}
      aria-label={item.name+" · "+status(item)} onClick={()=>void load(item)}>
      <span className="pl-summary"><b>{item.name}</b><small>{date(item.updated)} · {item.count}개 · {size(item.bytes)}</small></span>
      <span className="pl-tags">{item.connected?<strong>{status(item)}</strong>:<span>{status(item)}</span>}</span>
      <Icon name="right" size={16}/>
    </button>))}
    {error&&<div role="alert" className="pl-feedback">{error}</div>}
    {busy&&<div role="status" className="pl-feedback">처리 중…</div>}
    {record&&choice&&<Modal title={choice.method==="restore"?"저장 데이터 연결":"저장 데이터 삭제"} close={()=>confirm(undefined)}>
      <div className="panel-body pl-stack">
        <strong>{record.name} · {date(record.updated)}</strong>
        {choice.method==="restore"?<p><b>{record.app} v{record.version}</b>에서 이 저장본의 항목 {record.count}개를 읽고 변경할 수 있게 됩니다. 현재 연결된 데이터는 별도로 보관합니다. 실행 중인 앱은 다시 열어 주세요.</p>:
          <p>{choice.key!==undefined?<>‘<bdi>{choice.key}</bdi>’ 항목을 삭제할까요?</>:
            <>이 저장본에 있는 항목 {record.count}개를 모두 삭제할까요?</>} 삭제한 내용은 복구할 수 없습니다.{record.connected&&" 실행 중인 앱은 다시 열어 주세요."}</p>}
        <div className="pl-actions">
          <button className="secondary" data-initial-focus onClick={()=>confirm(undefined)}>취소</button>
          <button className={"primary"+(choice.method==="delete"?" pl-data-delete":"")} onClick={()=>void apply(record,choice)}>
            {choice.method==="restore"?"연결 확인":"삭제 확인"}
          </button>
        </div>
      </div>
    </Modal>}
  </fieldset>;
}
