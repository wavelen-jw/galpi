import {useTextLimit} from "./useTextLimit";
import {compilation} from "./nativePlugin";
import {SkillControls} from "./SkillControls";
import {useId,useEffect,useLayoutEffect,useRef,useState} from "react";
import {MarketExamples} from "./MarketExamples";
import {Icon,Modal,Popover,useAction} from "./ui";
import {recentWork} from "./pluginDraft";
import {permissionHelp,pluginPermissions} from "./pluginPermissions";
import {ShareTargets} from "./PluginLibrary";
import {EditionCompatibility} from "./PluginCompatibility";
import {MarketNotifications,ReviewStatus,SubmissionBoard,statuses,version,type MarketNotice} from "./MarketActivity";
import {BundleAdd,BundleEditor,BundleMembers,Badge,labels,identity,type Reference} from "./ToolBundle";
import {AutoMarketSettings,type AutoSources,type SourceGroup} from "./AutoSources";
import {marketRequest} from "./marketRequest";
import "./toolMarket.css";

export type Kind="agent"|"skill"|"plugin"|"connector"|"bundle";
type Scope="org"|"all";
export type MarketItem={
  kind:Kind;id:string;name:string;description:string;author:string;version:string;
  owned:boolean;installed:boolean;direct:boolean;published:boolean;builtin?:boolean;available:boolean;
  tags:string[];operation?:string|null;aliases?:string[];short?:string;field:string;fields?:string[];showcase?:string;example:string;permissions:string[];conditions:string[];materials:string[];
  scope?:Scope;org?:string;status?:"private"|"public"|"pending"|"stopped"|"rejected"|"outdated";
  live?:{version:string;scope:Scope;org:string};reviewVersion?:string;
  feedback?:string;draftChanged?:boolean;sharing?:boolean;privateOnly?:boolean;
  latest?:string;workKey?:string;workUpdated?:number|null;revision:number;
  uses:number;users:number;popularity:number;recommended:boolean;pinned:boolean;created:number;marketVersion?:string;
  exampleRows?:{id:string;task:string;text:string}[];
  sourceGroup?:SourceGroup;features?:{id:string;name:string}[];
  removed?:boolean;updatedEdition?:boolean;automatic?:boolean;
  questions?:string[];suggestions?:string[];requiresLogin?:boolean;authLabel?:string;blocked?:boolean;
  members?:(Reference|null)[];shareUsers?:string[];shareOrgs?:string[];shareRevision?:number;
  sharedForm?:{id:string;fields:number};
  assetChoices?:{id:string;name:string;selected:boolean}[];
};
type Catalog={fieldCounts?:Record<string,number>;total?:number;offset?:number;pageSize?:number;criteria?:string;detail?:MarketItem;marketDuty?:string;reviewRequired?:string[];toolBundles?:boolean;bundleAccounts?:Record<string,string>;bundleOrgs?:string[];items:MarketItem[];fields:string[];org:string;approval:boolean;approvalAll:boolean;admin:boolean;
  bundleConnectors?:MarketItem[];notifications?:MarketNotice[];unread?:number};
type Action="register"|"manage"|"preview"|"run"|"apply"|"query"|"add";
export type ToolActionItem=Pick<MarketItem,"kind"|"id"|"version"|"builtin"|"operation"|"features">&{permissions?:string[]};
type Props={mergeBlock?:string;docked?:boolean;account:string;model:string;workspace:string;close:()=>void;skills:boolean;
  automatic?:AutoSources;entry?:{bundle:string;plugin?:string;notifications?:boolean};
  skillQuery?:string;collections?:(agent:"form-fill"|"collection"|"weekly-report")=>void;
  start:(question:string,bundle:string)=>void;
  onAction:(action:Action,kind:Kind,item?:ToolActionItem,example?:string)=>void};
type Origin="list"|"manage"|"notifications";
type Page=Origin|"addSelected"|"create"|"edit"|"share"|"remove"|"detail"|"publish"|"stop"|"report";
const headings={notifications:"마켓 알림",addSelected:"도구 선택 및 권한 확인",create:"묶음 만들기",edit:"묶음 편집",share:"직접 공유",remove:"묶음 삭제",list:"업무도구",detail:"도구 상세",manage:"등록·관리",publish:"마켓에 게시",stop:"게시 중지",report:"도구 신고"};
const tabs=["둘러보기","내 도구","공유받음","나만 사용"] as const;
const orders=["기본순","인기순","추천","신규순"] as const;
const kinds:Kind[]=["skill","agent","plugin","connector","bundle"];
const empty={agent:"문서 취합이나 주간업무보고처럼 여러 단계의 업무를 이어서 진행합니다.",bundle:"같은 업무에 필요한 도구를 한곳에서 확인합니다.",skill:"AI가 작성 지침과 참고자료를 바탕으로 답변합니다.",plugin:"파일 합치기 같은 업무용 앱을 열어 직접 작업합니다.",connector:"자료를 검색하고 원문과 출처를 확인합니다."};
const areas=(item:MarketItem)=>item.fields??[item.field];
const compact=(s:string)=>s.normalize("NFKC").toLowerCase().replace(/\s/g,"");
const mine=(it:MarketItem)=>it.installed||(!it.removed&&it.owned);
const newer=(it:MarketItem)=>it.latest && it.latest!==it.version;
const audience=(it:MarketItem)=>(it.live??it).scope==="org"?"기관 마켓":"전체 마켓";
const scopeName=(it:{scope?:Scope;org?:string})=>it.scope==="org"?it.org:"온AI 전체";
function matches(item:MarketItem,words:string[]){
  if(!words.length)return true;
  const text=[item.name,item.description,item.author,...item.tags,...(item.aliases??[]),item.short||"",item.example||"",...(item.exampleRows?.map(r=>r.task)??[]),...areas(item),labels[item.kind]]
    .map(compact).join("\n");
  return words.every(word=>text.includes(word));
}
// Bundles refer to individual operations, including the first id of a group.
function bundleItems(catalog:Catalog) {
  return catalog.bundleConnectors?catalog.items.filter(item=>!item.sourceGroup).concat(catalog.bundleConnectors):catalog.items;
}
function catalogItem(catalog:Catalog|undefined,key:string,member:string) {
  if(!catalog||!key)return;
  if(member&&key.startsWith("connector/"))return bundleItems(catalog).find(item=>identity(item)===key);
  if(catalog.detail&&identity(catalog.detail)===key)return catalog.detail;
  return catalog.items.find(item=>identity(item)===key);
}
function queryName(name:string) {
  const label=name.split(" · ").pop()||name;
  return /조회$|찾기$/.test(label)?label:label+" 조회";
}
const agentSummary:Record<string,string>={
  "form-fill":"한글 서식과 참고자료로 제출용 초안 작성",
  collection:"부서별 제출 요청부터 집계와 종합보고까지",
  "weekly-report":"개인 계획을 모아 매주 부서별 보고서 작성"
};
function summary(item:MarketItem){
  if(item.kind==="agent"&&item.builtin)return agentSummary[item.id]||item.description;
  if(item.sourceGroup==="data")return "공공데이터포털에서 자료 찾기";
  return item.short?.trim()||item.description.trim()||empty[item.kind];
}

