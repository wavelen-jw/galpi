import {useEffect, useRef, useState} from "react";
import {Icon, Modal} from "./ui";
import {PluginFrame, pluginRequest} from "./PluginFrame";
import {permissionHelp, pluginPermissions} from "./pluginPermissions";
import "./pluginLibrary.css";

export type PluginItem = {
  id:string; name:string; description:string; kind:"html"|"zip"|"url"; version:number;
  permissions:string[]; owned:boolean; installed:boolean; author:string;
  users?:string[]; orgs?:string[]; url?:string;
};
type Catalog = {items:PluginItem[]; accounts:Record<string,string>; orgs:string[]};
type LibraryProps = {account:string; close:()=>void; launch:(item:PluginItem)=>void; changed:()=>void};
type Run = (work:()=>Promise<void>)=>Promise<void>;
type Page = "list"|"register"|"detail"|"share";
const kinds = {html:"HTML",zip:"ZIP",url:"내부 서비스"};
const message = (e:unknown)=>e instanceof Error ? e.message : "처리하지 못했습니다. 다시 시도해 주세요.";
const normalize = (s:string)=>s.normalize("NFKC").toLowerCase().trim();
const toggle = (items:string[], id:string)=>items.includes(id)?items.filter(i=>i!==id):[...items,id];

function PluginBadge({kind}:{kind:PluginItem["kind"]}) {
  return <span className={"pl-badge pl-"+kind}>
    <Icon name={kind==="url"?"panel":kind==="zip"?"archive":"file"} size={22}/>
  </span>;
}

function PermissionSummary({permissions,installed}:{permissions:string[];installed:boolean}) {
  return <div className="pl-info">
    <Icon name="shield" size={20}/>
    <div>
      <b>{permissions.length&&installed?"허용한 권한":"요청 권한"}</b>
      {permissions.length?<><dl className="pl-grants">
        {permissions.map(key=><div key={key}>
          <dt>{pluginPermissions[key]??key}</dt><dd>{permissionHelp[key]}</dd>
        </div>)}
      </dl>
      <p>{!installed&&"내 플러그인에 추가하면 위 권한을 허용합니다. "}앱은 허용한 기능만 요청할 수 있습니다. 자료 선택과 전송, 문서 반영은 직접 확인합니다.</p></>:
        <p>갈피 연계 권한이 필요하지 않습니다. 앱은 분리된 화면에서 실행됩니다.</p>}
    </div>
  </div>;
}

