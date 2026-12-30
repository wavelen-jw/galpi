import {useEffect,useRef,useState,type ReactNode} from "react";
import {Icon,Modal} from "./ui";
import type {Doc} from "./chatTypes";
import {HandoffError,request} from "./Teams";
import {Issues,type Issue} from "./CollectionIssues";
import {stamp} from "./CollectionMail";
import type {Controls,Plan} from "./WeeklyPlan";
import "./weeklyHandoff.css";

export const destinations={department:"과",bureau:"국",office:"실",agency:"기관"};
type Level=keyof typeof destinations;
// A bureau may report directly to the agency or through an office.
export const targetsByPlan:Record<NonNullable<Doc["weeklyPlan"]>,Level[]>={
  personal:["department"],department:["bureau"],bureau:["office","agency"],office:["agency"],agency:[]
};
type Delivery={number:number;time:number;same:boolean;state?:"review"|"applied"|"replaced"};
type Destination={id:string;title:string;name:string;manager:string;level:Level;deadline:string;delivery?:Delivery};
type Directory={number?:number;items:Destination[];delivery?:Delivery;error?:string};
type Receipt={
  route?:"pending"|"active";delivery?:Delivery;
  title:string;name:string;manager:string;deadline:string;start:string;end:string;level:Level;
  file:string;number:number;version:string;previous:boolean;issues:Issue[];
  same:boolean;sent:boolean;review:boolean;time?:number;
};

const reasons:Record<string,string>={
  weekly_handoff_link:"사용할 수 없는 작성 링크입니다. 담당자에게 최신 링크를 요청하세요.",
  weekly_handoff_password:"링크 암호를 확인해 주세요.",
  weekly_handoff_round:"주간업무보고 요청에서 받은 작성 링크를 사용하세요.",
  weekly_handoff_period:"작성 기간이 다른 회차입니다. 이 주의 작성 링크를 확인하세요.",
  weekly_handoff_closed:"마감된 회차입니다. 담당자에게 문의하세요.",
  weekly_handoff_level:"이 링크에는 이 단계의 계획을 제출할 수 없습니다. 상위 담당자의 작성 링크를 확인하세요.",
  weekly_handoff_source:"내가 작성한 개인·과·국·실 주간계획에서 제출할 수 있습니다.",
  weekly_handoff_changed:"저장본이나 제출 상태가 바뀌었습니다. 목록에서 최신 저장본을 다시 열어 주세요.",
  weekly_handoff_stale:"작성 자료가 바뀌었습니다. 주간업무보고에서 변경 내용을 확인한 뒤 제출하세요.",
  weekly_handoff_material:"저장한 한글 문서를 읽을 수 없습니다. 온편집에서 다시 확인하세요.",
  limited:"시도 횟수가 많습니다. 잠시 후 다시 확인하세요."
};

// The link is a credential. Never navigate to it or store it with the plan.
function invitation(value:string){
  try{
    const url=new URL(value.trim());
    const match=/^#join=(T[a-f0-9]{16})\.([a-f0-9]{64})$/.exec(url.hash);
    if(match&&url.origin===location.origin&&!url.username&&!url.password)return {doc:match[1],token:match[2]};
  }catch{/* Incomplete pasted URL. */}
}

function problem(e:unknown,fallback:string){
  const code=e instanceof HandoffError?e.code:"";
  return Object.hasOwn(reasons,code)?reasons[code]:fallback;
}

function deliveryNote(sent:Delivery,current?:number){
  const prior="내 제출본 v"+sent.number+" ("+stamp(sent.time)+")";
  const saved=current?" · 현재 저장본 v"+current:"";
  if(sent.state==="replaced")return prior+saved+" · 다른 버전이 접수됐습니다. 총괄자에게 확인하세요.";
  if(sent.state==="review")return prior+saved+" · 보완 후 수정 제출하세요.";
  if(!sent.same)return prior+saved+" · 저장본이 다릅니다. 변경 내용을 보내려면 수정 제출하세요.";
  return prior+saved+" · "+(sent.state==="applied"?"반영 중":"같은 내용으로 제출한 기록이 있습니다.");
}

type ActionProps=Pick<Controls,"client"|"lock"|"busy">&{
  plan:Pick<Plan,"source"|"edited">;level?:Doc["weeklyPlan"];preferredRoute?:string;children?:ReactNode;
};
type Props=Pick<ActionProps,"plan"|"client"|"lock"|"busy">&{
  next:Level;fileLabel?:string;items:Destination[];preferredRoute?:string;sent:()=>void;
};

