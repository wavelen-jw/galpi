import {ToolMark} from "./ToolMark";
import {useEffect, useMemo, useRef, useState} from "react";
import {Icon, Modal, useAction} from "./ui";
import {compilation,type NativePlugin} from "./nativePlugin";
import {recentWork} from "./pluginDraft";
import {PluginData} from "./PluginData";
import {PluginGuide} from "./PluginGuide";
import {PluginFrame} from "./PluginFrame";
import {blockedNotice,pluginRequest,usePluginLaunch,usePluginWatch,type PluginTicket} from "./PluginService";
import {permissionHelp, pluginPermissions} from "./pluginPermissions";
import {expanded, kinds, PermissionDiff, PluginVersions} from "./PluginVersions";
import {Compatibility,EditionCompatibility} from "./PluginCompatibility";
import "./pluginLibrary.css";

type Edition = {
  name:string; short?:string; description:string; kind:"html"|"zip"|"url"; url?:string; version:number; permissions:string[];blocked?:boolean;
};
export type Version = Edition & {notes:string;created:number};
export type PluginItem = Edition & {
  id:string; owned:boolean; installed:boolean; workKey?:string; workUpdated?:number; author:string; users?:string[]; orgs?:string[];
  latest:number; versions:Version[]; direct:boolean; marketVersion?:number;
};
type ServiceChoice = {name:string;url:string;login:boolean};
type Catalog = {native?:NativePlugin[];directPolicy?:"org"|"market";items:PluginItem[]; accounts:Record<string,string>; orgs:string[];services?:ServiceChoice[]};
export type LibraryEntry={action:"manage"|"register"|"preview"|"added";id?:string;version:number};
type LibraryProps = {account:string;entry?:LibraryEntry; close:()=>void; launch:(item:PluginItem|NativePlugin)=>void; changed:()=>void};
type Run = (work:()=>Promise<void>)=>Promise<void>;
type Page = "list"|"register"|"detail"|"share"|"publish"|"versions"|"data";
const updates = (item:PluginItem)=>item.installed&&item.latest>item.version&&item.versions.some(v=>v.version===item.latest&&!v.blocked);
const sharing = (item:PluginItem)=>!!item.marketVersion||!!item.users?.length||!!item.orgs?.length;
const filters = {
  "전체":()=>true,
  "내가 등록":(item:PluginItem)=>item.owned,
  "공유 중":sharing,
  "추가한 앱":(item:PluginItem)=>item.installed&&!item.owned,
  "추가 전":(item:PluginItem)=>!item.installed,
  "업데이트":updates,
};
type Filter = keyof typeof filters;
const ownedFilters:Filter[]=["전체","내가 등록","공유 중","추가한 앱","업데이트"];
const sharedFilters:Filter[]=["전체","추가 전","추가한 앱","업데이트"];
const message = (e:unknown)=>e instanceof Error ? e.message : "처리하지 못했습니다. 다시 시도해 주세요.";
const normalize = (s:string)=>s.normalize("NFKC").toLowerCase().trim();
const toggle = (items:string[], id:string)=>items.includes(id)?items.filter(i=>i!==id):[...items,id];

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
        <p>온AI 연계 권한이 필요하지 않습니다. 앱은 분리된 화면에서 실행됩니다.</p>}
    </div>
  </div>;
}

function releasePreview(account:string,run:string) {
  if(run)void pluginRequest(account,{action:"release",run}).catch(()=>{ /* Tickets also expire on the server. */ });
}

