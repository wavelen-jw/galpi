import {useEffect,useState} from "react";
import {Icon,Modal} from "./ui";
import {ConfirmDialog,type Confirmation} from "./ConfirmAction";
import "./experience.css";

// First-page crops from experience.sample_file via card_preview.render.
const previews:Record<string,string>={
  "시범 운영 계획":new URL("./practice-plan.webp",import.meta.url).href,
  "만족도 조사":new URL("./practice-survey.webp",import.meta.url).href,
  "예산 집행 내역":new URL("./practice-budget.webp",import.meta.url).href,
};

type Draft={title:string;body:string;id?:string;kept?:boolean};
type Desk={installed:boolean;revision:string;documents:Draft[];samples:Draft[]};
type Props={
  request:(path:string,method?:string,body?:unknown)=>Promise<Desk>;
  sample:(index:number)=>Promise<Response>;
  changed:(installed:boolean)=>void;
  close:()=>void;
};

const branches=[["가람도서관",320],["누리도서관",280],["다온도서관",400]] as const;
const project="공공도서관 야간 개방";
const tasks=["보고서 작성","공동편집","서식 채우기","문서 취합","파일 합치기"];
const formats=["사업 카드","성과 제출서","회의 안건"];
function download(doc:Draft,file?:Blob){
  const a=document.createElement("a");
  a.download=(doc.title.trim().replace(/[\\/:*?"<>|]/g,"_")||"체험 문서")+(file?".hwpx":".txt");
  a.href=URL.createObjectURL(file??new Blob(["\ufeff",doc.body],{type:"text/plain;charset=utf-8"}));
  document.body.append(a);a.click();a.remove();
  setTimeout(()=>URL.revokeObjectURL(a.href),30000);
}

function Practice({edit,files}:{edit:(d:Draft)=>void;files:Draft[]}){
  const [task,pick]=useState(0);
  const [format,setFormat]=useState(0);
  const [submitted,receive]=useState(0);
  const [order,arrange]=useState([0,1,2]);
  const total=branches.slice(0,submitted).reduce((s,b)=>s+b[1],0);
  return <>
    <div className="practice-banner">
      <small>가상 사업 · 4월~6월</small>
      <h3>{project}</h3>
      <p>퇴근 후에도 책을 빌릴 수 있도록 세 곳의 도서관을 밤 9시까지 열었습니다. 이제 운영 결과를 정리해 보세요.</p>
    </div>
    <div className="practice-tasks">{tasks.map((t,i)=><button key={t} aria-pressed={task===i}
      onClick={()=>pick(i)}>{t}</button>)}</div>
    <section className="practice-step">
      {task===0&&<>
        <h4>자료 세 개를 한 장으로 요약하기</h4>
        <p>질문 예시 “시범 운영 결과를 만족도와 예산 집행률 중심으로 정리해 줘.”</p>
        <button className="primary" onClick={()=>edit({title:"야간 개방 결과보고",body:project+" 결과보고\n\n1. 운영 개요\n4~6월 시립 도서관 3곳의 평일 개방 시간을 3시간 연장함.\n\n2. 성과\n응답자 200명 중 174명 만족(87%). 예산 1,200만 원 중 960만 원 집행(80%).\n\n3. 다음 단계\n야간 귀가 안내와 좌석 확대 방안 검토."})}>예시 답변 열고 다듬기</button>
      </>}
      {task===1&&<>
        <h4>동료의 수정 의견 검토하기</h4>
        <p>실제 공동편집은 왼쪽 공동편집 메뉴에서 문서를 열고 초대 링크를 공유하면 시작됩니다. 여기서는 제안 내용을 미리 연습합니다.</p><p>초안 평일 개방 시간을 연장합니다.</p>
        <p>시설팀 · 가상 동료 “몇 시까지인지 넣어 주세요.”</p>
        <button className="primary" onClick={()=>edit({title:"야간 개방 안내문",body:"4월부터 6월까지 평일 도서관 개방 시간을 오후 6시에서 오후 9시로 연장합니다."})}>의견 반영해 편집하기</button>
      </>}
      {task===2&&<>
        <h4>같은 사업을 서로 다른 서식으로 제출하기</h4>
        <p>제출처에 따라 필요한 항목이 달라집니다. 서식을 골라 보세요.</p>
        <select aria-label="제출 서식" value={format} onChange={e=>setFormat(Number(e.target.value))}>
          {formats.map((name,i)=><option key={name} value={i}>{name}</option>)}</select>{" "}
        <button className="primary" onClick={()=>edit({title:formats[format],body:"사업명 "+project+"\n"+[
          "기간 4~6월\n규모 3개 관\n예산 1,200만 원","만족도 87%\n예산 집행률 80%","안건 야간 이용 편의 개선\n논의 사항 귀가 안내 및 좌석 확대"][format]})}>채운 서식 열기</button>
      </>}
      {task===3&&<>
        <h4>도서관별 야간 이용 건수 모으기</h4>
        <p aria-live="polite">{submitted} / 3곳 제출 · 총 {total.toLocaleString()}건</p>
        {submitted<3?<button className="primary" onClick={()=>receive(submitted+1)}>{branches[submitted][0]} 제출 체험</button>
          :<button className="primary" onClick={()=>edit({title:"이용 실적 취합본",body:branches.map(([name,n])=>name+" "+n+"건").join("\n")+"\n합계 "+total+"건"})}>취합본 열기</button>}
      </>}
      {task===4&&<>
        <h4>자료를 원하는 순서대로 합치기</h4>
        {order.map((n,i)=><p key={n}>{i+1}. {files[n].title} {i>0&&<button className="secondary" onClick={()=>{
          const next=[...order];next.splice(i,1);next.splice(i-1,0,n);arrange(next);
        }}>위로</button>}</p>)}
        <button className="primary" onClick={()=>edit({title:"야간 개방 합본",body:order.map(n=>files[n].title+"\n"+files[n].body).join("\n\n")})}>본문 합치기</button>
      </>}
    </section>
    <h4>예시 자료 · 원본은 그대로 유지됩니다</h4>
    <div className="practice-files practice-samples">{files.map(d=>
      <button key={d.title} onClick={()=>edit(d)}>
        {previews[d.title]&&<img src={previews[d.title]} width="480" height="240" alt=""/>}
        <span><Icon name="file"/>{d.title}.hwpx</span>
      </button>)}</div>
  </>;
}

export function Experience({request,changed,close,sample}:Props){
  const [desk,setDesk]=useState<Desk>();
  const [draft,edit]=useState<Draft>();
  const [original,remember]=useState<Draft>();
  const [confirm,ask]=useState<Confirmation>();
  const [uninstall,choose]=useState(false);
  const [busy,pending]=useState(false);
  const [error,fail]=useState("");
  const [note,notify]=useState("");
  useEffect(()=>{
    let active=true;
    request("/experience").then(d=>{if(active)setDesk(d);},()=>{if(active)fail("체험 자료를 열 수 없습니다. 다시 열어 주세요.");});
    return ()=>{active=false;};
  },[request]);
  const dirty=draft&&draft!==original;
  useEffect(()=>{
    if(!dirty)return;
    const protect=(e:BeforeUnloadEvent)=>{e.preventDefault();e.returnValue=true;};
    window.addEventListener("beforeunload",protect);
    return ()=>window.removeEventListener("beforeunload",protect);
  },[dirty]);
  function open(doc?:Draft){
    notify("");fail("");edit(doc);remember(doc);
  }
  function back(){
    if(busy)return;
    if(!draft){close();return;}
    if(!dirty){open();return;}
    ask({title:"편집을 그만둘까요?",description:"저장하지 않은 내용은 사라집니다.",action:"편집 끝내기",run:()=>open(),danger:true});
  }
  async function update(action:"save"|"remove"|"install"|"keep"|"erase",message:string){
    if(!desk||busy)return;
    pending(true);fail("");choose(false);
    try{
      const next=await request("/experience","POST",{revision:desk.revision,action,
        ...(action==="save"?draft&&{title:draft.title,body:draft.body,id:draft.id}:action==="remove"?{id:draft?.id}:{})});
      setDesk(next);changed(next.installed);open();notify(message);
    }catch(e){fail((e as Error).message);}
    finally{pending(false);}
  }
  async function getExample(index:number,doc:Draft){
    pending(true);fail("");
    try{
      const r=await sample(index);
      if(!r.ok||!r.headers.get("content-type")?.startsWith("application/octet-stream"))throw Error();
      download({...doc,title:"온AI 예시 "+doc.title},await r.blob());
    }catch{fail("예시 파일을 내려받지 못했습니다. 체험 업무공간을 다시 열어 주세요.");}
    finally{pending(false);}
  }
  const index=original&&desk?desk.samples.indexOf(original):-1;
  const count=desk?.documents.filter(d=>!d.kept).length??0;
  const erase=()=>ask({title:"체험 업무공간을 삭제할까요?",description:count?
    "이번에 작성한 문서 "+count+"개도 함께 삭제됩니다. 이전에 보관한 문서는 유지됩니다.":"예시 자료가 사라집니다. 내 업무공간 전체에서 다시 설치할 수 있습니다.",
    danger:true,action:"삭제 확인",run:()=>void update("erase","체험 업무공간을 삭제했습니다.")});
  return <Modal title="온AI 체험하기" variant="practice" close={back}>
    <div className="panel-body">
      {error&&<p role="alert">{error}</p>}
      {note&&<p role="status">{note}</p>}
      {!desk&&!error&&<p>체험 자료 여는 중…</p>}
      {desk&&<fieldset disabled={busy}>
        {desk.installed&&<div hidden={!!draft}><Practice files={desk.samples} edit={open}/></div>}
        {draft?<><button className="secondary" onClick={back}>목록으로</button>
          {index>=0&&<p>본문을 수정하면 별도 텍스트 문서로 저장됩니다. 내려받은 파일을 일반 문서함에 올리면 일반 문서의 AI 설정이 적용됩니다.</p>}
          <label>문서 이름<input maxLength={80} value={draft.title} onChange={e=>edit({...draft,title:e.target.value})}/></label>
          <label>본문<textarea aria-label="본문" maxLength={12000} value={draft.body} onChange={e=>edit({...draft,body:e.target.value})}/></label>
          <div className="practice-actions">
            <button className="primary" disabled={!draft.title.trim()||!draft.body.trim()} onClick={()=>void update("save","내 체험 문서에 저장했습니다.")}>{draft.id?"변경 저장":"내 문서로 저장"}</button>
            {index>=0&&<button className="secondary" onClick={()=>void getExample(index,desk.samples[index])}>예시 원본 HWPX 내려받기</button>}
            <button className="secondary" onClick={()=>download(draft)}>TXT 내려받기</button>
            {draft.id&&<button className="secondary danger" onClick={()=>ask({title:"문서를 삭제할까요?",description:draft.title+" 문서를 복구할 수 없습니다.",danger:true,action:"문서 삭제",run:()=>void update("remove","문서를 삭제했습니다.")})}>문서 삭제</button>}
          </div>
        </>:<>
          {!desk.installed&&<div className="practice-banner"><h3>온AI 체험 업무공간</h3>
            <p>가상 도서관 사업으로 보고서 작성부터 공동편집, 문서 취합까지 연습하세요.</p>
            <button className="primary" onClick={()=>void update("install","체험 업무공간을 설치했습니다.")}>체험 업무공간 설치</button></div>}
          <div className="practice-actions"><h4>내 체험 문서 · {desk.documents.length}/20</h4>
            {desk.installed&&<button className="secondary" onClick={()=>open({title:"",body:""})}>+ 새 문서</button>}</div>
          <div className="practice-files">{desk.documents.map(d=><button key={d.id} onClick={()=>open(d)}>{d.kept?"보관 · ":""}{d.title}</button>)}</div>
          {desk.installed&&<button className="secondary danger" onClick={()=>count?choose(true):erase()}>체험 업무공간 삭제</button>}
        </>}
      </fieldset>}
      <p className="practice-note">가상 체험으로 실제 AI 호출·공유·발송은 없습니다. 예시와 내 체험 문서는 일반 업무의 AI 검색과 기억에 사용되지 않습니다.</p>
      {confirm&&<ConfirmDialog {...confirm} close={()=>ask(undefined)}/>}
      {uninstall&&<Modal title="작성한 문서를 보관할까요?" variant="organize" close={()=>choose(false)}>
        <div className="panel-body"><p>작성하거나 수정해 저장한 문서 {count}개는 내 업무공간 전체에서 다시 열 수 있습니다.</p>
          <div className="practice-actions"><button className="secondary" data-initial-focus onClick={()=>choose(false)}>취소</button>
          <button className="primary" onClick={()=>void update("keep","작성한 문서를 보관하고 체험 업무공간을 삭제했습니다.")}>작성한 문서만 보관</button>
          <button className="secondary danger" onClick={()=>{choose(false);erase();}}>모두 삭제</button></div></div></Modal>}
    </div>
  </Modal>;
}
