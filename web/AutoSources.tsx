import {useLayoutEffect,useMemo,useRef,useState} from "react";
import {marketRequest} from "./marketRequest";
import "./autoSources.css";

export type SourceGroup="law"|"data"|"kosis";
type Group={id:SourceGroup;name:string;enabled:boolean};
type Settings={groups:Group[];consent:"pending"|"granted"|"denied";chatGroups:SourceGroup[]|null};
type Change={consent:"granted"|"denied"}|{group:SourceGroup;enabled:boolean}|{chatGroups:SourceGroup[]|null};
const destinations={law:"www.law.go.kr",data:"www.data.go.kr",kosis:"kosismcp2026.vercel.app"};

export function KosisNotice({host,compact=false}:{host:string;compact?:boolean}) {
  if(host!==destinations.kosis)return null;
  return <small className="kosis-notice">
    {compact ? "KOSIS 통계표 생성 시범서비스를 사용합니다. " : <>
      국가데이터처는 <a href="https://mgmk.kosis.kr/serviceInfo/noticeDetail.do?boardIdx=2553" target="_blank" rel="noreferrer">AI 기반 이용자 맞춤형 KOSIS 통계표 생성 시범서비스</a>를 안내하고 있습니다.{" "}
      <a href={"https://"+destinations.kosis+"/"} target="_blank" rel="noreferrer">연결 서버 안내</a>에는
      “국가통계포털(KOSIS) OpenAPI를 Model Context Protocol 도구로 제공합니다.”라고 명시돼 있습니다.{" "}
    </>}
    통계 조회 조건은 외부 연결 서버로 전송됩니다. 업무에 인용하기 전에 KOSIS 원 통계표와 대조하세요.
  </small>;
}

const sourceBinding=(account:string,workspace:string,chat?:string)=>JSON.stringify([account,workspace,chat]);

export function useAutoSources(account:string,workspace:string,model:string,chat?:string) {
  const scope=useMemo(()=>({account,workspace,model,chat}),[account,workspace,model,chat]);
  const [loaded,load]=useState<{scope:typeof scope;settings?:Settings;error?:string;saveFailed?:boolean;saving?:boolean}>();
  const current=loaded?.scope===scope?loaded:undefined;
  // A new chat has no server-side id yet. Its draft can contain an explicit
  // override (including [] for "all off"), never consent or access grants.
  const binding=sourceBinding(account,workspace,chat);
  const [draft,setDraft]=useState<{binding:string;groups:SourceGroup[]}>();
  const override=draft?.binding===binding?draft.groups:undefined;
  const request=useRef<AbortController|null>(null);
  async function update(change?:Change) {
    if(!account||request.current)return;
    const controller=request.current=new AbortController();
    if(change)load({scope,settings:current?.settings,saving:true});
    try {
      const action=!change?"auto.get":"chatGroups" in change?"auto.chat":"auto.set";
      const {response,result}=await marketRequest(account,{workspace,model,chat,action,...change},controller.signal);
      if(controller.signal.aborted)return;
      if(!response.ok||!Array.isArray(result.groups)) {
        // Older installations can still use the manual connector dialog.
        if(!change&&(response.ok||[400,404].includes(response.status))){load({scope});return;}
        throw Error();
      }
      if(change&&"chatGroups" in change)setDraft(undefined);
      load({scope,settings:result});
      return true;
    }catch {
      if(!controller.signal.aborted)load({scope,saveFailed:!!change||current?.saveFailed,
        error:change?"설정 저장을 확인하지 못해 이 대화의 자동 검색을 끕니다.":"자동 검색 설정을 불러오지 못했습니다."});
    }finally{
      if(request.current===controller)request.current=null;
    }
  }
  useLayoutEffect(()=>{
    setDraft(value=>value?.binding===binding?value:undefined);
    void update();
    return ()=>{request.current?.abort();request.current=null;};
  },[scope]);
  const settings=current?.settings;
  const enabled=settings?.groups.filter(g=>g.enabled).map(g=>g.id)??[];
  const explicit=override&&settings?override.filter(id=>enabled.includes(id)):override;
  const selected=explicit??settings?.chatGroups??null;
  function choose(groups:SourceGroup[]|null){
    if(!chat)setDraft(groups?{binding,groups}:undefined);
    else return update({chatGroups:groups});
    return true;
  }
  function bindDocument(id:string){
    if(override)setDraft({binding:sourceBinding(account,workspace,id),groups:override});
  }
  function restoreDraft(owner:string,space:string,groups?:SourceGroup[]){
    setDraft(owner && groups ? {binding:sourceBinding(owner,space),groups} : undefined);
  }
  // Keep the original request stable across retries. The UI shows only enabled
  // groups and the server intersects the request with current permissions.
  return {settings,enabled,selected,choose,update,saving:current?.saving,error:current?.error,
    saveFailed:current?.saveFailed,draft:override,reset:()=>setDraft(undefined),bindDocument,restoreDraft};
}
export type AutoSources=ReturnType<typeof useAutoSources>;