function Register({account,run,created}:{account:string; run:Run; created:(item:PluginItem)=>void}) {
  const [name,setName]=useState("");
  const [description,describe]=useState("");
  const [remote,setRemote]=useState(false);
  const [url,setUrl]=useState("");
  const [file,setFile]=useState<File>();
  const [preview,setPreview]=useState("");
  const [permissions,setPermissions]=useState<string[]>([]);
  const kind=remote?"url":file?.name.toLowerCase().endsWith(".zip")?"zip":"html";
  const source=remote?url.trim().startsWith("https://"):!!file;
  function request(action:"preview"|"create") {
    void run(async()=>{
      const body=new FormData();
      body.set("action",action);
      body.set("name",name.trim());
      body.set("description",description.trim());
      body.set("kind",kind);
      body.set("permissions",JSON.stringify([...permissions].sort()));
      if (remote) body.set("url",url.trim());
      else if (file) body.set("file",file);
      if(action==="create") created(await pluginRequest<PluginItem>(account,body));
      else setPreview((await pluginRequest<{src:string}>(account,body)).src);
    });
  }
  return <div className="pl-registration">
    <section className="pl-stack">
      <div className="pl-tabs" role="group" aria-label="등록 방식">
        {[false,true].map(isURL=><button type="button" key={String(isURL)} aria-pressed={remote===isURL}
          onClick={()=>{if(isURL!==remote){setRemote(isURL);setPreview("");setFile(undefined);}}}>
          {isURL?"내부 서비스 URL":"HTML·ZIP 파일"}
        </button>)}
      </div>
      {remote?<label className="pl-field">내부 서비스 주소
        <input type="url" value={url} placeholder="https://…" onChange={e=>{setUrl(e.target.value);setPreview("");}}/>
        <small>서버 관리자가 허용한 내부 HTTPS 주소를 입력하세요. 인증정보를 넣지 마세요.</small>
      </label>:<label className="pl-field">플러그인 파일
        <input type="file" aria-label="플러그인 파일" accept=".htm,.html,.zip" onChange={e=>{
          const next=e.target.files?.[0];
          setFile(next);setPreview("");
          if(next && (!name || name===file?.name.replace(/\.[^.]+$/,"").slice(0,60))) setName(next.name.replace(/\.[^.]+$/,"").slice(0,60));
        }}/>
        <small>HTML 한 개 또는 index.html이 포함된 ZIP을 선택하세요. 최대 8 MiB까지 등록할 수 있습니다. 개인정보와 인증키는 파일에서 빼 주세요.</small>
      </label>}
      <label className="pl-field">플러그인 이름
        <input aria-label="플러그인 이름" maxLength={60} placeholder="예) 행사 좌석 배치" value={name} onChange={e=>setName(e.target.value)}/>
      </label>
      <label className="pl-field">설명
        <textarea aria-label="설명" maxLength={500} rows={3} value={description} onChange={e=>describe(e.target.value)}
          placeholder="어떤 업무에 쓰는 앱인지 적어 주세요."/>
      </label>
      <div className="pl-permissions" role="group" aria-label="갈피 연계 권한">
        <b>갈피 연계 권한 <small>선택 사항</small></b>
        <small>앱에 필요한 기능만 선택하세요. 미리보기에서는 갈피 연계가 꺼져 있습니다.</small>
        <div className="pl-grant-options">
          {Object.entries(pluginPermissions).map(([key,label])=><label key={key} title={permissionHelp[key]}>
            <input type="checkbox" aria-label={label} checked={permissions.includes(key)}
              onChange={()=>setPermissions(toggle(permissions,key))}/>{label}
          </label>)}
        </div>
      </div>
      <div className="pl-actions">
        <button className="secondary" disabled={!source} onClick={()=>request("preview")}>
          {preview?"미리보기 새로고침":"미리보기"}
        </button>
        <button className="primary" disabled={!preview||!name.trim()} onClick={()=>request("create")}>등록하기</button>
      </div>
      <small>미리본 뒤 등록하면 나만 사용할 수 있습니다. 공유 대상은 등록 후에 선택하세요.</small>
    </section>
    <section className="pl-preview" aria-label="미리보기">
      {preview?<PluginFrame key={preview} src={preview} title={name||"플러그인 미리보기"}/>:
        <div className="pl-empty"><Icon name="panel" size={32}/><b>미리보기</b>앱을 선택하고 미리보기를 눌러 동작을 확인하세요.</div>}
    </section>
  </div>;
}

function Share({account,item,catalog,save}:{account:string;item:PluginItem;catalog:Catalog;save:(users:string[],orgs:string[])=>void}) {
  const [users,setUsers]=useState(item.users??[]);
  const [orgs,setOrgs]=useState(item.orgs??[]);
  const [query,search]=useState("");
  const [labels,setLabels]=useState(catalog.accounts);
  const [results,setResults]=useState<string[]|null>();
  const term=query.trim();
  useEffect(()=>{
    if(!term)return;
    let active=true;
    const timer=setTimeout(()=>{
      pluginRequest<Pick<Catalog,"accounts">>(account,{action:"people",query:term}).then(({accounts})=>{
        if(active){setResults(Object.keys(accounts));setLabels(old=>({...old,...accounts}));}
      }).catch(()=>{if(active)setResults(null);});
    },250);
    return ()=>{active=false;clearTimeout(timer);};
  },[account,term]);
  const people=term?results??[]:users;
  const organizations=catalog.orgs.filter(org=>normalize(org).includes(normalize(query)));
  return <div className="pl-stack">
    <h3>{item.name}</h3>
    <p>앱을 받은 동료는 자신의 권한으로 실행합니다. 내 대화나 실행 기록은 공유되지 않습니다.</p>
    <label className="search-field"><Icon name="search" size={17}/>
      <input type="search" aria-label="대상 검색" maxLength={80} placeholder="동료 이름 또는 조직 검색" value={query}
        onChange={e=>{if(term!==e.target.value.trim()) setResults(undefined);search(e.target.value);}}/>
    </label>
    <div className="pl-directory">
      <b>동료</b>
      {term && results===null?<small role="alert">동료를 찾을 수 없습니다. 다시 검색해 주세요.</small>:
        term && !results?<small role="status">검색 중…</small>:!people.length?<small>{term?"일치하는 동료가 없습니다.":"동료 이름을 입력해 검색하세요."}</small>:null}
      {people.map(id=><label key={id}><input type="checkbox" checked={users.includes(id)}
        onChange={()=>setUsers(toggle(users,id))}/>{labels[id]||"선택한 동료"}</label>)}
      {!!organizations.length && <b>조직 전체</b>}
      {organizations.map(org=><label key={org}><input type="checkbox" checked={orgs.includes(org)}
        onChange={()=>setOrgs(toggle(orgs,org))}/>{org}</label>)}
    </div>
    <div className="pl-line">
      <b>{users.length||orgs.length?"동료 "+users.length+"명 · 조직 "+orgs.length+"곳":"나만 사용"}</b>
      {(!!users.length||!!orgs.length)&&<button className="pl-link" onClick={()=>{setUsers([]);setOrgs([]);}}>모두 해제</button>}
    </div>
    {(!!users.length||!!orgs.length)&&<div className="pl-selections">
      {users.map(id=><button key={id} onClick={()=>setUsers(toggle(users,id))}>{labels[id]||"선택한 동료"}<Icon name="cross" size={14}/></button>)}
      {orgs.map(org=><button key={org} onClick={()=>setOrgs(toggle(orgs,org))}>{org} 전체<Icon name="cross" size={14}/></button>)}
    </div>}
    <div className="pl-actions"><button className="primary" onClick={()=>save(users,orgs)}>공유 저장</button></div>
  </div>;
}

