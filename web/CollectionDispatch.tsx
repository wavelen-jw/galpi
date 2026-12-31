import {useEffect,useState} from "react";
import {Modal,Icon} from "./ui";
import {request,type TeamClient} from "./Teams";
import type {Mailbox} from "./WorksMail";
import {failure,stamp} from "./CollectionMail";
import type {Board} from "./Collections";
import "./collectionDispatch.css";

type Mode="request"|"remind"|"bot";
type Row={key:string;target:string;name:string;email:string;link:string;reason:string;time:number|null;status:string};
type Plan={subject:string;deadline:string;rows:Row[]};
type Props={remind?:boolean;board:Board;client:TeamClient;mailbox:Mailbox;busy:boolean};
const labels:Record<string,string>={accepted:"접수",failed:"거절",unknown:"접수 확인 필요",paused:"연결·한도 확인",skipped:"발송 제외"};

export function Dispatch(props:Props){
  const [mode,open]=useState<Mode|undefined>(props.remind?"remind":undefined);
  const [sent,mark]=useState(false);
  const {targets,mail,applied}=props.board;
  if(!props.mailbox.works?.available||(!mail&&!targets.some(t=>t.emails?.length)))return null;
  const dispatch=props.mailbox.works.dispatch!==false;
  const first=!sent&&!props.board.sent&&!applied&&!mail;
  const waiting=targets.filter(t=>t.status==="waiting").length;
  return <div className="dispatch-buttons">
    {dispatch&&<>
    {first&&<div><b>기관에 작성 링크 보내기</b><small>받는 기관과 안내문을 확인한 뒤 발송하세요.</small></div>}
    {first?<button className="primary" disabled={props.busy} onClick={()=>open("request")}><Icon name="mail" size={16}/>요청 메일 발송</button>:
      <details><summary>요청 메일 관리</summary>
        <small>{props.board.sent?"네이버웍스 접수 "+props.board.sent+"통":"이미 보낸 요청에 연결된 업무입니다."} 기관에 링크를 추가로 보낼 때만 사용하세요.</small>
        <button className="secondary" disabled={props.busy} onClick={()=>open("request")}>요청 메일 발송</button>
      </details>}
    {!!waiting&&<button className="secondary" disabled={props.busy} onClick={()=>open("remind")} aria-label="미제출 재안내">미제출 {waiting}곳 재안내</button>}
    </>}
    {!!waiting&&props.mailbox.works.features?.includes("remind")&&<button className="secondary" disabled={props.busy} onClick={()=>open("bot")}>미제출 기관 봇 알림</button>}
    {mode&&(dispatch||mode==="bot")&&<Compose key={props.board.id} {...props} mode={mode} acceptedRequest={()=>mark(true)} close={()=>open(undefined)}/>}
  </div>;
}