function ErrorNotice({auto}:{auto:AutoSources}){
  return auto.error?<div className="auto-row" role="alert">{auto.error}
    <button type="button" className="secondary" onClick={()=>void auto.update()}>설정 다시 확인</button>
  </div>:null;
}

function Consent({auto}:{auto:AutoSources}) {
  const {settings,update,saving}=auto;
  if(!settings)return <ErrorNotice auto={auto}/>;
  const {groups,consent}=settings;
  const permitted=consent==="granted";
  if(!groups.length&&!permitted)return null;
  return <div className="auto-consent">
    <span>{!permitted&&<b>AI 자동 검색{consent==="denied"?" 꺼짐":""} · </b>}
      {!permitted&&"허용하면 "}AI가 필요할 때 선택한 외부 자료원에
      검색어와 조회 조건을 보냅니다. 동의는 모든 대화에 적용됩니다.</span>
    {groups.some(g=>g.id==="law")&&<small>법령 검색을 허용하고 이 대화에서 선택하면 AI가 필요할 때 조회합니다. 실제 조회한 법령은 답변 아래 ‘관련 규정·예시 더 보기’에서 확인할 수 있습니다. 목록만 조회된 경우 조문은 표시되지 않습니다.</small>}
    <small>{groups.map(g=>g.name+" ("+destinations[g.id]+")").join(" · ")}</small>
    {groups.some(g=>g.id==="kosis")&&<KosisNotice host={destinations.kosis}/>}
    <div className="auto-row">
      {consent!=="denied"&&<button type="button" className="secondary" disabled={saving}
        onClick={()=>void update({consent:"denied"})}>{permitted?"자동 검색 동의 철회":"사용 안 함"}</button>}
      {!permitted&&<button type="button" className="primary" disabled={saving}
        onClick={()=>void update({consent:"granted"})}>자동 검색 허용</button>}
    </div>
  </div>;
}

export function SourceSwitches({auto,ask}:{auto:AutoSources;ask:(request:{description:string;accept:()=>Promise<void>})=>void}) {
  const {settings,enabled,selected,saving,choose,update}=auto;
  if(auto.error)return <ErrorNotice auto={auto}/>;
  if(!settings?.groups.length)return <small>사용 가능한 자료원이 없습니다.</small>;
  const permitted=settings.consent==="granted";
  const ids=permitted?(selected??enabled):[];
  async function toggle(id:SourceGroup,on:boolean){
    const next=on?[...ids,id]:ids.filter(other=>other!==id);
    if(!permitted){
      const names=settings?.groups.filter(g=>g.enabled).map(g=>g.name+" ("+destinations[g.id]+")").join(", ");
      ask({description:"이 대화에서는 선택한 자료원만 사용합니다. 다른 대화에도 동의가 적용되며 개인 설정에 따라 검색어와 조회 조건을 보낼 수 있습니다.\n"+names,accept:async()=>{if(await choose(next))await update({consent:"granted"});}});
    }else await choose(next);
  }
  return settings.groups.map(({id,name,enabled})=><label key={id}>{name}
    {!enabled&&<small>업무도구에서 활성화</small>}
    <input type="checkbox" role="switch" aria-label={name} disabled={!enabled||saving}
      checked={enabled&&ids.includes(id)} onChange={e=>void toggle(id,e.currentTarget.checked)}/>
  </label>);
}