function CardState({item,continued}:{item:MarketItem;continued:boolean}){
  const state=item.blocked?"이용 차단":!item.available?"이용 조건 확인":
    item.updatedEdition||newer(item)?"새 버전":continued?"이어서 작업":
    item.requiresLogin?"로그인 필요":
    item.recommended&&!item.showcase?"추천":item.direct&&!item.installed?"공유받음":"";
  if(!state)return null;
  return <span className="tm-state" data-warning={!item.available||item.blocked}>{state}</span>;
}

function DirectoryRow({item,personal,continued,busy,show,change,automatic}:{
  item:MarketItem;personal:boolean;continued:boolean;busy:boolean;show:()=>void;
  change:(data:RequestData)=>void;automatic?:AutoSources;
}){
  const [menu,setMenu]=useState<HTMLElement|null>(null);
  const group=item.sourceGroup;
  const source=automatic?.settings?.groups.find(g=>g.id===group);
  const pin=()=>change({action:"market.pin",pinned:!item.pinned,sourceGroup:group});
  const native=item.kind==="plugin"&&item.builtin&&item.operation==="compile-hwpx";
  const setting=native?
    {label:"사용",on:item.installed,toggle:()=>change({action:"market.pluginRegistration",enabled:!item.installed})}:
    item.kind==="skill"&&item.installed&&!item.operation?
    {label:"자동 선택",on:!!item.automatic,toggle:()=>change({action:"market.skillAutomatic",enabled:!item.automatic})}:
    item.kind==="connector"&&source&&group&&automatic?.settings?.consent==="granted"?
      {label:"자동 검색",on:source.enabled,toggle:()=>void automatic.update({group,enabled:!source.enabled})}:
    item.kind==="agent"&&item.installed?{label:"왼쪽 메뉴",on:item.pinned,toggle:pin}:null;
  const add=item.available&&!mine(item)&&!item.pinned&&item.kind!=="bundle";
  const description=useId();
  const canPin=!item.removed&&item.kind!=="bundle";
  return <div className="tm-row">
    <button className="tm-card" aria-label={item.name}
      aria-describedby={description} data-key={identity(item)}
      disabled={busy} onClick={show}>
      <Badge kind={item.kind} name={item.name} sourceGroup={group}/>
      <span className="tm-summary">
        <span className="tm-name"><b>{item.name}</b><small>{labels[item.kind]}</small><CardState item={item} continued={continued}/></span>
        <span id={description} className="tm-description">
          <span className="tm-description-kind">{labels[item.kind]} · </span>
          <span className="tm-description-text">{summary(item)}</span>
        </span>
      </span>
    </button>
    {(personal||native)&&setting&&item.available&&<button type="button" role="switch" className="tm-switch"
      aria-label={item.name+" "+setting.label} aria-checked={setting.on} disabled={busy||!!automatic?.saving}
      onClick={setting.toggle}>{setting.label}<i/></button>}
    {personal||add?<button className="icon-btn" disabled={busy} aria-label={item.name+(add&&!personal?" 추가 방법 보기":" 상세 보기")}
      title={add&&!personal?"이용 조건 확인 후 추가":"상세 보기"} onClick={show}><Icon name={personal?"right":"plus"} size={17}/></button>:
      <button className="icon-btn" disabled={busy} aria-expanded={!!menu} aria-label={item.name+" 더보기"}
        onClick={e=>setMenu(menu?null:e.currentTarget)}><Icon name="dots" size={20}/></button>}
    {menu&&<Popover anchor={menu} align="end" close={()=>setMenu(null)} label={item.name+" 메뉴"}>
      <button onClick={show}>도구 상세</button>
      {canPin&&<button disabled={busy} onClick={pin}>{item.kind==="agent"?(item.pinned?"왼쪽 메뉴에서 숨기기":"왼쪽 메뉴에 표시"):
        item.pinned?"즐겨찾기 해제":"즐겨찾기 추가"}</button>}
      {setting&&item.kind==="skill"&&item.available&&<button disabled={busy} onClick={setting.toggle}>{setting.on?"직접 선택만":"자동 선택"}</button>}
    </Popover>}
  </div>;
}

function sections(items:MarketItem[]):[string,MarketItem[]][]{
  const groups=new Map<string,MarketItem[]>();
  if(!items.some(item=>item.showcase))return [["",items]];
  for(const item of items){
    const title=item.showcase??"다른 도구";
    if(!groups.has(title))groups.set(title,[]);
    groups.get(title)!.push(item);
  }
  return Array.from(groups);
}

function Tags({item}:{item:MarketItem}){
  const reviewShown=item.owned&&item.kind!=="bundle"&&(item.draftChanged||item.feedback||
    item.status==="pending"||item.status==="rejected");
  return <span className="tm-tags">
    {item.members&&<span>도구 {item.members.length}개</span>}
    {item.recommended&&<strong>추천</strong>}
    {item.requiresLogin&&<strong>로그인 필요</strong>}
    {!item.builtin&&<>
      {item.owned?<span>내가 등록</span>:item.direct&&<span>직접 공유</span>}
      {!reviewShown&&item.owned&&(item.published?<span>{audience(item)}{item.marketVersion&&item.version!==item.marketVersion?" · "+version(item,item.marketVersion):""}</span>:
        <span>{item.status?statuses[item.status]:"미게시"}</span>)}
    </>}
    {!reviewShown&&item.live&&item.status&&<strong>{version(item,item.reviewVersion)} {statuses[item.status]}</strong>}
    {item.draftChanged&&!reviewShown&&<strong>미제출 변경</strong>}
    {item.blocked&&<strong>긴급 차단</strong>}
    {item.updatedEdition&&<strong>새 버전 확인</strong>}
    {!item.available&&!item.blocked&&<strong>이용 조건 확인</strong>}
  </span>;
}

function Permissions({item,publish=false}:{item:MarketItem;publish?:boolean}){
  const {permissions,materials}=item;
  return <>
    <div><dt>{!publish&&item.kind==="plugin"&&!item.builtin?version(item)+" 권한":"필요 권한"}</dt><dd>{permissions.length?permissions.map((key,i)=>
      <div key={i}>{item.kind==="plugin"&&Object.hasOwn(pluginPermissions,key)?
        <><b>{pluginPermissions[key]}</b> · {permissionHelp[key]}</>:key}</div>):"별도 권한 없음"}</dd></div>
    <div><dt>이용 조건</dt><dd>{item.conditions.length?item.conditions.map((text,i)=>
      <div key={i}>{text}</div>):"현재 계정의 이용 범위에서 사용"}</dd></div>
    {(publish?item.kind!=="skill":!!materials.length)&&<div><dt>포함 자료</dt><dd>{materials.length?
      materials.map((text,i)=><div key={i}>{text}</div>):"없음"}</dd></div>}
  </>;
}