function Compose({client,board,mailbox,mode,close,acceptedRequest}:Props & {mode:Mode;acceptedRequest:()=>void;close:()=>void}){
  const bot=mode==="bot",reminder=mode!=="request";
  const path="/collections/"+board.id+"/dispatch";
  const [editing,change]=useState(false);
  const [note,edit]=useState(reminder?"아직 제출되지 않아 다시 안내드립니다. 기한 내 자료를 제출해 주세요.":"아래 링크에서 한글 서식을 작성해 제출해 주세요.");
  const [plan,load]=useState<Plan>();
  const [error,fail]=useState("");
  const [sending,lock]=useState(false);
  const [results,finish]=useState<Record<string,string>>();
  const [reload,refresh]=useState(0);
  const [retryOnly,restrict]=useState<Set<string>>();
  const [sample,select]=useState("");
  const [omitted,omit]=useState(new Set<string>());
  useEffect(()=>{
    let active=true;
    request(client,path+"?mode="+mode).then(p=>{if(active)load(p);}).catch(e=>{if(active)fail(failure(e));});
    return ()=>{active=false;};
  },[client,path,mode,reload]);
  const state=new Map(board.targets.map(t=>[t.id,t.status]));
  const reason=(r:Row)=>r.reason||(reminder&&state.get(r.target)!=="waiting"?"미제출 아님":"");
  const rows=plan?.rows??[];
  const address=(r:Row)=>r.target+" "+r.email;
  const eligible=rows.filter(r=>!reason(r)&&(!retryOnly||retryOnly.has(address(r))));
  const selected=eligible.filter(r=>!omitted.has(r.key));
  const excluded=rows.filter(reason);
  const item=selected.find(r=>r.key===sample)??selected[0];
  const count=new Set(selected.map(r=>r.target)).size;
  const previously=selected.filter(r=>r.status==="accepted").length;
  const grant=mailbox.works;
  const ready=bot?grant?.connected:grant?.canSend;
  const accepted=Object.values(results??{}).filter(s=>s==="accepted").length;
  const retry=rows.filter(r=>results&&["failed","paused","skipped"].includes(results[r.key]));
  function reset(){
    restrict(new Set(retry.map(address)));
    omit(new Set());
    load(undefined);finish(undefined);fail("");refresh(n=>n+1);
  }
  async function send(){
    if(!grant||!ready||!selected.length||sending)return;
    lock(true);fail("");
    try{
      const receipt=await request(client,path,"POST",{mode,note,generation:grant.generation,keys:selected.map(r=>r.key)});
      finish(receipt);
      if(!reminder&&Object.values(receipt).every(r=>r==="accepted"))acceptedRequest();
    }catch(e){
      fail(failure(e)+" 발송 결과를 다시 열어 확인하세요. 접수 여부가 불분명한 건은 보낸메일함에서 확인하세요.");
    }finally{lock(false);}
  }
  return <Modal title={bot?"미제출 기관 봇 알림":reminder?"미제출 기관 재안내":"네이버웍스 요청 메일 발송"} variant="collection dispatch" close={()=>{if(!sending)close();}}>
    <div className="panel-body">
      {error&&<p role="alert">{error}</p>}
      {!plan&&!error&&<p role="status">기관별 주소와 작성 링크를 확인하고 있습니다.</p>}
      {results?<div>
        <strong role="status">네이버웍스 접수 {accepted}건 · 전체 {Object.keys(results).length}건</strong>
        {!bot&&accepted>0&&!board.mail&&<p>발송한 요청의 HWPX 회신도 자동으로 확인합니다.</p>}
        <p>접수 후 실제 배달 여부는 네이버웍스에서 확인하세요. 접수 확인이 필요한 건은 자동으로 다시 보내지 않습니다.</p>
        <ul>{rows.filter(r=>results[r.key]).map(r=><li key={r.key}>{r.name} · {r.email} <b>{labels[results[r.key]]}</b></li>)}</ul>
        {!!retry.length&&<button className="secondary" onClick={reset}>미발송 건 다시 확인</button>}
      </div>:plan&&<>
        <strong role="status">{count}곳 · {selected.length}통</strong>
        <p>{reminder?"기관 목록의 검색·필터와 관계없이 전체 미제출 기관에서 선택합니다. 발송 직전에 작성 중이거나 제출 이력이 있는 기관은 제외합니다. ":""}
          {bot?"선택된 기관별로 본인에게만 보이는 봇 메시지와 전용 링크를 보냅니다.":"기관마다 전용 링크가 담긴 메일을 한 주소씩 따로 보냅니다."} {!bot&&!board.mail&&"발송 후 이 요청에 대한 HWPX 회신을 자동으로 확인합니다."}</p>
        {reminder&&eligible.length>0&&<div className="roster-picker" role="group" aria-label="재안내 수신처 선택">
          <label><input type="checkbox" checked={selected.length===eligible.length} disabled={sending}
            onChange={e=>omit(e.target.checked?new Set():new Set(eligible.map(r=>r.key)))}/> 전체 선택 · {eligible.length}통</label>
          <ul>{eligible.map(r=><li key={r.key}><label>
            <input type="checkbox" checked={!omitted.has(r.key)} disabled={sending}
              onChange={e=>{
                const next=new Set(omitted);
                if(e.target.checked)next.delete(r.key);else next.add(r.key);
                omit(next);
              }}/> {r.name} · {r.email}
          </label></li>)}</ul>
        </div>}
        {!!previously&&<p role="status">이미 재안내한 {previously}건에 다시 보냅니다.</p>}
        {!!excluded.length&&<details open={!selected.length}>
          <summary>제외 내역 {excluded.length}건</summary>
          <ul>{excluded.map(r=><li key={r.key}>{r.name} · {r.email} {reason(r)} {r.time&&stamp(r.time)}</li>)}</ul>
        </details>}
        {item&&<>
          <label>받는 기관별 미리보기
            <select value={item.key} onChange={e=>select(e.target.value)}>
              {selected.map(r=><option key={r.key} value={r.key}>{r.name} · {r.email}{r.time?" · 최근 "+stamp(r.time):""}</option>)}
            </select>
          </label>
          <b>{plan.subject}</b>
          <div className="dispatch-letter">
            {item.name} 담당자님께
            {editing?<textarea aria-label="메일 안내문" rows={3} value={note} disabled={sending} onChange={e=>edit(e.target.value)}/>:
              <p className="dispatch-note">{note}</p>}
            <button type="button" className="collection-more" disabled={sending} onClick={()=>change(!editing)}>{editing?"미리보기":"안내문 수정"}</button>
            <br/>
            제출 기한 {plan.deadline}<br/><details><summary>기관 전용 작성 링크 확인</summary><small>{item.link}</small></details>
            {!bot&&"작성 후 ‘제출하기’를 눌러 주세요. 링크는 해당 기관 안에서만 공유해 주세요."}
          </div>
          {bot&&!grant?.connected&&<button className="secondary" onClick={()=>void mailbox.connect()}>본인 계정 연결</button>}
          {!bot&&grant?.allowSend===false&&<p>기관에서 메일 발송을 허용하지 않았습니다.</p>}
          {!bot&&!grant?.canSend&&grant?.allowSend!==false&&<>
            <p>메일 발송 권한을 연결한 뒤 아래에서 발송을 결정합니다. 기존에 연결한 계정으로 로그인하세요.</p>
            <button className="secondary" disabled={mailbox.busy} onClick={()=>void mailbox.connect(true)}>
              {mailbox.busy?"연결 확인 중…":"네이버웍스 발송 권한 연결"}</button>
            {mailbox.error&&<p role="alert">{mailbox.error}</p>}
          </>}
        </>}
      </>}
    </div>
    <footer>
      <button className="secondary" disabled={sending} onClick={close}>{results?"확인":"취소"}</button>
      {!results&&item&&<button className="primary" disabled={!ready||mailbox.busy||!!error||sending}
        onClick={()=>void send()}>{sending?"발송 중…":selected.length+"통 발송"}</button>}
    </footer>
  </Modal>;
}
