import type {Kind,MarketItem} from "./ToolMarket";
import {Badge,identity,labels} from "./ToolBundle";
import {Icon} from "./ui";

export type MarketNotice={
  id:string;kind:Kind;source:string;version:string;name:string;action:string;message:string;created:number;read:boolean;
};
export const statuses={private:"미게시",public:"게시 중",pending:"승인 대기",stopped:"게시 중지",rejected:"반려",outdated:"버전 변경"};
export function version(it:{kind:Kind;version:string},v=it.version){
  return it.kind==="skill"||/^[a-f0-9]{64}$/.test(v)?"버전 "+(/^[a-f0-9]{32,}$/.test(v)?v.slice(0,10):v):
    it.kind==="connector"?"버전 "+v:"v"+v;
}
const scopeName=(it:{scope?:string;org?:string})=>it.scope==="org"?it.org:"모두의 행정AI 전체";

export function ReviewStatus({item,publish=false}:{item:MarketItem;publish?:boolean}){
  if(!item.owned||item.kind==="bundle")return null;
  const draft=item.draftChanged;
  const last=item.reviewVersion;
  const pending=item.status==="pending",rejected=item.status==="rejected";
  if(!draft&&!pending&&!rejected&&!item.feedback)return null;
  const current=item.live??item;
  return <section aria-label="게시 진행 상황" className="tm-review">
    {item.published&&!publish&&<p>현재 게시 중 · {scopeName(current)} · {version(item,item.live?.version??item.marketVersion)}</p>}
    {(pending||rejected)&&<p><b>{version(item,last)} 신청 · {pending?"승인 대기":"반려"}</b> · {scopeName(item)}</p>}
    {item.feedback&&<div className="tm-feedback"><b>관리자 의견</b><p>{item.feedback}</p></div>}
    {rejected&&!publish&&<p>{item.blocked?"차단된 버전은 신청할 수 없습니다. 플러그인 관리에서 수정한 새 버전을 등록하세요.":
      "필요한 내용을 원본에서 수정한 뒤 공개할 버전과 자료를 확인하고 다시 신청하세요."}</p>}
    {draft&&<p>현재 편집본 {version(item)}은 마켓에 제출하지 않았습니다. 직접 공유 설정은 별도로 적용됩니다.</p>}
  </section>;
}

type BoardProps={items:MarketItem[];busy:boolean;filter:string;setFilter:(value:string)=>void;show:(key:string)=>void};
export function SubmissionBoard({items,busy,filter,setFilter,show}:BoardProps){
  const mine=items.filter(it=>it.owned&&!it.builtin);
  const filters=[
    ["all","전체"],["pending","승인 대기"],["rejected","반려"],["public","게시 중"],
    ["draft","미제출 변경"],["private","미게시"],["stopped","게시 중지"],["blocked","긴급 차단"],
  ];
  const match=(item:MarketItem,key:string)=>key==="all"||(
    key==="public"?item.published:key==="draft"?item.draftChanged||item.status==="outdated":
      key==="blocked"?item.blocked:item.status===key);
  const rank=(it:MarketItem)=>it.blocked?0:it.status==="rejected"?1:it.status==="pending"?2:it.draftChanged?3:4;
  const selected=mine.filter(item=>match(item,filter)).sort((a,b)=>rank(a)-rank(b)||b.created-a.created||a.name.localeCompare(b.name,"ko"));
  if(!mine.length)return <p>도구를 등록하면 여기에서 마켓 게시와 심사 현황을 관리할 수 있습니다.</p>;
  return <section className="tm-submissions" aria-label="내가 등록한 도구">
    <div className="tm-options"><h3>내가 등록한 도구</h3>
      <select aria-label="게시 상태" value={filter} onChange={e=>setFilter(e.target.value)}>
        {filters.map(([key,title])=><option key={key} value={key}>{title} {mine.filter(it=>match(it,key)).length}</option>)}
      </select>
    </div>
    {!selected.length&&<p>이 상태의 도구가 없습니다.</p>}
    {selected.map(it=><button key={identity(it)} disabled={busy} data-key={identity(it)} aria-label={it.name}
      aria-description={[labels[it.kind],statuses[it.status??"private"],it.feedback].filter(Boolean).join(" · ")}
      onClick={()=>show(identity(it))}>
      <Badge kind={it.kind} name={it.name} sourceGroup={it.sourceGroup}/>
      <span className="tm-summary">
        <b>{it.name}</b>
        <small>{labels[it.kind]} · {version(it)}{it.sharing&&" · 직접 공유 중"}</small>
        <span className="tm-tags">
          {it.published&&<span>{scopeName(it.live??it)} 게시 중 · {version(it,it.live?.version??it.marketVersion)}</span>}
          {it.status&&it.status!=="public"&&<strong>{statuses[it.status]}{it.reviewVersion?" · "+version(it,it.reviewVersion):""}</strong>}
          {it.draftChanged&&<span>미제출 변경</span>}
          {it.blocked&&<strong>긴급 차단</strong>}
        </span>
        {it.feedback&&<span className="tm-description">관리자 의견 · {it.feedback}</span>}
      </span>
      <Icon name="right" size={17}/>
    </button>)}
  </section>;
}

type NoticeProps={notices:MarketNotice[];unread:number;items:MarketItem[];busy:boolean;
  mark:(id?:string,target?:string)=>void;refresh:()=>void};
export function MarketNotifications({notices,unread,items,busy,mark,refresh}:NoticeProps){
  const visible=new Set(items.map(identity));
  return <section className="tm-stack tm-mailbox" aria-label="업무도구 알림" aria-busy={busy}>
    <div className="tm-options">
      <b aria-live="polite">읽지 않은 알림 {unread}건</b>
      <button className="tm-link" disabled={busy||!unread} onClick={()=>mark()}>모두 읽음</button>
      <button className="icon-btn" aria-label="알림 새로고침" disabled={busy} onClick={refresh}><Icon name="refresh" size={17}/></button>
    </div>
    {!notices.length&&<div className="tm-empty"><Icon name="mail" size={28}/><b>도착한 알림이 없습니다.</b>
      <span>검수 결과와 업데이트, 긴급 차단 소식을 이곳에서 확인하세요.</span></div>}
    {notices.map(n=>{
      const target=identity({kind:n.kind,id:n.source});
      const available=visible.has(target);
      return <article key={n.id} className="tm-alert" aria-label={n.name+" · "+n.action} data-unread={!n.read}>
        <div className="tm-options">
          <strong>{!n.read&&<span>새 알림 · </span>}{n.action}</strong>
          <small>{new Date(n.created*1000).toLocaleString("ko-KR",{timeZone:"Asia/Seoul"})}</small>
        </div>
        <b>{n.name} · {labels[n.kind]}{n.version&&" · "+version(n)}</b>
        <p>{n.message}</p>
        <div className="tm-actions">
          {!n.read&&<button className="tm-link" disabled={busy} onClick={()=>mark(n.id)}>읽음 처리</button>}
          {available?<button className="secondary" disabled={busy} data-key={n.id}
            onClick={()=>mark(n.id,target)}>도구 보기</button>:
            <small>현재 목록에서 열 수 없는 도구입니다.</small>}
        </div>
      </article>;
    })}
  </section>;
}