function StoredPreview({account,item}:{account:string;item:PluginItem}){
  const connection=usePluginLaunch(account);
  const [preview,setPreview]=useState<PluginTicket>();
  const [error,fail]=useState("");
  const [retry,reload]=useState(0);
  const launch=useAction(connection.launch);
  usePluginWatch(account,preview?.run,(_,blocked)=>{
    setPreview(undefined);
    fail(blocked?blockedNotice:"미리보기가 종료됐습니다. 버전과 이용 권한을 다시 확인하세요.");
  });
  useEffect(()=>{
    let active=true,run="";
    void launch({action:"preview-release",id:item.id,version:item.version}).then(result=>{
      if(!active){if(result)releasePreview(account,result.run);return;}
      if(!result){fail("내부 서비스 연결을 취소했습니다.");return;}
      run=result.run;
      setPreview(result);
    }).catch(e=>{if(active)fail(message(e));});
    return ()=>{active=false;releasePreview(account,run);};
  },[account,item.id,item.version,launch,retry]);
  return <section className="pl-stack" aria-label="등록된 앱 미리보기">
    <small>미리보기에서는 온AI 연계와 임시저장을 사용하지 않습니다. 내부 서비스에는 조회 요청만 가능합니다.</small>
    {connection.dialog}
    {preview?<div className="pl-preview">
      <PluginFrame key={preview.run} {...preview} account={account} preview title={item.name+" 미리보기"}/>
    </div>:error?<div className="pl-line"><small role="alert">{error}</small>
      <button className="secondary" onClick={()=>{fail("");reload(v=>v+1);}}>다시 시도</button></div>:
      <small role="status">미리보기를 여는 중입니다…</small>}
    {preview&&<Compatibility issues={preview.issues} restoreScope={preview.restoreScope}/>}
  </section>;
}