export function PluginLibrary(props:LibraryProps) {
  return <LibrarySession key={props.account} {...props}/>;
}

function LibrarySession({account,close,launch,changed}:LibraryProps) {
  const [catalog,setCatalog]=useState<Catalog>();
  const [page,setPage]=useState<Page>("list");
  const [key,select]=useState("");
  const [query,search]=useState("");
  const [mine,setMine]=useState(true);
  const [busy,setBusy]=useState(false);
  const [error,fail]=useState("");
  const [notice,say]=useState("");
  const [removing,confirm]=useState(false);
  const body=useRef<HTMLDivElement>(null);
  useEffect(()=>{
    let active=true;
    pluginRequest<Catalog>(account,{action:"list"}).then(data=>{
      if(!active)return;
      setCatalog(data);
      if(data.items.length&&!data.items.some(item=>item.installed))setMine(false);
    }).catch(e=>{if(active)fail(message(e));});
    return ()=>{active=false;};
  },[account]);
  useEffect(()=>{body.current?.scrollTo(0,0);},[page]);
  async function run(work:()=>Promise<void>) {
    if(busy)return;
    setBusy(true);fail("");say("");
    try{await work();} catch(e){fail(message(e));} finally{setBusy(false);}
  }
  function show(next:Page,id=key) {
    setPage(next);select(id);fail("");say("");confirm(false);
  }
  const item=catalog?.items.find(it=>it.id===key);
  function mutate(action:"add"|"remove"|"share"|"delete", extra:Record<string,unknown>={}) {
    if(!item)return;
    void run(async()=>{
      const next=await pluginRequest<Catalog>(account,{action,id:item.id,version:item.version,...extra});
      setCatalog(next);changed();
      if(action==="share"||action==="add"){
        show("detail");say(action==="share"?"공유 설정을 저장했습니다.":"내 플러그인에 추가했습니다.");
      } else {
        show("list");say(action==="delete"?"플러그인을 삭제했습니다.":"내 플러그인에서 제거했습니다.");
      }
    });
  }
  const words=normalize(query).split(/\s+/);
  const items=catalog?.items.filter(it=>(mine?it.installed:!it.owned)&&
    words.every(word=>normalize([it.name,it.description,it.author,kinds[it.kind]].join(" ")).includes(word)))??[];
  const title={list:"플러그인",register:"플러그인 등록",detail:"플러그인 상세",share:"공유 설정"}[page];
  return <Modal title={title} variant={"plugin-library pl-page-"+page} close={close}>
    <div className="panel-body" ref={body}>
      <fieldset disabled={busy} aria-busy={busy}>
        {page!=="list"&&<button className="pl-back" onClick={()=>show(page==="share"?"detail":"list")}>
          <Icon name="undo" size={16}/>{page==="share"?"상세로":"목록으로"}
        </button>}
        {page==="list" && <>
          <div className="pl-line">
            <div className="pl-tabs" role="group" aria-label="플러그인 분류">
              {[true,false].map(tab=><button key={String(tab)} aria-pressed={tab===mine}
                onClick={()=>{setMine(tab);say("");}}>{tab?"내 플러그인":"공유 플러그인"}</button>)}
            </div>
            <button className="primary" onClick={()=>show("register")} disabled={!catalog}><Icon name="plus" size={16}/>플러그인 등록</button>
          </div>
          <label className="search-field"><Icon name="search" size={18}/>
            <input type="search" aria-label="플러그인 검색" placeholder="이름, 설명, 등록자로 검색" value={query}
              onChange={e=>search(e.target.value)}/>
          </label>
          {!catalog?error?<button className="secondary" onClick={()=>void run(async()=>setCatalog(await pluginRequest<Catalog>(account,{action:"list"})))}>다시 불러오기</button>:
            <p role="status">목록을 불러오고 있습니다.</p>:
            !items.length?<div className="pl-empty">
              <Icon name={query?"search":"panel"} size={30}/>
              <b>{query?"일치하는 플러그인이 없습니다.":mine?"내 플러그인이 아직 없습니다.":"공유받은 플러그인이 없습니다."}</b>
              {query?<button className="pl-link" onClick={()=>search("")}>검색어 지우기</button>:mine?
                <button className="pl-link" onClick={()=>setMine(false)}>공유 플러그인 둘러보기 <Icon name="right" size={15}/></button>:
                <span>동료가 나 또는 소속 조직에 공유한 앱이 여기에 표시됩니다.</span>}
            </div>:<div className="pl-grid">
              {items.map(it=><button className="pl-card" key={it.id} aria-label={it.name} onClick={()=>show("detail",it.id)}>
                <PluginBadge kind={it.kind}/>
                <span className="pl-summary"><b>{it.name}</b><small>{it.owned?"내가 등록":it.author} · {kinds[it.kind]} · v{it.version}</small></span>
                <Icon name="right" size={16}/>
                {it.description&&<span className="pl-description">{it.description}</span>}
              </button>)}
            </div>}
        </>}
        {page==="register" && <Register account={account} run={run} created={created=>{
          if(!catalog)return;
          setCatalog({...catalog,items:[created,...catalog.items]});
          setMine(true);search("");show("detail",created.id);changed();say("등록했습니다. 현재 나만 사용할 수 있습니다.");
        }}/>}
        {page==="detail" && item && <>
          <div className="pl-heading">
            <PluginBadge kind={item.kind}/>
            <div><h3>{item.name}</h3><small>{item.owned?"내가 등록":item.author} · {kinds[item.kind]} · v{item.version}</small></div>
          </div>
          {item.description&&<p className="pl-full-description">{item.description}</p>}
          {item.url&&<small>{item.url}</small>}
          <PermissionSummary permissions={item.permissions} installed={item.installed}/>
          {item.installed&&<p>대화창에서 <b>@{item.name}</b> 입력으로도 실행할 수 있습니다.</p>}
          {item.owned&&<div className="pl-line"><span>
            {(item.users?.length||item.orgs?.length)?"동료 "+(item.users?.length??0)+"명 · 조직 "+(item.orgs?.length??0)+"곳에 공유 중":"나만 사용"}
          </span><button className="secondary" onClick={()=>show("share")}><Icon name="people" size={16}/>공유 설정</button></div>}
          {removing?<div className="pl-danger">
            <p>{item.owned?"삭제하면 나와 공유받은 동료 모두 사용할 수 없습니다. 삭제할까요?":"내 플러그인에서 제거할까요?"}</p>
            <div className="pl-actions"><button className="secondary" onClick={()=>confirm(false)}>취소</button>
              <button className="primary" onClick={()=>mutate(item.owned?"delete":"remove")}>{item.owned?"삭제하기":"제거하기"}</button></div>
          </div>:<div className="pl-actions">
            {item.installed?<><button className="pl-text-danger" onClick={()=>confirm(true)}>
              <Icon name="trash" size={16}/>{item.owned?"삭제":"내 플러그인에서 제거"}</button>
              <button className="primary" onClick={()=>launch(item)}><Icon name="chat" size={17}/>대화에서 실행</button></>:
              <button className="primary" onClick={()=>mutate("add",{permissions:item.permissions})}><Icon name="plus" size={16}/>내 플러그인에 추가</button>}
          </div>}
        </>}
        {page==="share"&&item&&catalog&&<Share account={account} item={item} catalog={catalog}
          save={(users,orgs)=>mutate("share",{users,orgs})}/>}
      </fieldset>
      {busy&&<p role="status" className="pl-feedback">처리 중…</p>}
      {notice&&<p role="status" className="pl-feedback">{notice}</p>}
      {error&&<p role="alert" className="pl-feedback">{error}</p>}
    </div>
  </Modal>;
}