type RequestData=Record<string,unknown>;
type FormProps={catalog:Catalog;item:MarketItem;submit:(data:RequestData)=>void;busy:boolean};
function Publish({catalog,item,submit,busy}:FormProps){
  const [scope,setScope]=useState<Scope|"">(item.revision&&item.scope==="all"?"all":catalog.org?"org":"");
  const [field,setField]=useState(catalog.fields.includes(item.field)?item.field:"");
  const [extraFields,selectExtras]=useState(()=>areas(item).slice(1));
  const [keywords,setKeywords]=useState(item.tags.join(", "));
  const [example,setExample]=useState((item.example||"").slice(0,300));
  const [checked,check]=useState(false);
  const [assets,setAssets]=useState(()=>item.assetChoices?.filter(a=>a.selected).map(a=>a.id)??[]);
  const tags=[...new Set(keywords.split(",").map(t=>t.trim()).filter(Boolean))];
  const invalid=tags.length>8||tags.some(t=>Array.from(t).length>24);
  const approval=catalog.reviewRequired?.includes(item.kind)||(scope==="all"?catalog.approvalAll:catalog.approval);
  const live=item.live??item;
  const changedOrg=scope==="org"&&live.scope==="org"&&live.org!==catalog.org;
  const narrow=scope==="org"&&(live.scope==="all"||live.org!==catalog.org);
  return <form className="tm-stack" onSubmit={e=>{
    e.preventDefault();
    if(!busy&&checked&&scope&&field&&example.trim()&&!invalid)submit({action:"market.publish",scope,approval,confirmedOrg:catalog.org,field,extraFields,tags,...(item.kind==="skill"?{assets,sharedFormId:item.sharedForm?.id}:{}),example:example.trim(),confirm:true});
  }}>
    <ReviewStatus item={item} publish/>
    <dl className="tm-facts">
      <div><dt>공개 버전</dt><dd><span><b>{item.name}</b> · {version(item)}</span></dd></div>
      {item.published&&item.marketVersion&&<div><dt>현재 게시</dt><dd>{scopeName(live)} · {version(item,item.marketVersion)}</dd></div>}
      <Permissions item={item} publish/>
    </dl>
    {item.kind==="skill"&&<fieldset className="tm-assets"><legend>포함 자료</legend>
      {item.draftChanged&&!!item.assetChoices?.length&&<small>편집본에서 게시할 자료를 다시 확인하세요. 선택하지 않은 자료는 새 버전에 포함되지 않습니다.</small>}
      {item.assetChoices?.length?item.assetChoices.map(asset=>
        <label key={asset.id}><input type="checkbox" aria-label={asset.name+" 포함"} checked={assets.includes(asset.id)}
          onChange={e=>{check(false);setAssets(e.target.checked?[...assets,asset.id]:assets.filter(id=>id!==asset.id));}}/>{asset.name}</label>):
        <small>연결된 참고 자료가 없습니다.</small>}
      {item.sharedForm && <label>
        <input type="checkbox" required/>공유용 HWPX 사본과 입력 위치 {item.sharedForm.fields}곳을 함께 게시합니다.
        이 판본에서 제외하려면 스킬 수정에서 ‘공유용 서식 사본 포함’을 해제하고 다시 저장하세요.
      </label>}
    </fieldset>}
    {item.kind==="bundle"&&<div className="tm-full">{item.description}
      {item.questions?.map((q,i)=><p key={i}>질문 {i+1} · {q}</p>)}
    </div>}
    <p className="tm-help">{item.kind==="bundle"?
      "업무 이름과 사용 설명, 예시 질문을 게시합니다. 구성 도구는 이용자 본인의 권한에 따라 표시됩니다. 원본 권한과 설치 상태, 개인 작업은 공유되지 않습니다.":
      item.kind==="skill"?
      "지침과 여기서 선택한 자료만 게시합니다. 직접 공유 설정은 그대로 유지됩니다. 개인 대화와 메모리는 제외됩니다. 복제된 사본은 회수할 수 없습니다.":
      "등록한 앱과 앱 내부의 자료가 공개됩니다. 파일에 인증정보나 개인 자료가 없는지 확인하세요. 이용자는 각자 본인 권한으로 실행합니다."}
      {" "}원본은 도구 관리에서 수정할 수 있습니다.
      {(item.kind==="skill"||item.kind==="plugin")&&" 관리자가 검수를 위해 신청 버전의 공개 내용을 열람할 수 있습니다. 게시 중지 후에도 별도 직접 공유는 유지됩니다."}</p>
    <div className="tm-pair">
      <label className="tm-field">게시 범위
        <select aria-label="게시 범위" value={scope} required onChange={e=>{setScope(e.target.value as Scope);check(false);}}>
          <option disabled value="">공개 대상 선택</option>
          {catalog.org&&<option value="org">우리 기관 · {catalog.org}</option>}
          <option value="all">온AI 전체 이용자</option>
        </select>
      </label>
      <label className="tm-field">대표 업무 분야
        <select aria-label="대표 업무 분야" value={field} required onChange={e=>{
          setField(e.target.value);selectExtras(extraFields.filter(f=>f!==e.target.value));check(false);
        }}>
          <option disabled value="">분야 선택</option>
          {catalog.fields.map(s=><option key={s}>{s}</option>)}
        </select>
      </label>
    </div>
    <fieldset className="tm-assets tm-secondary"><legend>추가 업무 분야 · 선택</legend>
      {catalog.fields.filter(f=>f!==field).map(f=><label key={f}>
        <input type="checkbox" checked={extraFields.includes(f)} onChange={e=>{
          selectExtras(e.target.checked?[...extraFields,f]:extraFields.filter(v=>v!==f));check(false);
        }}/>{f}</label>)}
    </fieldset>
    <label className="tm-field">검색 키워드
      <input value={keywords} onChange={e=>setKeywords(e.target.value)} maxLength={256} placeholder="쉼표로 구분해 8개까지 입력"/>
    </label>
    {invalid&&<small role="alert">키워드는 24자 이내로 8개까지 입력하세요.</small>}
    <label className="tm-field">사용 예
      <textarea required value={example} rows={3} onChange={e=>setExample(e.target.value)} maxLength={300} placeholder="어떤 상황에서 어떻게 사용하는지 적어 주세요."/>
    </label>
    <label className="tm-check"><input type="checkbox" required checked={checked} onChange={e=>check(e.target.checked)}/>
      공개 버전과 포함 자료, 게시 범위를 확인했습니다.</label>
    {item.published&&<>
      {narrow&&<p role="alert">{changedOrg?"신청 즉시 이전 기관의 마켓 게시가 종료됩니다.":"신청 즉시 새 범위 밖의 마켓 접근 권한이 회수됩니다."} 반려하거나 요청을 취소해도 공개 범위는 복원되지 않습니다.</p>}
      {approval&&!changedOrg&&<p>{narrow?"새 범위 안에 남는 사용자는":"기존 마켓 사용자는"} 심사 대기 중이거나 반려된 경우에도 기존 승인본을 계속 이용합니다.</p>}
      {item.kind==="plugin"?<p>기존 사용자는 업데이트를 선택할 때까지 설치한 버전으로 계속 작업할 수 있습니다.</p>:
        item.kind==="skill"?<p>새 버전이 게시되면 마켓의 지침과 포함 자료가 교체됩니다. 기존 사용자는 변경된 버전을 확인하고 다시 추가할 수 있습니다.</p>:
        <p>새 버전이 게시되면 마켓의 묶음이 교체됩니다. 개별 설치와 인증은 유지됩니다.</p>}
    </>}
    {approval&&<p>관리자가 승인하면 마켓에 공개됩니다.</p>}
    <div className="tm-actions"><button className="primary" disabled={busy||!checked||!scope||!field||!example.trim()||invalid}>
      {approval?"게시 승인 요청":"게시하기"}</button></div>
  </form>;
}
function Report({item,busy,submit,reason,setReason}:Omit<FormProps,"catalog">&{reason:string;setReason:(value:string)=>void}){
  const limit=useTextLimit(reason,500);
  return <form className="tm-stack" onSubmit={e=>{
    e.preventDefault();
    if(!busy&&reason.trim())submit({action:"market.report",reason:reason.trim()});
  }}>
    <h3>{item.name} · {version(item,item.marketVersion)}</h3>
    <label className="tm-field">신고 사유
      <textarea required {...limit.input} rows={5} value={reason} onChange={e=>setReason(e.target.value)}
        placeholder="게시된 도구에서 발견한 문제를 500자 이내로 알려 주세요."/>
    </label>
    {limit.hint}
    <p>관리자가 확인합니다. 개인정보나 내부 자료를 입력하지 마세요.</p>
    <div className="tm-actions"><button className="primary" disabled={busy||!reason.trim()}>신고 제출</button></div>
  </form>;
}