export function AutoChatSettings({auto}:{auto:AutoSources}) {
  const {settings,enabled,selected,choose,saving}=auto;
  if(!settings?.groups.length)return settings?.consent==="granted"?
    <div className="auto-sources"><Consent auto={auto}/></div>:<ErrorNotice auto={auto}/>;
  const ids=selected??enabled;
  return <div className="auto-sources" role="group" aria-label="이 대화의 AI 자동 검색">
    <b>이 대화의 AI 자동 검색</b>
    <div className="auto-row">
      {settings.groups.map(({id,name,enabled})=><label key={id}>
        <input type="checkbox" aria-label={"이 대화에서 "+name+" 검색"}
          checked={enabled&&ids.includes(id)} disabled={saving||!enabled}
          onChange={event=>choose(event.target.checked?[...ids,id]:ids.filter(other=>other!==id))}/>
        {name}{!enabled&&" (개인 설정 꺼짐)"}
      </label>)}
    </div>
    <div className="auto-row">
      <button type="button" className="secondary" disabled={saving||!ids.length} onClick={()=>choose([])}>이 대화에서 모두 끄기</button>
      <button type="button" className="secondary" disabled={saving||selected===null} onClick={()=>choose(null)}>개인 설정 따르기</button>
    </div>
    <small>{selected===null?"개인 설정을 따릅니다.":"이 대화에만 적용됩니다."} 개인 설정은 업무도구의 커넥터에서 변경할 수 있습니다.</small>
    <Consent auto={auto}/>
  </div>;
}

export function AutoMarketSettings({auto,id}:{auto:AutoSources;id:SourceGroup}) {
  const groups=auto.settings?.groups??[];
  const group=groups.find(g=>g.id===id);
  if(!group)return <ErrorNotice auto={auto}/>;
  const consent=auto.settings?.consent;
  const {saving,update}=auto;
  const state=!group.enabled||consent==="denied"?"꺼짐":consent!=="granted"?"동의 필요":
    auto.selected&&!auto.selected.includes(id)?"이 대화에서 꺼짐":"켜짐";
  return <details className="auto-sources tm-auto">
    <summary>
      <span><b>AI 자동 검색</b> · {state}</span>
      <span className="tm-auto-edit">설정</span>
      <small>조회 조건은 외부로 전송됩니다.{id==="kosis"&&" 통계는 KOSIS 원표와 대조하세요."}</small>
    </summary>
    <div className="tm-auto-options">
      <span>허용하면 모든 대화에서 AI가 선택한 자료원에 검색어와 조회 조건을 보낼 수 있습니다.</span>
      <div className="auto-row">
        {groups.map(g=><label key={g.id}>
          <input type="checkbox" role="switch" aria-label={g.name+" AI 자동 검색"}
            checked={g.enabled} disabled={saving}
            onChange={event=>void update({group:g.id,enabled:event.target.checked})}/>
          <span>{g.name}<small>{destinations[g.id]}</small></span>
        </label>)}
      </div>
      {groups.some(g=>g.enabled&&g.id==="kosis")&&<KosisNotice host={destinations.kosis} compact/>}
      <div className="auto-row">
        {consent!=="denied"&&<button type="button" className="secondary" disabled={saving}
          onClick={()=>void update({consent:"denied"})}>{consent==="granted"?"전체 동의 철회":"모두 사용 안 함"}</button>}
        {consent!=="granted"&&<button type="button" className="primary" disabled={saving||!groups.some(g=>g.enabled)}
          onClick={()=>void update({consent:"granted"})}>선택한 자료원 자동 검색 허용</button>}
        <small>꺼도 직접 조회할 수 있습니다.</small>
      </div>
    </div>
  </details>;
}