function Register({account,item,services=[],run,created}:{
  account:string;item?:PluginItem;services?:ServiceChoice[];run:Run;created:(item:PluginItem)=>void
}) {
  const [name,setName]=useState(item?.name??"");
  const [short,setShort]=useState(item?.short??"");
  const [description,describe]=useState(item?.description??"");
  const [notes,setNotes]=useState("");
  const [approved,approve]=useState(false);
  const [remote,setRemote]=useState(item?.kind==="url");
  const [url,setUrl]=useState(item?.url??"");
  const service=services.find(option=>option.url===url.trim());
  const [file,setFile]=useState<File>();
  const [preview,setPreview]=useState<PluginTicket>();
  const connection=usePluginLaunch(account);
  const ticket=useRef("");
  const mounted=useRef(false);
  useEffect(()=>{
    mounted.current=true;
    return ()=>{
      mounted.current=false;
      releasePreview(account,ticket.current);
      ticket.current="";
    };
  },[account]);
  const [permissions,setPermissions]=useState<string[]>(item?.permissions??[]);
  const extra=item&&expanded(item.permissions,permissions);
  function resetPreview(){
    releasePreview(account,ticket.current);
    ticket.current="";
    setPreview(undefined);approve(false);
  }
  const kind=remote?"url":file?.name.toLowerCase().endsWith(".zip")?"zip":"html";
  const source=remote?url.trim().startsWith("https://"):!!file;
  function request(action:"preview"|"create") {
    void run(async()=>{
      const body=new FormData();
      if(item&&action==="create"){
        body.set("action","publish");
        body.set("id",item.id);
        body.set("version",String(item.version));
        body.set("latest",String(item.latest));
        body.set("notes",notes.trim());
        if(extra&&approved)body.set("confirm","true");
      }else body.set("action",action);
      body.set("name",name.trim());
      body.set("short",short.trim());
      body.set("description",description.trim());
      body.set("kind",kind);
      body.set("permissions",JSON.stringify([...permissions].sort()));
      if (remote) body.set("url",url.trim());
      else if (file) body.set("file",file);
      if(action==="create") created(await pluginRequest<PluginItem>(account,body));
      else {
        const next=await connection.launch(body);
        if(!next)return;
        if(!mounted.current)return releasePreview(account,next.run);
        releasePreview(account,ticket.current);
        ticket.current=next.run;
        setPreview(next);
      }
    });
  }
  return <div className="pl-registration">
    <section className="pl-stack">
      {item&&<small>설치된 v{item.version}의 설정을 불러왔습니다. 새 앱을 미리 보고 v{item.latest+1}로 등록하세요.</small>}
      <PluginGuide account={account} remote={remote} permissions={permissions}/>
      <div className="pl-tabs" role="group" aria-label="등록 방식">
        {[false,true].map(isURL=><button type="button" key={String(isURL)} aria-pressed={remote===isURL}
          onClick={()=>{if(isURL!==remote){setRemote(isURL);resetPreview();setFile(undefined);}}}>
          {isURL?"내부 서비스 URL":"HTML·ZIP 파일"}
        </button>)}
      </div>
      {remote?<>
        {!!services.length&&<label className="pl-field">허용된 내부 서비스
          <select aria-label="허용된 내부 서비스" value={service?.url??""} onChange={e=>{
            const target=services.find(option=>option.url===e.target.value);
            if(target&&(!name.trim()||(!item&&name===service?.name.slice(0,60))))setName(target.name.slice(0,60));
            setUrl(e.target.value);resetPreview();
          }}>
            <option value="">주소 직접 입력</option>
            {services.map(option=><option key={option.url} value={option.url}>
              {option.name} · {option.login?"개인 로그인":"로그인 없이 연결"}
            </option>)}
          </select>
        </label>}
        <label className="pl-field">내부 서비스 주소
          <input type="url" aria-label="내부 서비스 주소" value={url} placeholder="https://…" onChange={e=>{setUrl(e.target.value);resetPreview();}}/>
          <small>허용된 내부 HTTPS 주소만 입력하세요. 본인 인증이 필요하면 미리보기와 실행 시 별도로 로그인합니다.</small>
        </label>
      </>:<label className="pl-field">플러그인 파일
        <input type="file" aria-label="플러그인 파일" accept=".htm,.html,.zip" onChange={e=>{
          const next=e.target.files?.[0];
          setFile(next);resetPreview();
          if(next && (!name || name===file?.name.replace(/\.[^.]+$/,"").slice(0,60))) setName(next.name.replace(/\.[^.]+$/,"").slice(0,60));
        }}/>
        <small>HTML 한 개 또는 index.html이 포함된 ZIP을 선택하세요. 최대 8 MiB까지 등록할 수 있습니다. 개인정보와 인증키는 파일에서 빼 주세요.</small>
      </label>}
      <label className="pl-field">플러그인 이름
        <input aria-label="플러그인 이름" maxLength={60} placeholder="예) 행사 좌석 배치" value={name} onChange={e=>setName(e.target.value)}/>
      </label>
      <label className="pl-field">짧은 설명
        <input aria-label="짧은 설명" maxLength={30} value={short} onChange={e=>setShort(e.target.value)}
          placeholder="예) 참석자 명단으로 좌석 배치표 만들기"/>
        <small>채팅창 ＋ 메뉴와 마켓 목록에 표시됩니다. 선택 사항 · {short.length}/30자</small>
      </label>
      <label className="pl-field">설명
        <textarea aria-label="설명" maxLength={500} rows={3} value={description} onChange={e=>describe(e.target.value)}
          placeholder="어떤 업무에 쓰는 앱인지 적어 주세요."/>
      </label>
      {item&&<label className="pl-field">변경 내용
        <textarea aria-label="변경 내용" maxLength={500} rows={2} value={notes} onChange={e=>setNotes(e.target.value)}
          placeholder="동료가 업데이트 전에 확인할 변경 사항을 적어 주세요."/>
      </label>}
      <div className="pl-permissions" role="group" aria-label="온AI 연계 권한">
        <b>온AI 연계 권한 <small>선택 사항</small></b>
        <small>앱에 필요한 기능만 선택하세요. 미리보기에서는 온AI 연계가 꺼져 있습니다.</small>
        <div className="pl-grant-options">
          {Object.entries(pluginPermissions).map(([key,label])=><label key={key} title={permissionHelp[key]}>
            <input type="checkbox" aria-label={label} checked={permissions.includes(key)}
              onChange={()=>{setPermissions(toggle(permissions,key));approve(false);}}/>{label}
          </label>)}
        </div>
      </div>
      {item&&<PermissionDiff before={item.permissions} after={permissions} checked={approved} change={approve}/>}
      {preview&&<Compatibility key={preview.run} issues={preview.issues} restoreScope={preview.restoreScope}/>}
      <div className="pl-actions">
        <button className="secondary" disabled={!source} onClick={()=>request("preview")}>
          {preview?"미리보기 새로고침":"미리보기"}
        </button>
        <button className="primary" disabled={!preview||!name.trim()||(extra&&!approved)} onClick={()=>request("create")}>
          {item?"새 버전 등록":"등록하기"}
        </button>
      </div>
      <small>{item?"직접 공유한 동료는 등록 후 업데이트를 선택할 수 있습니다. 마켓에 공개하려면 업무도구에서 게시 변경을 신청하세요.":"미리보기에서 호환성을 자동으로 점검합니다. 등록하면 나만 사용할 수 있습니다. 공유 대상은 등록 후에 선택하세요."}</small>
    </section>
    {connection.dialog}
    <section className="pl-preview" aria-label="미리보기">
      {preview?<PluginFrame key={preview.run} {...preview} account={account} preview title={name||"플러그인 미리보기"}/>:
        <div className="pl-empty"><Icon name="panel" size={32}/><b>미리보기</b>앱을 선택하고 미리보기를 눌러 동작을 확인하세요.</div>}
    </section>
  </div>;
}