function Detail({mergeBlock,automatic,collections,account,item,continued,catalog,open,act,skills,busy,submit,showMember,start}:Omit<FormProps,"catalog"|"item">&{
  automatic?:AutoSources;collections?:Props["collections"];account:string;
  mergeBlock?:string;start:(question:string)=>void;showMember:(tool:MarketItem)=>void;item:MarketItem;continued:boolean;catalog:Catalog;open:(page:Page)=>void;act:Props["onAction"];skills:boolean;
}){
  const {kind}=item;
  const agent=item.id==="form-fill"||item.id==="collection"||item.id==="weekly-report"?item.id:undefined;
  const native=kind==="plugin"&&!!item.builtin;
  const manage=!item.builtin&&kind!=="bundle"&&(kind==="connector"?catalog.admin:kind==="plugin"||skills);
  const usable=item.available&&(kind!=="skill"||skills)&&(!native||skills&&compilation(item));
  const canPublish=item.owned&&!item.builtin&&kind!=="connector";
  const exampleVersion=item.reviewVersion||item.marketVersion;
  const useExample=!usable?undefined:
    kind==="skill"&&!item.removed?(text:string)=>act("apply",kind,item,text):
    kind==="connector"?(_:string,i:number)=>act("query",kind,{...item,id:item.exampleRows?.[i]?.id??item.features?.[i]?.id??item.id}):
    kind==="agent"&&item.installed&&agent&&collections?()=>collections(agent):
    kind==="plugin"&&native&&item.installed?()=>act("run",kind,item):
    kind==="plugin"&&!native?()=>act("preview",kind,item):undefined;
  return <article className="tm-stack">
    <div className="tm-intro">
      <div className="tm-title">
        <Badge kind={kind} name={item.name} sourceGroup={item.sourceGroup}/>
        <div className="tm-identity"><h3>{item.name}</h3><small>{labels[kind]} · {item.author} 제공</small></div>
      </div>
      <div className="tm-social">
        {((kind!=="agent"&&!native)||!item.removed)&&<button className="secondary" aria-pressed={item.pinned} disabled={busy}
        onClick={()=>submit({action:"market.pin",pinned:!item.pinned,sourceGroup:item.sourceGroup})}>
        <Icon name="pin" size={16}/>{kind==="agent"?(item.pinned?"왼쪽 메뉴에서 숨기기":"왼쪽 메뉴에 표시"):kind==="bundle"&&!item.owned?
          (item.pinned?"내 도구에서 제거":"내 도구에 추가"):(item.pinned?"즐겨찾기 해제":"즐겨찾기 추가")}
      </button>}
      </div>
    {kind!=="agent"&&kind!=="bundle"&&<div className="tm-actions tm-launch" inert={busy}>
      {manage&&<button className="tm-link" onClick={()=>act("manage",kind,item)}>
        {newer(item)?"업데이트 검토":labels[kind]+" 관리"}</button>}
      {native&&<>
        <button role="switch" aria-checked={item.installed} aria-label={item.name+" 사용"} className="tm-switch" disabled={busy}
          onClick={()=>submit({action:"market.pluginRegistration",enabled:!item.installed})}>
          {item.installed?"사용 중":"사용 안 함"}<i/>
        </button>
        {item.installed&&<button className="primary" disabled={!usable||!!mergeBlock} onClick={()=>act("run",kind,item)}>{item.name}</button>}
      </>}
      {kind==="plugin"&&!native&&<button className="secondary" disabled={!usable} onClick={()=>act("preview",kind,item)}>미리보기</button>}
      {kind==="plugin"&&!native&&!mine(item)&&<button className="primary" disabled={!usable}
        onClick={()=>act("add",kind,item)}>{item.updatedEdition?"새 버전으로 다시 추가":"내 도구에 추가"}</button>}
      {kind==="skill"&&!item.removed&&<button className="primary" disabled={!usable} onClick={()=>act("apply",kind,item)}>대화에 적용</button>}
      {kind==="plugin"&&!native&&item.installed&&<button className="primary" disabled={!usable} onClick={()=>act("run",kind,item)}>대화에서 실행</button>}
      {kind==="connector"&&!item.features?.length&&<button className="primary" disabled={!usable}
        onClick={()=>act("query",kind,item)}>자료 조회</button>}
    </div>}
    {kind==="connector"&&!!item.features?.length&&<div className="tm-actions tm-queries" inert={busy}>
      {item.features.map(feature=>
        <button key={feature.id} className="primary" disabled={!usable}
          onClick={()=>act("query",kind,{...item,id:feature.id})}>{queryName(feature.name)}</button>)}
    </div>}
    {kind==="agent"&&<div className="tm-actions">
        <button className={item.installed?"secondary":"primary"} disabled={busy}
          onClick={()=>submit({action:"market.agentRegistration",enabled:!item.installed})}>
          {item.installed?"내 도구에서 제거":"내 도구에 등록"}
        </button>
        {item.installed&&agent&&<button className="primary" disabled={busy||!collections}
          onClick={()=>collections?.(agent)}>{item.name} 열기</button>}
      </div>}
    </div>
    {(!usable||native&&mergeBlock)&&<p role="alert">{native&&mergeBlock?mergeBlock:kind==="skill"&&!skills?"현재 대화에서는 스킬을 사용할 수 없습니다.":"현재 사용할 수 없습니다. 자료와 권한을 확인하세요."}</p>}
    {newer(item)&&<p className="tm-help">현재 {version(item)}을 사용 중입니다. {version(item,item.latest)}의 변경 사항과 권한을 확인한 뒤 업데이트를 선택하세요.
      {continued&&" 업데이트한 뒤 호환되는 이전 작업을 복원할 수 있습니다."}</p>}
    {kind==="plugin"&&!item.blocked&&continued&&!newer(item)&&<p className="tm-help">{item.workUpdated?"계정에 저장한 작업이 있습니다. 실행 후 이어서 작업을 선택하세요.":"이 탭에 임시저장한 작업이 있습니다. 같은 계정으로 실행한 뒤 복원하세요."}</p>}
    {kind==="skill"&&!item.operation&&<SkillControls {...item} busy={busy}
      register={enabled=>submit({action:"market.skillRegistration",enabled})}
      setAuto={enabled=>submit({action:"market.skillAutomatic",enabled})}/>}
    {kind==="agent"&&item.installed&&<small>{agent==="form-fill"?"제거해도 서식과 초안은 남습니다.":agent==="weekly-report"
        ?"제거해도 반복 일정은 계속됩니다. 중지하려면 ‘일정·지난 보고’에서 ‘반복 중지’를 선택하세요."
        :"제거해도 진행 중인 요청과 제출 자료는 남습니다."}</small>}
    {item.sourceGroup&&automatic&&<AutoMarketSettings auto={automatic} id={item.sourceGroup}/>}
    {native&&item.installed&&<small>끄면 대화의 + 메뉴에서 사라집니다. 저장한 문서와 요약은 남습니다.</small>}
    {canPublish&&<div className="tm-owner" inert={busy}>
      <div><strong>마켓 게시</strong><p>{kind==="bundle"?"직접 공유한 동료·조직과 마켓 공개 범위는 따로 관리합니다.":
        "직접 공유는 ‘"+labels[kind]+" 관리’에서 설정하세요."}</p></div>
      <div className="tm-actions">
        {(item.published||item.status==="pending"||item.status==="outdated")&&<button className="tm-link" onClick={()=>open("stop")}>
          {item.status==="pending"&&!item.published?"요청 취소":"게시 중지"}</button>}
        {item.live&&item.status==="pending"&&<button className="tm-link" onClick={()=>submit({action:"market.withdraw"})}>요청 취소</button>}
        <button className="secondary" disabled={!item.available} onClick={()=>open("publish")}>
          {item.status==="pending"?"요청 변경":item.status==="rejected"?"다시 신청":item.published?"게시 변경":"마켓에 게시"}</button>
      </div>
    </div>}
    <MarketExamples key={identity(item)+item.version} item={item} edition={exampleVersion} choose={useExample} busy={busy}/>
    {!item.sourceGroup&&<p className="tm-full">{item.description||empty[kind]}</p>}
    <Tags item={item}/>
    <ReviewStatus item={item}/>
    {kind==="bundle"&&<>
      <BundleMembers item={item} items={bundleItems(catalog)} show={showMember} busy={busy} skills={skills}
        add={()=>open("addSelected")} start={start}/>
      {item.owned&&<div className="tm-actions" inert={busy}>
        <button className="tm-link" onClick={()=>open("remove")}>묶음 삭제</button>
        <button className="secondary" onClick={()=>open("edit")}>묶음 편집</button>
        <button className="primary" onClick={()=>open("share")}>직접 공유</button>
      </div>}
    </>}
    {item.sourceGroup&&automatic?.settings?.groups.some(group=>group.id===item.sourceGroup)?<details className="tm-info">
      <summary>조회 방법과 전송 정보</summary>
      <p className="tm-full">{item.description}</p>
      <dl className="tm-facts"><Permissions item={item}/></dl>
    </details>:<section className="tm-access">
      <h4><Icon name="shield" size={18}/>권한과 데이터</h4>
      {item.sourceGroup&&<p className="tm-full">{item.description}</p>}
      <dl className="tm-facts"><Permissions item={item}/></dl>
    </section>}
    {kind==="plugin"&&!native&&usable&&<EditionCompatibility account={account} id={item.id} version={Number(item.version)}/>}
    <details className="tm-info">
      <summary>도구 정보</summary>
      <dl className="tm-facts tm-meta">
        {item.published&&!item.owned&&!item.builtin&&<div><dt>게시 범위</dt><dd>{audience(item)}</dd></div>}
        {item.field&&<div><dt>업무 분야</dt><dd>{areas(item).join(" / ")}</dd></div>}
        {!item.builtin&&<div><dt>버전</dt><dd>{version(item).replace(/^버전 /,"")}</dd></div>}
        {!!item.tags.length&&<div><dt>키워드</dt><dd>{item.tags.join(" · ")}</dd></div>}
        {kind==="agent"?null:kind==="bundle"?item.owned&&<div><dt>공유 대상</dt><dd>동료 {item.shareUsers?.length??0}명 · 조직 {item.shareOrgs?.length??0}곳</dd></div>:
          (item.users>0||item.uses>0)&&<div><dt>최근 30일</dt><dd>{item.users.toLocaleString("ko-KR")}명 사용 · {item.uses.toLocaleString("ko-KR")}회 이용</dd></div>}
        {item.published&&item.created>0&&<div><dt>게시일</dt><dd>{new Date(item.created*1000).toLocaleDateString("ko-KR",{timeZone:"Asia/Seoul"})}</dd></div>}
        {!item.owned&&item.marketVersion&&item.version!==item.marketVersion&&<div><dt>게시 버전</dt><dd>{version(item,item.marketVersion)}</dd></div>}
        {item.builtin&&catalog.admin&&<div><dt>관리 정보</dt><dd>{version(item)}</dd></div>}
      </dl>
    </details>
    {item.published&&!item.owned&&<div className="tm-report-link"><button disabled={busy} className="tm-link" onClick={()=>open("report")}>신고</button></div>}
    {kind==="bundle"&&item.owned&&item.version!==(item.reviewVersion??item.marketVersion)&&(item.reviewVersion||item.marketVersion)&&
      <p className="tm-help">편집본 v{item.version}은 아직 제출하지 않았습니다.
        {!item.live&&item.marketVersion&&" 마켓에는 v"+item.marketVersion+"이 게시 중입니다."}
        {!item.live&&item.reviewVersion&&" 이전 신청 버전은 v"+item.reviewVersion+"입니다."}</p>}
    {kind==="bundle"&&(item.live?<p className="tm-help">v{item.live.version}은 {scopeName(item.live)}에 계속 게시 중입니다.
      {" "}v{item.reviewVersion} 신청({scopeName(item)})은 {item.status==="pending"?"승인 대기 중입니다.":"반려됐습니다."}</p>:
      item.owned&&<>
        {item.status==="pending"&&<p className="tm-help">승인 대기 중입니다. 관리자가 승인한 뒤 마켓에 공개됩니다.</p>}
        {item.status==="rejected"&&<p className="tm-help">게시 요청이 반려됐습니다. 버전과 공개 범위를 검토한 뒤 다시 요청하세요.</p>}
      </>)}
  </article>;
}