export function PlanHandoff(props:ActionProps){
  return <HandoffActions key={props.plan.source} {...props}/>;
}

function HandoffActions({plan,level,preferredRoute,children,client,lock,busy,editor}:ActionProps&{
  editor?:{file:string;disabled:boolean};
}){
  const choices=level&&targetsByPlan[level];
  const [next,show]=useState<Level>();
  const [more,expand]=useState(false);
  const [directory,list]=useState<Directory>();
  const [revision,refresh]=useState(0);
  useEffect(()=>{
    if(!choices?.length)return;
    let active=true;
    request(client,"/weekly/destinations?source="+encodeURIComponent(plan.source))
      .then((data:Directory)=>{if(active)list(data);})
      .catch(e=>{if(active)list({items:[],error:problem(e,"연결한 제출처를 확인하지 못했습니다. 전용 작성 링크를 사용할 수 있습니다.")});});
    return ()=>{active=false;};
  },[client,plan.source,choices,revision]);
  if(!choices?.length)return editor?null:<div className="weekly-line">{children}</div>;
  // Never substitute a different recipient for a revoked assignment. A
  // one-time delivery can provide a receipt, never a reusable destination.
  const items=directory?.items??[];
  const selected=preferredRoute?items.find(r=>r.id===preferredRoute):items.length===1?items[0]:undefined;
  const delivery=selected?.delivery??directory?.delivery;
  const note=directory?.error||(preferredRoute&&!selected?"요청받은 제출처를 다시 확인하세요.":"");
  const actionHint=selected?"제출 전에 받는 곳과 저장본을 확인하세요.":choices.length>1?
    "요청을 보낸 실 또는 기관을 선택하고 제출처를 확인하세요.":"‘"+destinations[choices[0]]+"에 제출’에서 먼저 제출처를 확인하세요.";
  const buttons=<>
    {choices.filter(target=>!selected||more||selected.level===target).map(target=>
      <button type="button" key={target} className={editor?"use-selection":"secondary"} aria-expanded={next===target}
        disabled={!directory||busy||editor?.disabled}
        title={editor?.disabled?"변경한 내용을 저장한 뒤 제출하세요.":selected?.level===target?selected.title:undefined}
        onClick={()=>show(next===target?undefined:target)}>
        {!editor&&<Icon name="send" size={17}/>}{destinations[target]}에 제출
      </button>)}
    {selected&&choices.length>1&&!more&&<button type="button" className={editor?"use-selection":"collection-more"}
      disabled={busy||editor?.disabled} onClick={()=>expand(true)}>다른 제출처</button>}
  </>;
  const form=next&&directory&&<HandoffForm key={next} client={client} plan={plan} next={next} busy={busy||!!editor?.disabled} lock={lock}
    items={items} preferredRoute={preferredRoute} sent={()=>refresh(n=>n+1)} fileLabel={editor?.file}/>;
  if(editor)return <>
    {buttons}
    {next&&<Modal title={destinations[next]+"에 제출"} close={()=>{if(!busy)show(undefined);}}>
      <div className="panel-body weekly-reports weekly-plan editor-handoff">
        {note&&<small>{note}</small>}
        {form}
      </div>
    </Modal>}
  </>;
  return <>
    {selected&&!next&&<small><b>{destinations[selected.level]}에 제출 · {selected.title} · {selected.name}</b> · 총괄 {selected.manager} · {selected.deadline}까지</small>}
    <div className="weekly-line">{children}{buttons}</div>
    {!next&&<small className="personal-send-note plan-delivery-note">
      {!directory?"이번 주 제출처를 확인하고 있습니다…":<>
        {note&&<b>{note} </b>}
        {delivery?deliveryNote(delivery,directory.number):!note&&"저장만으로는 제출되지 않습니다. "+actionHint}
      </>}
    </small>}
    {form}
  </>;
}