export function ShareTargets({account,item,catalog,save,bundle=false,held=false}:{
  account:string;item:Pick<PluginItem,"name"|"users"|"orgs">;catalog:Pick<Catalog,"accounts"|"orgs"|"directPolicy">;
  save:(users:string[],orgs:string[])=>void;bundle?:boolean;held?:boolean;
}) {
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
    <p>{bundle?"업무 이름과 설명을 공유합니다. 구성 도구는 각자 접근 권한이 있을 때만 보입니다. 개인 작업은 공유되지 않습니다.":
      "직접 공유한 동료는 최신 버전과 이후 업데이트를 본인 권한으로 이용합니다. 앱 패키지 또는 내부 주소를 공유하며 내 대화와 저장값은 전달하지 않습니다. 마켓 게시와 심사는 별도로 관리합니다."}</p>
    {!bundle && catalog.directPolicy && <p className="pl-info" role="status">{catalog.directPolicy==="market"?
      "직접 공유가 중지됐습니다. 업무도구에서 마켓 게시를 신청하세요. 기존 대상을 해제할 수 있습니다.":
      "같은 기관 안에서 직접 공유할 수 있습니다. 다른 기관에 대한 기존 공유는 중지됩니다."}</p>}
    {held&&<p role="status">최신 버전이 긴급 차단되어 기존 대상만 해제할 수 있습니다.</p>}
    <label className="search-field"><Icon name="search" size={17}/>
      <input type="search" aria-label="대상 검색" maxLength={80} placeholder="동료 이름 또는 조직 검색" value={query}
        onChange={e=>{if(term!==e.target.value.trim()) setResults(undefined);search(e.target.value);}}/>
    </label>
    <div className="pl-directory">
      <b>동료</b>
      {term && results===null?<small role="alert">동료를 찾을 수 없습니다. 다시 검색해 주세요.</small>:
        term && !results?<small role="status">검색 중…</small>:!people.length?<small>{term?"일치하는 동료가 없습니다.":"동료 이름을 입력해 검색하세요."}</small>:null}
      {people.map(id=><label key={id}><input type="checkbox" checked={users.includes(id)} disabled={held&&!item.users?.includes(id)}
        onChange={()=>setUsers(toggle(users,id))}/>{labels[id]||"선택한 동료"}</label>)}
      {!!organizations.length && <b>조직 전체</b>}
      {organizations.map(org=><label key={org}><input type="checkbox" checked={orgs.includes(org)} disabled={held&&!item.orgs?.includes(org)}
        onChange={()=>setOrgs(toggle(orgs,org))}/>{org}</label>)}
    </div>
    <div className="pl-line">
      <b>{users.length||orgs.length?"동료 "+users.length+"명 · 조직 "+orgs.length+"곳":"직접 공유 대상 없음"}</b>
      {(!!users.length||!!orgs.length)&&<button className="pl-link" onClick={()=>{setUsers([]);setOrgs([]);}}>모두 해제</button>}
    </div>
    {(!!users.length||!!orgs.length)&&<div className="pl-selections">
      {users.map(id=><button key={id} onClick={()=>setUsers(toggle(users,id))}>{labels[id]||"선택한 동료"}<Icon name="cross" size={14}/></button>)}
      {orgs.map(org=><button key={org} onClick={()=>setOrgs(toggle(orgs,org))}>{org} 전체<Icon name="cross" size={14}/></button>)}
    </div>}
    {(item.users?.some(id=>!users.includes(id))||item.orgs?.some(org=>!orgs.includes(org)))&&
      <div className="pl-info" role="status"><p>{bundle?"선택에서 뺀 동료는 직접 공유로 묶음을 열 수 없습니다. 마켓 게시와 각자 추가한 도구는 유지됩니다.":
        "해제해도 마켓 등 다른 경로에서 허용한 버전은 계속 사용할 수 있습니다. 각자 저장한 값은 본인의 ‘내 저장 데이터’에 남습니다."}</p></div>}
    <div className="pl-actions"><button className="primary" onClick={()=>save(users,orgs)}>공유 저장</button></div>
  </div>;
}