function Register({admin,skills,act}:{admin:boolean;skills:boolean;act:Props["onAction"]}){
  return <div className="tm-stack">
    {kinds.filter(kind=>kind!=="bundle").map(kind=><div className="tm-owner" key={kind}>
      <div className="tm-title"><Badge kind={kind}/><div><strong>{labels[kind]}</strong><p>{empty[kind]}</p></div></div>
      {kind==="agent"?<button className="tm-link" onClick={()=>act("manage",kind)}>에이전트 보기</button>:
      kind==="connector"&&!admin?<small>관리자가 자료원을 등록합니다.</small>:
        <div className="tm-actions">
          <button className="tm-link" disabled={kind==="skill"&&!skills} onClick={()=>act("manage",kind)}>{labels[kind]} 관리</button>
          {kind!=="connector"&&<button className="secondary" disabled={kind==="skill"&&!skills} onClick={()=>act("register",kind)}>
            <Icon name="plus" size={16}/>{kind==="skill"?"스킬 만들기":"플러그인 등록"}</button>}
        </div>}
    </div>)}
  </div>;
}

export function ToolMarket(props:Props){
  return <MarketSession key={JSON.stringify([props.account,props.model,props.workspace])} {...props}/>;
}
function MarketSession({mergeBlock,docked,automatic,account,model,workspace,skills,close,onAction,start,entry,skillQuery,collections}:Props){
  const [catalog,load]=useState<Catalog>();
  const [tab,changeTab]=useState<typeof tabs[number]>("둘러보기");
  const [type,filter]=useState<Kind|"">(skillQuery===undefined?"":"skill");
  const [owned,onlyMine]=useState(false);
  const [pinned,onlyPinned]=useState(false);
  const [order,sort]=useState<typeof orders[number]>("기본순");
  const [term,search]=useState(()=>skillQuery?.slice(0,256)??"");
  const [field,setField]=useState("");
  const [expanded,expand]=useState(false);
  const [page,open]=useState<Page>(entry?.notifications?"notifications":"list");
  const [reports,setReports]=useState<Record<string,string>>({});
  const [boardFilter,setBoardFilter]=useState("all");
  const [selection,select]=useState(()=>entry&&!entry.notifications?(entry.plugin?"plugin/"+entry.plugin:"bundle/"+entry.bundle):"");
  const [pendingLabel,wait]=useState("검색 중…");
  const busy=!!pendingLabel;
  const [message,notify]=useState("");
  const [failure,setFailure]=useState<{criteria:string;message:string}>();
  const current=useRef<AbortController|null>(null);
  const body=useRef<HTMLDivElement>(null);
  const backTo=useRef("");
  const origin=useRef<Origin>("list");
  const fromBundle=useRef(entry?.plugin?"bundle/"+entry.bundle:"");
  const [drafts]=useState(()=>recentWork(account));
  const continued=(item:MarketItem)=>!!item.workKey&&(!!item.workUpdated||drafts.has(item.workKey));
  const item=catalogItem(catalog,selection,fromBundle.current);
  const filters={term,tab,type,owned,pinned,order,field};
  const criteria=JSON.stringify(filters);
  const error=failure?.criteria===criteria?failure.message:"";
  function fail(message:string){
    setFailure(message?{criteria,message}:undefined);
  }
  const offset=catalog?.criteria===criteria?catalog.offset??0:0;
  const size=catalog?.pageSize??0;
  const stale=page==="list"&&!catalog?.toolBundles&&criteria!==catalog?.criteria;

  function go(next:Page){
    open(next);fail("");notify("");
    if(next==="list"||next==="manage"||next==="notifications"){
      select("");fromBundle.current="";origin.current=next;
    }
  }
  useLayoutEffect(()=>{
    const panel=body.current;
    if(!panel)return;
    panel.scrollTop=0;
    if(page===origin.current&&backTo.current){
      // After changing a preference the paged list has to refresh first.
      if(stale)return;
      const target=Array.from(panel.querySelectorAll<HTMLButtonElement>("button[data-key]")).find(el=>
        el.dataset.key===backTo.current);
      (target??panel.querySelector("input")??panel).focus();
      backTo.current="";
    }else if(page!=="list")panel.focus();
  },[page,selection,offset,stale]);
  const send=useAction(async(data:RequestData={action:"market.list"},detailKey?:string,question?:string,position=offset,full=false)=>{
    current.current?.abort();
    const controller=new AbortController();
    current.current=controller;
    wait(data.action==="market.list"&&!detailKey?"검색 중…":"권한 확인 중…");
    fail("");notify("");
    try {
      const partial=data.action==="market.list"&&page==="list"&&!full;
      const view=partial?{...filters,offset:position,detail:detailKey??selection}:undefined;
      const {response,result}=await marketRequest(account,{model,workspace,...data,view},controller.signal);
      if(controller.signal.aborted)return;
      if(!response.ok){
        if([401,403,404,409,410].includes(response.status)){load(undefined);go("list");}
        fail(typeof result?.error==="string"&&result.error||"이용 권한과 게시 상태를 다시 확인하세요.");
        return;
      }
      if(data.action==="market.pluginRegistration"||data.action==="market.addSelected")
        window.dispatchEvent(new Event("galpi-plugins-changed"));
      if(data.action==="market.skillRegistration"||data.action==="market.skillAutomatic"||data.action==="market.addSelected"){
        const removed=data.action==="market.skillRegistration"&&!data.enabled?data.id:undefined;
        window.dispatchEvent(new Event("galpi-skills-changed"));
        if(removed)window.dispatchEvent(new CustomEvent("galpi-skill-removed",{detail:removed}));
      }
      if(partial)result.criteria=criteria;
      load(result);
      if(data.action==="market.read")window.dispatchEvent(new Event("market-inbox-changed"));
      if(data.action==="market.read"&&!detailKey){
        if(!data.notification)notify("알림을 모두 읽음으로 표시했습니다.");
        return;
      }
      if(data.action==="market.bundle.delete"){
        go("list");notify("묶음을 삭제했습니다. 개별 도구와 저장한 작업은 유지됩니다.");return;
      }
      const next=result.bundleId?"bundle/"+result.bundleId:detailKey??selection;
      if(next){
        const fresh=result.pageSize?result.detail:catalogItem(result,next,fromBundle.current);
        if(!fresh){
          go(origin.current);fail("사용할 수 없는 도구입니다. 목록을 갱신했습니다.");return;
        }
        select(next);go("detail");
        if(question){
          if(fresh.kind!=="bundle"||fresh.version!==item?.version)fail("묶음이 변경됐습니다. 질문을 다시 선택하세요.");
          else start(question,fresh.id);
          return;
        }
      }
      if(data.kind==="agent")window.dispatchEvent(new Event("agent-pins"));
      if(data.action==="market.agentRegistration"||data.action==="market.pluginRegistration")notify(data.enabled?"내 도구에 등록했습니다.":"내 도구에서 제거했습니다. 기존 업무와 자료는 유지됩니다.");
      if(data.action==="market.bundle.create")notify("묶음을 만들었습니다. 직접 공유하거나 마켓에 게시할 수 있습니다.");
      if(data.action==="market.bundle.update")notify("묶음을 편집했습니다. 직접 공유 설정은 유지됩니다.");
      if(data.action==="market.bundle.share")notify("직접 공유 대상을 저장했습니다.");
      if(data.action==="market.publish")notify(result.items.find((it:MarketItem)=>identity(it)===next)?.status==="pending"?"관리자에게 게시 승인을 요청했습니다.":"마켓에 게시했습니다.");
      if(data.action==="market.pin")notify(data.kind==="bundle"?
        (data.pinned?"내 도구에 묶음을 추가했습니다. 각 도구의 권한은 유지됩니다.":"내 도구에서 묶음을 제거했습니다. 개별 도구는 유지됩니다."):data.pinned?"즐겨찾기에 추가했습니다.":"즐겨찾기에서 제외했습니다.");
      if(data.action==="market.addSelected")notify("선택한 도구를 내 도구에 추가했습니다. 로그인은 실행 시 진행합니다.");
      if(data.action==="market.report"){
        setReports(old=>({...old,[selection]:""}));
        notify("신고를 접수했습니다. 관리자가 검토합니다.");
      }
      if(data.action==="market.stop")notify("마켓 게시를 중지했습니다. 직접 공유 설정은 유지됩니다.");
      if(data.action==="market.withdraw")notify("신청을 취소했습니다. 현재 게시 중인 버전과 범위가 유지됩니다.");
    }catch{
      if(!controller.signal.aborted)fail(data.action==="market.list"?
        "업무도구에 연결할 수 없습니다. 다시 시도하세요.":"처리 결과를 확인할 수 없습니다. 다시 시도하기 전에 목록을 새로고침하세요.");
    }finally{
      if(!controller.signal.aborted)wait("");
    }
  });
  useEffect(()=>{
    if(page!=="list"||!stale)return;
    let pending:AbortController|null=null;
    const timer=window.setTimeout(()=>{
      void send();
      pending=current.current;
    },term?180:0);
    return ()=>{
      window.clearTimeout(timer);
      // Clearing the query can return to the current catalog without another fetch.
      if(pending&&pending===current.current){
        pending.abort();
        wait("");
      }
    };
  },[criteria,term,page,stale,send]);
  useEffect(()=>{
    if(entry?.notifications){open("notifications");void send(undefined,undefined,undefined,0,true);}
    return ()=>current.current?.abort();
  },[entry,send]);

  function mutate(data:RequestData){
    if(busy||!item)return;
    const {kind,id,version,revision}=item;
    void send({kind,id,version,revision,...data});
  }
  function reset(){
    filter("");search("");setField("");onlyMine(false);onlyPinned(false);sort("기본순");
  }
  const words=term.trim().split(/\s+/).map(compact).filter(Boolean);
  const items=stale?[]:size?catalog!.items:catalog?.items.filter(it=>
    (tab==="나만 사용"?it.privateOnly:tab==="공유받음"?it.direct:tab==="내 도구"?!it.removed&&(mine(it)||it.pinned||it.updatedEdition):(!(it.owned||it.direct)||it.published||it.builtin))&&
    (!pinned||it.pinned)&&(order!=="추천"||it.recommended)&&
    (!owned||it.owned)&&(!type||type===it.kind)&&(!field||areas(it).includes(field))&&matches(it,words))??[];
  if(!size)items.sort((a,b)=>(tab==="내 도구"&&a.pinned!==b.pinned?(a.pinned?-1:1):0)||
    (order==="신규순"?b.created-a.created:b.popularity-a.popularity)||
    b.users-a.users||b.created-a.created||a.name.localeCompare(b.name,"ko"));
  const filtered=!!(type||field||owned||pinned||term||order!=="기본순");
  const grouped=tab==="둘러보기"&&!filtered&&!offset;
  const lists:[string,MarketItem[]][]=grouped?sections(items):[["",items]];
  function back(){
    if(page==="detail"&&fromBundle.current){
      const target=fromBundle.current;fromBundle.current="";
      void send(undefined,target);return;
    }
    go(page==="detail"?origin.current:page==="manage"||page==="notifications"||page==="create"?"list":"detail");
  }
  return <Modal docked={docked} title={headings[page]} variant={"tool-market tm-"+page+(docked?" tool-page":"")}
    close={close} back={page==="list"?undefined:()=>{if(!busy)back();}} navigation={<>
      {page!=="list"&&<button className="icon-btn tm-back" aria-label="뒤로" disabled={busy} onClick={back}><Icon name="arrow"/></button>}
      {page==="detail"&&item?<span className="tm-crumb">업무도구<Icon name="right" size={15}/><b>{item.name}</b></span>:
        <span className="tm-head">{headings[page]}</span>}
      {page==="list"&&catalog&&<label className="tm-search">
          <Icon name="search"/>
          <input type="search" maxLength={256} aria-label="업무도구 검색" placeholder="이름, 업무 분야, 키워드 검색" value={term}
            onChange={e=>search(e.target.value)}/>
          <button type="button" className="icon-btn" disabled={busy} aria-label="목록 새로고침" title="목록 새로고침" onClick={()=>void send()}>
            <Icon name="refresh" size={17}/></button>
      </label>}
      {page==="list"&&catalog&&<details className="tm-link"><summary>한글 서식 업무</summary>
        <a href="/?forms=collect" target="_blank" rel="noopener">문서 취합</a> · <a href="/?forms=fill" target="_blank" rel="noopener">서식 채우기</a> · <a href="/?forms=manage" target="_blank" rel="noopener">서식 관리</a>
      </details>}
      {page==="list"&&catalog?.toolBundles&&<button className="tm-link" disabled={busy} onClick={()=>go("create")}>묶음 만들기</button>}
      {page==="list"&&catalog&&<button className="tm-link tm-alert-link" aria-label="알림"
        aria-description={"읽지 않은 알림 "+(catalog.unread??0)+"건"} disabled={busy}
        onClick={()=>{go("notifications");void send(undefined,undefined,undefined,0,true);}}><Icon name="mail" size={17}/>알림
        {!!catalog.unread&&<strong>{catalog.unread>99?"99+":catalog.unread}</strong>}</button>}
      {page==="list"&&catalog?.marketDuty&&<button className="tm-link" disabled={busy}
        onClick={()=>window.open("/work/ops/connectors#market-review","_blank","noopener")}>게시 검수</button>}
      {page==="list"&&catalog&&<button className="tm-link" disabled={busy} onClick={()=>{go("manage");if(size)void send(undefined,undefined,undefined,0,true);}}><Icon name="plus" size={17}/>등록·관리</button>}
      {page==="manage"&&catalog&&<button className="icon-btn" disabled={busy} aria-label="심사 현황 새로고침"
        title="심사 현황 새로고침" onClick={()=>void send()}><Icon name="refresh" size={17}/></button>}
    </>}>
    <div className="panel-body" ref={body} tabIndex={-1}>
      {error&&<div className="tm-notice" role="alert">{error}{" "}
        {(stale||!catalog)&&<button className="tm-link" disabled={busy} onClick={()=>void send()}>다시 시도</button>}</div>}
      {message&&<div className="tm-notice" role="status">{message}</div>}
      {busy&&!catalog&&<div className="tm-empty" role="status">업무도구를 불러오는 중입니다…</div>}
      {catalog&&page==="list"&&<>
        <div className="tm-tabs" role="group" aria-label="업무도구 탐색">
          {tabs.map(label=><button key={label} aria-pressed={tab===label}
            onClick={()=>{
              if(label==="나만 사용"){
                if(type!=="skill"&&type!=="plugin")filter("");
                sort("기본순");
              }
              if(label==="공유받음"||label==="나만 사용")onlyMine(false);
              changeTab(label);
            }}>{label}</button>)}
        </div>
        {tab==="내 도구"&&<small>등록하거나 즐겨찾기에 추가한 도구와 직접 만든 도구입니다.</small>}
        {tab==="나만 사용"&&<small>내 스킬과 플러그인 중 직접 공유, 마켓 게시, 승인 대기 중인 도구는 제외합니다.</small>}
        <div className="tm-categories">
          <div className="tm-types" role="group" aria-label="도구 유형">
            <button aria-pressed={!type} onClick={()=>filter("")}>전체</button>
            {kinds.filter(kind=>tab==="나만 사용"?kind==="skill"||kind==="plugin":kind!=="bundle"||catalog.toolBundles).map(kind=>
              <button key={kind} aria-pressed={type===kind} onClick={()=>filter(kind)}>{labels[kind]}</button>)}
          </div>
          <button className="tm-filter" aria-expanded={expanded} aria-controls="tm-filters" onClick={()=>expand(!expanded)}>
            <Icon name="personalize" size={16}/>필터{(pinned||owned)?" · 적용 중":""}
          </button>
        </div>
        {type&&<p className="tm-kind-help">{empty[type]}</p>}
        <div className="tm-areas" role="group" aria-label="업무 분야">
          <button aria-pressed={!field} onClick={()=>setField("")}>모든 업무 분야</button>
          {catalog.fields.map(f=>{
            const count=catalog.fieldCounts?.[f]??0;
            if(catalog.fieldCounts&&!count&&field!==f)return null;
            return <button key={f} aria-pressed={field===f}
              onClick={()=>setField(field===f?"":f)}>{f}{catalog.fieldCounts&&<small>{count}</small>}</button>;
          })}
        </div>
        <div className="tm-extra" id="tm-filters" hidden={!expanded}>
          <div className="tm-bar">
          <label><input type="checkbox" checked={pinned} onChange={e=>onlyPinned(e.target.checked)}/>즐겨찾기</label>
          {tab!=="공유받음"&&tab!=="나만 사용"&&<label><input type="checkbox" checked={owned} onChange={e=>onlyMine(e.target.checked)}/>내가 등록한 도구</label>}
        </div>
        </div>
        <div className="tm-results">
          {tab!=="나만 사용"&&<div className="tm-order" role="group" aria-label="도구 정렬">
            {orders.map(label=><button key={label} aria-pressed={order===label} onClick={()=>sort(label)}>{label}</button>)}
          </div>}
          <span role="status">{error?"":stale?"검색 중…":pendingLabel||(catalog.total??items.length)+"개 도구"}</span>
          {filtered&&<button onClick={reset}>초기화</button>}
        </div>
        <div className={"tm-grid"+(tab==="내 도구"?" tm-personal":"")} aria-busy={busy||stale&&!error}>
          {lists.map(([title,group])=><section key={title}>
            {title&&<h3>{title}<small>{group.length}</small></h3>}
            <div className="tm-rows">
              {group.map(it=><DirectoryRow key={identity(it)} item={it} continued={continued(it)} automatic={automatic}
                personal={tab==="내 도구"} busy={busy} show={()=>{backTo.current=identity(it);void send(undefined,identity(it));}}
                change={data=>{
                  backTo.current=identity(it);
                  void send({kind:it.kind,id:it.id,version:it.version,revision:it.revision,...data});
                }}/>)}
            </div>
          </section>)}
        </div>
        {!!size&&(catalog.total??0)>size&&!stale&&<nav className="tm-actions" aria-label="업무도구 페이지">
          <button className="secondary" disabled={busy||!offset} onClick={()=>void send(undefined,undefined,undefined,offset-size)}>이전 페이지</button>
          <span aria-live="polite">{offset+1}–{offset+items.length} / {catalog.total}</span>
          <button className="secondary" disabled={busy||offset+size>=catalog.total!} onClick={()=>void send(undefined,undefined,undefined,offset+size)}>다음 페이지</button>
        </nav>}
        {!error&&!items.length&&!busy&&!stale&&<div className="tm-empty">
          <Icon name={filtered?"search":"book"} size={29}/>
          <b>{filtered?"조건에 맞는 도구가 없습니다.":tab==="나만 사용"?"나만 사용하는 스킬이나 플러그인이 없습니다.":tab==="공유받음"?"직접 공유받은 도구가 없습니다.":"표시할 도구가 없습니다."}</b>
          {tab==="내 도구"&&<button className="primary" onClick={()=>{
            onlyPinned(false);onlyMine(false);sort("기본순");changeTab("둘러보기");
          }}>{type?labels[type]+" 둘러보기":"마켓 둘러보기"}</button>}
          {filtered?<button className="secondary" onClick={reset}>검색과 필터 지우기</button>:
            tab!=="내 도구"&&tab!=="공유받음"&&<button className="secondary" onClick={()=>{go("manage");if(size)void send(undefined,undefined,undefined,0,true);}}>도구 등록하기</button>}
        </div>}
      </>}
      {catalog?.toolBundles&&(page==="create"||page==="edit")&&<BundleEditor item={page==="edit"?item:undefined} items={bundleItems(catalog)} busy={busy}
        submit={data=>page==="edit"?mutate(data):void send(data)}/>}
      {catalog&&item&&page==="addSelected"&&<BundleAdd item={item} items={bundleItems(catalog)} busy={busy} skills={skills}
        submit={selected=>mutate({action:"market.addSelected",selected})}/>}
      {catalog&&item&&page==="share"&&<div className="tm-share-editor" inert={busy}>
        <ShareTargets account={account} bundle item={{name:item.name,users:item.shareUsers,orgs:item.shareOrgs}}
          catalog={{accounts:catalog.bundleAccounts??{},orgs:catalog.bundleOrgs??[]}}
          save={(users,orgs)=>mutate({action:"market.bundle.share",users,orgs,shareRevision:item.shareRevision})}/>
      </div>}
      {item&&page==="remove"&&<section className="tm-stack">
        <h3>{item.name}</h3>
        <p>이 묶음을 삭제하면 직접 공유와 마켓 게시도 종료됩니다. 각자 추가한 도구와 개인 작업은 그대로 유지됩니다.</p>
        <div className="tm-actions">
          <button className="secondary" disabled={busy} onClick={()=>go("detail")}>취소</button>
          <button className="primary" disabled={busy} onClick={()=>mutate({action:"market.bundle.delete",confirm:true})}>삭제 확인</button>
        </div>
      </section>}
      {catalog&&page==="manage"&&<>
        <Register admin={catalog.admin} skills={skills} act={(action,kind)=>{
          if(kind==="agent"){
            reset();changeTab("둘러보기");filter("agent");go("list");
          }else if(action==="manage"&&kind==="skill"){
            reset();changeTab("내 도구");filter("skill");go("list");
          }else onAction(action,kind);
        }}/>
        <SubmissionBoard items={catalog.items} busy={busy} filter={boardFilter} setFilter={setBoardFilter}
          show={key=>{backTo.current=key;void send(undefined,key);}}/>
      </>}
      {catalog&&page==="notifications"&&<MarketNotifications notices={catalog.notifications??[]} items={catalog.items}
        unread={catalog.unread??0} busy={busy} refresh={()=>void send()}
        mark={(notification,target)=>{
          if(target&&notification)backTo.current=notification;
          const read=target&&catalog.notifications?.find(n=>n.id===notification)?.read;
          void send(read?undefined:{action:"market.read",notification},target);
        }}/>}
      {item&&page==="report"&&<Report {...{item,busy}} submit={mutate}
        reason={reports[selection]??""} setReason={value=>setReports(old=>({...old,[selection]:value}))}/>}
      {catalog&&item&&page==="detail"&&<Detail mergeBlock={mergeBlock} {...{automatic,account,catalog,item,skills,busy,collections}} start={question=>void send(undefined,selection,question)}
        submit={mutate} open={go} continued={continued(item)} act={onAction}
        showMember={tool=>{fromBundle.current=selection;void send(undefined,identity(tool));}}/>}
      {catalog&&item&&page==="publish"&&<Publish {...{catalog,item,busy}} submit={mutate}/>}
      {item&&page==="stop"&&<section className="tm-stack">
        <h3>{item.name}</h3>
        {item.live&&item.status==="pending"&&<p>{version(item,item.live.version)} 게시를 중지하면 {version(item,item.reviewVersion)} 신청도 함께 취소됩니다.</p>}
        <p>{item.kind==="bundle"?"마켓에서 이 묶음을 내릴까요? 직접 공유 대상은 계속 묶음을 열 수 있습니다. 각자 추가한 도구와 개인 작업은 유지됩니다.":
          "마켓에서 이 도구를 내릴까요? 마켓을 통해서만 권한을 받은 사용자는 더 이상 이용할 수 없습니다. 직접 공유와 개인 저장값은 유지됩니다."}</p>
        <div className="tm-actions">
          <button className="secondary" disabled={busy} onClick={()=>go("detail")}>취소</button>
          <button className="primary" disabled={busy} onClick={()=>mutate({action:"market.stop"})}>중지 확인</button>
        </div>
      </section>}
    </div>
  </Modal>;
}