function HandoffForm({plan,next,client,lock,busy,fileLabel,items,preferredRoute,sent}:Props){
  const [link,setLink]=useState("");
  const [password,setPassword]=useState("");
  const [protectedLink,protect]=useState(false);
  const [preview,setPreview]=useState<Receipt>();
  const [error,fail]=useState("");
  const pending=useRef(false);
  const label=destinations[next];

  const [routes]=useState(()=>items.filter(item=>item.level===next));
  const [ready,setReady]=useState(false);
  const [manual,paste]=useState(false);
  const [remember,keep]=useState(true);
  const [route,select]=useState("");
  const [checking,check]=useState<"preview"|"confirm">();
  const box=useRef<HTMLFieldSetElement>(null);
  const source=plan.source;
  useEffect(()=>{
    if(ready)box.current?.scrollIntoView({block:"nearest"});
  },[ready,preview,protectedLink,error]);

  useEffect(()=>{
    let active=true;
    async function discover(){
      const choice=preferredRoute?routes.find(r=>r.id===preferredRoute):routes.length===1?routes[0]:undefined;
      if(!choice){setReady(true);return;}
      try{
        // A preview revalidates permissions and never confirms a delivery.
        const item:Receipt=await request(client,"/weekly/handoff","POST",{source,route:choice.id,level:next});
        if(!active)return;
        if(item.level!==next){fail(reasons.weekly_handoff_level);return;}
        select(choice.id);setPreview(item);
      }catch(e){
        if(!active)return;
        if(e instanceof HandoffError&&e.code==="weekly_handoff_password"){
          select(choice.id);protect(true);return;
        }
        fail(problem(e,"연결한 제출처를 확인하지 못했습니다. 이번 주 전용 작성 링크를 사용할 수 있습니다."));
      }finally{
        if(active)setReady(true);
      }
    }
    void discover();
    return ()=>{active=false;};
  },[client,source,next,routes,preferredRoute]);

  function change(toLink:boolean){
    setLink("");setPassword("");protect(false);select("");
    fail("");setPreview(undefined);paste(toLink);
  }

  // Pasting a link, entering a password or changing the recurring grant
  // can only refresh the preview. Only the final button submits a version.
  async function send(destination:string,{confirm=false,url=link,reuse=remember,secret=password}={}){
    if(busy||pending.current||preview?.sent||confirm&&!preview)return;
    const key=destination?{route:destination}:invitation(url);
    if(!key){fail("모두의 행정AI에서 받은 전용 작성 링크 전체를 붙여 넣으세요.");return;}
    pending.current=true;lock(true);check(confirm?"confirm":"preview");fail("");
    try{
      const result:Receipt=await request(client,"/weekly/handoff","POST",{
        source,level:next,...key,password:secret||undefined,...(destination?{}:{remember:reuse}),
        ...(confirm&&preview?{confirm:true,version:preview.version}:{})
      });
      if(result.level!==next){setPreview(undefined);fail(reasons.weekly_handoff_level);return;}
      select(destination);setPreview(result);
      if(result.sent){setLink("");setPassword("");sent();}
    }catch(e){
      setPreview(undefined);
      if(e instanceof HandoffError&&e.code==="weekly_handoff_password"){
        select(destination);protect(true);setPassword("");
        if(!protectedLink)return;
      }
      fail(problem(e,confirm?
        "제출 결과를 확인하지 못했습니다. 제출처를 다시 확인하면 접수 여부를 알 수 있습니다.":
        "제출처를 확인하지 못했습니다. 연결 상태를 확인하고 다시 시도하세요."));
    }finally{
      pending.current=false;lock(false);check(undefined);
    }
  }
  const protectedRoute=protectedLink&&routes?.find(item=>item.id===route);
  const inputRoute=protectedRoute?route:"";
  return <fieldset ref={box} className="plan-handoff" disabled={busy||!!checking} aria-label={label+"에 제출"}>
    {!ready?<small role="status">이번 주 제출처를 확인하고 있습니다…</small>:!preview?<div>
      {fileLabel&&<p>{fileLabel}</p>}
      {!!routes.length&&!manual&&!protectedRoute?<div className="plan-routes">
        <b>이번 주 제출처 선택</b>
        {routes.map(item=><button type="button" className="secondary" key={item.id} onClick={()=>void send(item.id)}>
          {item.title} · {item.name}<small>총괄 {item.manager} · {item.deadline}까지</small>
          {item.delivery&&<small>{deliveryNote(item.delivery)}</small>}
        </button>)}
        <button type="button" className="collection-more" onClick={()=>change(true)}>다른 작성 링크 사용</button>
      </div>:<>
      {protectedRoute?<p>{protectedRoute.title} · {protectedRoute.name}</p>:
      <label>{label}에서 받은 전용 작성 링크를 붙여 넣으세요
        <input autoFocus autoComplete="off" spellCheck={false} aria-label="전용 작성 링크" value={link}
          placeholder="요청 메일이나 총괄자가 보낸 링크" onChange={e=>{
            const url=e.target.value;
            setLink(url);setPassword("");protect(false);fail("");
            if(invitation(url))void send("",{url,secret:""});
          }}/>
        <small>받는 곳을 확인한 뒤 직접 제출하세요.</small>
      </label>}
      {protectedLink&&<label>링크 암호
        <input autoFocus type="password" autoComplete="off" aria-label="링크 암호" value={password}
          onKeyDown={e=>{if(e.key==="Enter"&&password){e.preventDefault();void send(inputRoute);}}}
          onChange={e=>{setPassword(e.target.value);fail("");}}/>
      </label>}
      <div className="weekly-line">
        {(protectedLink||link.trim())&&<button type="button" className="secondary" disabled={protectedLink&&!password}
          onClick={()=>void send(inputRoute)}>{checking?"확인 중…":"제출처 확인"}</button>}
        {!!routes.length&&<button type="button" className="collection-more" onClick={()=>change(false)}>연결한 제출처 보기</button>}
      </div>
      </>}
    </div>:<>
      <div className="plan-handoff-file">
        <b>{preview.sent?"제출처":label+"에 제출 전 확인"} · {preview.title} · {preview.name}</b>
        <small>총괄 {preview.manager} · 제출 기한 {preview.deadline}</small>
        <small>계획 기간 {preview.start} ~ {preview.end}</small>
        <div><Icon name="file" size={16}/>{preview.file} · v{preview.number}</div>
        {!preview.sent&&preview.delivery&&<small className="plan-delivery-note">{deliveryNote(preview.delivery,preview.number)}</small>}
      </div>
      {!!preview.issues.length&&<><b>보완 필요</b><Issues items={preview.issues}/></>}
      {preview.sent?<div role="status" className="handoff-receipt" data-review={preview.review}>
        <b><Icon name="check" size={18}/>{preview.review?"접수 완료 · 보완 필요":preview.same?"이미 제출한 저장본입니다.":preview.previous?"수정 제출 완료":"제출 완료"}
          {preview.time&&<small>{stamp(preview.time)}</small>}</b>
        <small>{preview.review?"표시된 부분을 고쳐 저장한 뒤 수정 제출하세요.":
          "이후에 고친 내용은 수정 제출할 때 반영됩니다."}</small>
        {preview.route==="pending"&&<small>다음 주 연결 요청 중 · 총괄자가 허용하면 링크 없이 제출할 수 있습니다.</small>}
        {preview.route==="active"&&<small>다음 주에도 ‘이번 주 할 일’에서 바로 제출할 수 있습니다.</small>}
        <button type="button" className="collection-more" onClick={()=>change(routes.length<2)}>다른 제출처에 보내기</button>
      </div>:<>
        <small>이 한글 파일만 전달합니다. 총괄자는 AI로 {label} 계획을 작성할 때 사용할 수 있습니다.</small>
        {preview.issues.length > 0?<small>보완 필요로 접수합니다.{preview.previous&&" 이전에 반영한 문서는 유지합니다."}</small>:
          preview.previous&&<small>수정 제출하면 이 파일로 바뀌며 이전 제출본도 남습니다.</small>}
        {!route&&<div className="handoff-repeat">
          <label className="plan-remember">
            <input type="checkbox" checked={remember} onChange={e=>{
              const reuse=e.target.checked;
              keep(reuse);void send("",{reuse});
            }}/>다음 주에도 이 제출처 사용
          </label>
          {remember&&<small>제출할 때 내 이름과 이메일로 연결을 요청합니다. 총괄자가 허용하면 다음 주부터 링크가 필요 없습니다.</small>}
        </div>}
        <div className="weekly-line">
          <button type="button" className="primary" onClick={()=>void send(route,{confirm:true})}>
            {checking==="confirm"?"제출 중…":checking?"확인 중…":preview.previous?"수정 제출":"제출하기"}
          </button>
          <button type="button" className="collection-more" onClick={()=>change(routes.length<2)}>제출처 변경</button>
        </div>
      </>}
    </>}
    {error&&<div role="alert">{error}</div>}
  </fieldset>;
}

export function EditorHandoff({doc,client,disabled}:{doc:Doc;client:Controls["client"];disabled:boolean}){
  const [busy,lock]=useState(false);
  return <HandoffActions client={client} plan={{source:doc.id,edited:doc.series!==doc.id}} level={doc.weeklyPlan}
    busy={busy} lock={lock} editor={{file:doc.name+" · v"+doc.version,disabled}}/>;
}