export function PluginLibrary(props:LibraryProps) {
  return <LibrarySession key={props.account} {...props}/>;
}

function LibrarySession({account,entry,close,launch,changed}:LibraryProps) {
  const [catalog,setCatalog]=useState<Catalog>();
  const [preview,setPreview]=useState(false);
  const [page,setPage]=useState<Page>("list");
  const [key,select]=useState("");
  const [query,search]=useState("");
  const [mine,setMine]=useState(true);
  const [filter,setFilter]=useState<Filter|"이어서 작업">("전체");
  const recent=useMemo(()=>recentWork(account),[account,catalog,page]);
  const stamp=(app:PluginItem)=>app.installed&&app.workKey?Math.max(app.workUpdated??0,recent.get(app.workKey)??0):0;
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
      if(data.items.length&&!data.native?.length&&!data.items.some(item=>item.installed))setMine(false);
      if(entry?.action==="register")setPage("register");
      else if(entry?.id){
        const app=data.items.find(item=>item.id===entry.id);
        if(!app||entry.action==="preview"&&((app.installed&&app.version!==entry.version)||
            !app.versions.some(v=>v.version===entry.version))){
          fail("사용할 수 없는 플러그인입니다. 게시 상태와 이용 권한을 확인하세요.");
          return;
        }
        select(app.id);setPage("detail");setMine(app.installed);
        if(entry.action==="preview")setPreview(true);
        if(entry.action==="added")say("내 플러그인에 추가했습니다.");
      }
    }).catch(e=>{if(active)fail(message(e));});
    return ()=>{active=false;};
  },[account,entry]);
  useEffect(()=>{body.current?.scrollTo(0,0);},[page]);
  async function run(work:()=>Promise<void>) {
    if(busy)return;
    setBusy(true);fail("");say("");
    try{await work();} catch(e){fail(message(e));} finally{setBusy(false);}
  }
  function show(next:Page,id=key) {
    setPage(next);select(id);fail("");say("");confirm(false);setPreview(false);
  }
  const selected=catalog?.items.find(it=>it.id===key);
  const offered=preview&&entry?.id===key&&!selected?.installed?selected?.versions.find(v=>v.version===entry.version):undefined;
  const item=offered&&selected?{...selected,url:undefined,...offered}:selected;
  function mutate(action:"add"|"remove"|"share"|"delete"|"switch"|"restore", extra:Record<string,unknown>={}) {
    if(!item)return;
    void run(async()=>{
      const next=await pluginRequest<Catalog>(account,{action,id:item.id,version:item.version,latest:item.latest,...extra});
      setCatalog({...next,native:catalog?.native,services:next.services??catalog?.services});changed();
      if(action==="delete"||action==="remove"){
        show("list");say(action==="delete"?"플러그인을 삭제했습니다.":"내 플러그인에서 제거했습니다.");
      } else {
        show("detail");say({
          share:"공유 설정을 저장했습니다.",add:"내 플러그인에 추가했습니다.",
          switch:"선택한 버전으로 변경했습니다.",restore:"이전 버전을 복원해 새 버전으로 등록했습니다.",
        }[action]);
      }
    });
  }
  const words=normalize(query).split(/\s+/);
  const tabItems=catalog?.items.filter(it=>mine?it.installed:it.direct)??[];
  const native=mine?catalog?.native?.filter(compilation)??[]:[];
  const included=(label:string)=>label==="전체"||label==="추가한 앱";
  const builtins=included(filter)?native.filter(it=>{
    const text=normalize([it.name,it.short,it.description,it.author,"온AI","갈피",...it.tags].join(" "));
    return words.every(word=>text.includes(word));
  }):[];
  const items=tabItems.filter(it=>{
    if(filter==="이어서 작업"?!stamp(it):!filters[filter](it))return false;
    const latest=it.versions.find(v=>v.version===it.latest);
    const text=normalize([it.name,it.short,it.description,it.author,kinds[it.kind],latest?.name,latest?.short,latest?.description].join(" "));
    return words.every(word=>text.includes(word));
  });
  if(filter==="이어서 작업")items.sort((a,b)=>stamp(b)-stamp(a));
  const title={list:"플러그인",register:"플러그인 등록",detail:"플러그인 상세",share:"공유 설정",
    publish:"새 버전 등록",versions:"버전 관리",data:"내 저장 데이터"}[page];
  const nested=page==="share"||page==="versions"||page==="publish";
  const current=item?.versions.find(v=>v.version===item.version);
  return <Modal title={title} variant={"plugin-library pl-page-"+page} close={close}>
    <div className="panel-body" ref={body}>
      <fieldset disabled={busy} aria-busy={busy}>
        {page==="data"&&<PluginData account={account} back={()=>show("list")} changed={changed}/>}
        {page!=="list"&&page!=="data"&&<button className="pl-back" onClick={()=>show(nested?"detail":"list")}>
          <Icon name="undo" size={16}/>{nested?"상세로":"목록으로"}
        </button>}
        {page==="list" && <>
          <div className="pl-line">
            <div className="pl-tabs" role="group" aria-label="플러그인 분류">
              {[true,false].map(tab=><button key={String(tab)} aria-pressed={tab===mine}
                onClick={()=>{setMine(tab);setFilter("전체");say("");}}>{tab?"내 플러그인":"공유 플러그인"}</button>)}
            </div>
            <div className="pl-library-buttons">
              <button className="secondary" onClick={()=>show("data")}><Icon name="archive" size={16}/>내 저장 데이터</button>
              <button className="primary" onClick={()=>show("register")} disabled={!catalog}><Icon name="plus" size={16}/>플러그인 등록</button>
            </div>
          </div>
          <label className="search-field"><Icon name="search" size={18}/>
            <input type="search" aria-label="플러그인 검색" placeholder="이름, 설명, 등록자로 검색" value={query}
              onChange={e=>search(e.target.value)}/>
          </label>
          {catalog&&<div className="pl-line">
            <div className="pl-filters" role="group" aria-label="목록 필터">
              {mine&&(tabItems.some(stamp)||filter==="이어서 작업")&&<button aria-label="이어서 작업"
                aria-pressed={filter==="이어서 작업"} onClick={()=>setFilter("이어서 작업")}>
                이어서 작업 <span>{tabItems.filter(stamp).length}</span></button>}
              {(mine?ownedFilters:sharedFilters).map(label=><button key={label} aria-label={label} aria-pressed={filter===label}
                onClick={()=>setFilter(label)}>{label} <span>{tabItems.filter(filters[label]).length+(included(label)?native.length:0)}</span></button>)}
            </div>
            <button className="icon-btn" aria-label="목록 새로고침" title="목록 새로고침" onClick={()=>void run(async()=>{
              setCatalog(await pluginRequest<Catalog>(account,{action:"list"}));changed();say("목록을 새로고침했습니다.");
            })}><Icon name="refresh" size={17}/></button>
          </div>}
          {!catalog?error?<button className="secondary" onClick={()=>void run(async()=>setCatalog(await pluginRequest<Catalog>(account,{action:"list"})))}>다시 불러오기</button>:
            <p role="status">목록을 불러오고 있습니다.</p>:
            !items.length&&!builtins.length?<div className="pl-empty">
              <Icon name={query?"search":"panel"} size={30}/>
              <b>{query||filter!=="전체"?"일치하는 플러그인이 없습니다.":mine?"내 플러그인이 아직 없습니다.":"공유받은 플러그인이 없습니다."}</b>
              {query||filter!=="전체"?<button className="pl-link" onClick={()=>{search("");setFilter("전체");}}>검색 조건 지우기</button>:mine?
                <button className="pl-link" onClick={()=>setMine(false)}>공유 플러그인 둘러보기 <Icon name="right" size={15}/></button>:
                <span>동료가 나 또는 소속 조직에 공유한 앱이 여기에 표시됩니다.</span>}
            </div>:<div className="pl-grid">
              {builtins.map(it=><button className="pl-card" key={it.id} aria-label={it.name} onClick={()=>launch(it)}>
                <ToolMark kind="plugin" name={it.name}/>
                <span className="pl-summary"><b>{it.name}</b><small>직접 실행</small></span>
                <Icon name="right" size={16}/>
                <span className="pl-description">{it.description}</span>
              </button>)}
              {items.map(it=><button className="pl-card" key={it.id} aria-label={it.name} onClick={()=>show("detail",it.id)}>
                <ToolMark kind="plugin" name={it.name}/>
                <span className="pl-summary"><b>{it.name}</b><small>{it.owned&&"내가 등록 · "}{kinds[it.kind]} · v{it.version}</small></span>
                <Icon name="right" size={16}/>
                {it.description&&<span className="pl-description">{it.description}</span>}
                <span className="pl-tags">
                  <span>{it.owned?(sharing(it)?"공유 중":"나만 사용"):(it.installed?"추가됨":"추가 전")}</span>
                  {it.blocked&&<strong>긴급 차단</strong>}
                  {!!stamp(it)&&<strong>{it.workUpdated?"계정에 저장":"이 탭에 임시저장"}</strong>}
                  {updates(it)&&<strong>v{it.latest} 업데이트</strong>}
                </span>
              </button>)}
            </div>}
        </>}
        {(page==="register"||page==="publish") && <Register account={account} services={catalog?.services} item={page==="publish"?item:undefined} run={run} created={created=>{
          if(!catalog)return;
          setCatalog({...catalog,items:[created,...catalog.items.filter(it=>it.id!==created.id)]});
          setMine(true);setFilter("전체");search("");show("detail",created.id);changed();
          say(page==="publish"?"새 버전을 등록했습니다. 마켓 게시 상태는 유지됩니다.":"등록했습니다. 현재 나만 사용할 수 있습니다.");
        }}/>}
        {page==="versions"&&item&&<PluginVersions account={account} item={item}
          keep={()=>{show("detail");if(!item.blocked)say("v"+item.version+"을 계속 사용합니다.");}} change={mutate}/>}
        {page==="detail" && item && <>
          <div className="pl-heading">
            <ToolMark kind="plugin" name={item.name}/>
            <div><h3>{item.name}</h3><small>{item.owned?"내가 등록":item.author} · {kinds[item.kind]} · v{item.version}</small></div>
          </div>
          {item.short&&<p className="pl-full-description">{item.short}</p>}
          {item.description&&<p className="pl-full-description">{item.description}</p>}
          {item.marketVersion&&<small>업무도구 마켓 게시 중 · v{item.marketVersion}</small>}
          {item.blocked?<div role="status" className="pl-danger"><p>{blockedNotice}</p>
            <button className="secondary" onClick={()=>show("data")}>내 저장 데이터</button></div>:
            preview?<StoredPreview account={account} item={item}/>:<EditionCompatibility account={account} id={item.id} version={item.version}/>}
          {item.url&&<small>{item.url}<br/>내부 서비스가 로그인을 요구하면 각자 본인 계정으로 연결합니다.</small>}
          {current?.notes&&<p className="pl-full-description"><b>v{current.version} 변경 내용</b>{"\n"}{current.notes}</p>}
          {item.installed&&(item.owned||item.versions.length>1)&&<div className="pl-line pl-version-tools">
            {updates(item)&&<strong>v{item.latest} 업데이트 가능</strong>}
            {item.versions.length>1&&<button className="secondary" onClick={()=>show("versions")}>
              <Icon name="clock" size={16}/>{updates(item)?"업데이트 검토":"버전 관리"}</button>}
            {item.owned&&<button className="secondary" onClick={()=>show("publish")}>
              <Icon name="plus" size={16}/>새 버전 등록</button>}
          </div>}
          <PermissionSummary permissions={item.permissions} installed={item.installed}/>
          {!item.blocked&&!!stamp(item)&&<p className="pl-info">{item.workUpdated?"계정에":"이 탭에"} 저장한 작업이 있습니다. 대화에서 실행하고{item.kind==="url"?" 같은 서비스 계정으로 연결한 뒤":""}{item.workUpdated?" 이어서 작업에서":""} 복원하세요.</p>}
          {item.installed&&!item.blocked&&<p>대화창에서 <b>@{item.name}</b> 입력으로도 실행할 수 있습니다.</p>}
          {item.owned&&<div className="pl-line"><span>
            {(item.users?.length||item.orgs?.length)?"동료 "+(item.users?.length??0)+"명 · 조직 "+(item.orgs?.length??0)+"곳에 직접 공유 중":item.marketVersion?"직접 공유 없음":"나만 사용"}
          </span><button className="secondary" onClick={()=>show("share")}><Icon name="people" size={16}/>공유 설정</button></div>}
          {removing?<div className="pl-danger">
            <p>{item.owned?"삭제하면 나와 공유받은 동료 모두 이 앱을 실행할 수 없습니다. 각자 저장한 값은 본인의 ‘내 저장 데이터’에 남습니다. 삭제할까요?":"저장한 값은 ‘내 저장 데이터’에 남습니다. 이 앱을 내 플러그인에서 제거할까요?"}</p>
            <div className="pl-actions"><button className="secondary" onClick={()=>confirm(false)}>취소</button>
              <button className="primary" onClick={()=>mutate(item.owned?"delete":"remove")}>{item.owned?"삭제하기":"제거하기"}</button></div>
          </div>:<div className="pl-actions">
            {!item.blocked&&!preview&&<button className="secondary" onClick={()=>{setPreview(true);body.current?.scrollTo(0,0);}}>미리보기</button>}
            {item.installed?<><button className="pl-text-danger" onClick={()=>confirm(true)}>
              <Icon name="trash" size={16}/>{item.owned?"삭제":"내 플러그인에서 제거"}</button>
              {!item.blocked&&<button className="primary" onClick={()=>launch(item)}><Icon name="chat" size={17}/>대화에서 실행</button>}</>:
              !item.blocked&&<button className="primary" onClick={()=>mutate("add",{permissions:item.permissions})}><Icon name="plus" size={16}/>내 플러그인에 추가</button>}
          </div>}
        </>}
        {page==="share"&&item&&catalog&&<ShareTargets account={account} item={item} catalog={catalog}
          held={item.versions.some(v=>v.version===item.latest&&v.blocked)}
          save={(users,orgs)=>mutate("share",{users,orgs})}/>}
      </fieldset>
      {busy&&<p role="status" className="pl-feedback">처리 중…</p>}
      {notice&&<p role="status" className="pl-feedback">{notice}</p>}
      {error&&<p role="alert" className="pl-feedback">{error}</p>}
    </div>
  </Modal>;
}
