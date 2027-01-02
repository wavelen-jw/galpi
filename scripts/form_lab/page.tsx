import {decide} from "./decide";
import {ttl} from "./draftVault";
import {useSubmissionDraft,matching} from "./submissionDraft";
import {ReceiptNote,deliver,edit as editCopy} from "./Delivery";
import {api,host,bind,collect,draftSaveError,type Launch,type Link} from "./member";
import {Publish,Shelf,SaveButton,Share} from "./Shelf";
import {Draft} from "./Draft";
import {PictureGallery} from "./PictureGallery";
import {LocalForms,type Opened} from "./browser/client";
import {useLabRequest} from "./request";
import {Examples,sampleInputs,type Example} from "./Examples";
import {parse,serialize,type Inputs} from "./entry";
import {useEffect,useMemo,useRef,useState} from "react";
import {createRoot} from "react-dom/client";
import {PositionReview} from "./PositionReview";
import {hostApi,explain} from "../../web/onedit";
import type {LayoutMap} from "../../web/layoutProposal";
import "../../web/style.css";
import "../../web/skillStudio.css";
import "./page.css";
import "./workspace.css";
import "./member.css";
import {Topbar,CopyView} from "./Workspace";

declare const __DEMO_PRESS__:string, __DEMO_PLAN__:string;
type Recipient={example?:Example;link?:Link;label?:string;restored?:{values:Inputs;mapping?:LayoutMap};original?:File;refs:File[];plan?:Awaited<ReturnType<LocalForms["recipient"]>>};
type Source=Opened&{reply?:Recipient;shared?:Awaited<ReturnType<LocalForms["openShared"]>>;demo?:string;restored?:number;name:string;upload?:boolean;local:LocalForms};
type Result={file:string;info:{layoutChanges?:string[];layoutNotes?:string[];filled:string[];included?:string[];excluded?:string[];pending?:string[];unplaced?:string[];retained?:string[];omittedPictures?:number}};
const prefix="";
function authFor(handle:string,request:typeof fetch,local:LocalForms){
  const headers:Record<string,string>={"X-Form-Lab":"1","X-Source":handle};
  if(local)headers["X-Local-Form"]="1";
  return {request,apiRoot:prefix,headers};
}
function download(data:Blob,name:string){
  const url=URL.createObjectURL(data);
  const a=document.createElement("a");a.href=url;a.download=name;a.click();
  setTimeout(()=>URL.revokeObjectURL(url),30000);
}
function documentBlob(file:string){
  return new File([Uint8Array.from(atob(file),c=>c.charCodeAt(0))],"서식 작성본.hwpx",{type:"application/hwp+zip"});
}

function Work({source,exit,progress,reopen,writeForm,rescope}:{rescope:(bounds:number[])=>void;writeForm:(file:File)=>void;source:Source;reopen:(s:Source)=>void;exit:()=>void;progress:string}){
  const {local,shared,reply}=source;
  const received=useMemo(()=>source.preview?documentBlob(source.preview):reply?.original,[source.preview,reply]);
  const blank=shared?{file:shared.file,name:shared.name}:undefined;
  const [art,pickArt]=useState(source.choices?.[0]??"");
  const [artBusy,setArtBusy]=useState(false);
  const pictures=source.pictures??[];
  const current=pictures.flatMap((p,i)=>p.kept?[i]:[]);
  const [picked,pick]=useState<number[]>();
  async function applyPictures(){
    if(!local||!picked||busy)return;
    if((map||source.restored)&&!window.confirm("원본에서 다시 엽니다. 위치 연결, PNG 교체와 입력한 원고가 초기화됩니다. 계속할까요?"))return;
    wait(true);setArtBusy(true);fail("");
    try{
      const opened=await local.selectPictures(picked);
      reopen({...opened,name:source.name,upload:true,local});
    }catch(e){fail(explain(e));}
    finally{wait(false);setArtBusy(false);}
  }
  async function restore(file:File){
    if(!local||!art||busy)return;
    if(!window.confirm("선택한 PNG로 이 그림을 교체합니다. 성공하면 위치 연결을 초기화합니다. 계속할까요?"))return;
    wait(true);setArtBusy(true);fail("");
    try{
      const opened=await local.replace(art,file);
      reopen({...opened,pictures:source.pictures,applied:source.applied,name:source.name,upload:true,local,restored:(source.restored??0)+1,converted:source.converted});
    }catch(e){fail(e instanceof Error && e.message==="editor_template"?"그림을 읽지 못했습니다. 한 장짜리 PNG인지 확인하세요.":explain(e));}
    finally{wait(false);setArtBusy(false);}
  }
  const {request,waiting}=useLabRequest(local);
  const [auth]=useState(()=>authFor(source.handle,request,local));
  const [press,mode]=useState(shared?.press??reply?.plan?.press??(!source.upload||source.demo==="press"));
  const [map,save]=useState<LayoutMap|undefined>(reply?.restored?.mapping??shared?.mapping??reply?.plan?.mapping);
  const [editing,edit]=useState(!reply);
  const [choices,setChoices]=useState<string[][]>([]);
  const [text,write]=useState("");
  const [error,fail]=useState("");
  const [busy,wait]=useState(false);
  const [result,fill]=useState<Result>();

  const [paste,toggle]=useState(false);
  const [dirty,mark]=useState(false);
  const [values,setValues]=useState<Inputs>(()=>Object.assign(Object.create(null),reply?.restored?.values));
  const saved=useRef<{text:string;values:Inputs}|undefined>(undefined);
  const [sample,replace]=useState("");
  const dialog=useRef<HTMLDialogElement>(null);
  const names=reply&&!map?["제목","본문"]:[...new Set(Object.values(map?.slots??{}).filter(x=>x!=="비우기"))];
  const active=paste?parse(text,names):values;
  const missing=names.filter(k=>!Object.hasOwn(active,k)||!active[k]?.trim());
  const omitted=names.includes("전체")?[]:Object.keys(values).filter(k=>k!=="전체"&&values[k]?.trim()&&!names.includes(k)
    &&!(["온라인시점","지면시점"].includes(k)&&names.includes("보도시점")));
  const manuscript=paste?text:serialize(values,names);
  const originalPaste=useRef<string|undefined>(undefined);
  function chooseSample(body:string){
    saved.current=undefined;originalPaste.current=body;write(body);setValues(parse(body,names));mark(false);fill(undefined);dialog.current?.close();
  }
  const file={name:source.name,frontOnly:source.frontOnly,handle:source.handle,workspace:"",version:1,id:source.handle,method:"document"};
  async function accept(mapping:LayoutMap,tableValues?:Inputs){
    if(reply){
      // Preserve the draft across placement corrections, including a single renamed field.
      const changed=Object.assign(Object.create(null),tableValues??values);
      const next=new Set(Object.values(mapping.slots));
      if(!tableValues)for(const [id,old] of Object.entries(map?.slots??{})){
        const name=mapping.slots[id];
        if(name&&name!=="비우기"&&!next.has(old)&&changed[old]&&!changed[name]){
          changed[name]=changed[old];delete changed[old];
        }
      }
      setValues(changed);save(mapping);edit(false);fill(undefined);fail("");window.scrollTo(0,0);return;
    }
    wait(true);fail("");
    try{
      const samples=await hostApi<string[][]>(auth,"texts",{mapping,press});
      setChoices(samples);save(mapping);edit(false);fill(undefined);
      if(!map){
        const body=source.demo==="plan"?"사업명: 우리 동네 문화 교실\n주관부처: 평생교육과\n협조기관: 가람문화원\n기간: 9월 1일 ~ 11월 30일\n소요예산: 300만 원":source.upload&&!source.demo?"":samples[source.demo?0:1][1];
        originalPaste.current=body;write(body);setValues(parse(body,Object.values(mapping.slots)));
      }
      window.scrollTo(0,0);
    }catch(e){fail(explain(e));}finally{wait(false);}
  }
  const ready=!!map&&!editing&&!!manuscript.trim()&&manuscript.length<=60000&&(paste||missing.length<names.length);
  const [pending,refresh]=useState(false);
  const previewFile=useMemo(()=>result?documentBlob(result.file):undefined,[result]);
  const blankFile=useMemo(()=>shared?documentBlob(JSON.parse(shared.file).document):undefined,[shared]);
  async function downloadWhole(){
    if(!local||!source.packet||!previewFile||!window.confirm("전체본에는 작성 영역 밖의 원문과 개인정보가 포함될 수 있습니다. 내 PC에 저장할까요?"))return;
    wait(true);
    try{download(documentBlob(await local.packetCopy(previewFile,source.packet)),"전체-작성본.hwpx");}
    catch(e){fail(e instanceof Error?e.message:"전체본을 만들 수 없습니다.");}
    finally{wait(false);}
  }
  function payload(){
    return {mapping:map,text:manuscript,inputs:paste?undefined:Object.fromEntries(names.filter(k=>!missing.includes(k)).map(k=>[k,values[k]]))};
  }
  // Coalesce keystrokes, including while a previous render is still in the worker.
  const running=useRef<Promise<void>|undefined>(undefined);
  useEffect(()=>{
    if(!ready){refresh(false);fill(undefined);return;}
    let stale=false;
    fail("");refresh(true);
    const timer=setTimeout(async()=>{
      await running.current;
      if(stale)return;
      running.current=hostApi<Result>(auth,"fill",payload()).then(data=>{if(!stale)fill(data);})
        .catch(err=>{if(!stale){fill(undefined);fail(explain(err));}})
        .finally(()=>{if(!stale)refresh(false);});
    },450);
    return ()=>{stale=true;clearTimeout(timer);};
  },[local,ready,map,text,values,paste]);
  const [savedNote,note]=useState("");
  const [sent,submitted]=useState<File>();
  const [sending,sendingNow]=useState(false);
  const recovery=useSubmissionDraft(reply?.link,values,!!sent);
  const previous=recovery.previous;
  const restored=previous?matching(previous.values,names):{};
  const moved=previous&&previous.version!==reply?.link?.version;
  const gone=previous?Object.keys(previous.values).filter(k=>!Object.hasOwn(restored,k)&&previous.values[k].trim()):[];
  useEffect(()=>{if(!sent)note("");},[map,values,sent]);
  async function saveDraft(){
    if(!reply?.original||busy)return;
    if(!await decide("내 계정에 초안을 저장할까요?",
      reply.original.name+" 원본과 작성값을 저장합니다. 참고자료와 작성 링크는 저장하지 않습니다.","계정에 저장"))return;
    note("");
    wait(true);fail("");
    try{
      const reader=new FileReader();
      const content=await new Promise<string>((resolve,reject)=>{
        reader.onload=()=>resolve(String(reader.result).split(",")[1]);reader.onerror=reject;reader.readAsDataURL(reply.original!);
      });
      const file=JSON.stringify({name:reply.original.name,content,values,mapping:map,bounds:source.packet&&!source.packet.failed?[source.packet.start,source.packet.stop]:undefined});
      const row=await api("/save",{name:reply.original.name,kind:"draft",file});
      note("초안 저장 완료 · v"+row.version);
    }catch(e){fail(draftSaveError(e));}finally{wait(false);}
  }
  async function send(file:File){
    if(!reply?.link||busy||sent)return false;
    sendingNow(true);
    wait(true);fail("");
    try{
      const receipt=await deliver(reply.link,file,reply.label||"제출처");
      if(!receipt)return false;
      submitted(file);note(receipt);return true;
    }catch(e){fail((e as Error).message);throw e;}finally{sendingNow(false);wait(false);}
  }
  const leaveDialog=useRef<HTMLDialogElement>(null);
  const [closing,setClosing]=useState(false);
  function leave(){
    if(!sending&&!closing&&!document.querySelector("dialog[open]"))leaveDialog.current?.showModal();
  }
  useEffect(()=>{
    if(!reply?.link||sent)return;
    host.requestLeave=leave;
    return ()=>{delete host.requestLeave;};
  },[reply?.link,sent,sending,closing]);
  async function finish(){
    if(closing||sending||recovery.busy)return;
    setClosing(true);
    try{
      if(await recovery.canLeave()&&leaveDialog.current?.open)exit();
    }finally{setClosing(false);}
  }
  async function clearCurrent(){
    if(busy||sending||closing||recovery.busy)return;
    if(!await decide("현재 작성 내용을 지울까요?",
      "이 화면의 입력값과 참고자료, 미리보기를 지우고 닫습니다. "+
      (reply?.link?"현재 작업의 이 탭·PC 임시저장본도 지웁니다. ":"")+
      "저장한 서식과 계정 초안, 제출본, 내려받은 파일은 유지됩니다.","지우고 닫기"))return;
    setClosing(true);
    if(!reply?.link||await recovery.clearActive())exit();
    else setClosing(false);
  }
  async function backToDraft(){
    if(busy||reply?.link)return;
    if(!reply&&!map){exit();return;}
    if(await decide("원고로 돌아갈까요?","확정하지 않은 위치 수정은 사라집니다.","원고로 돌아가기")){
      edit(false);window.scrollTo(0,0);
    }
  }
  if(sent)return <main className="lab-start">
    <section className="intro submission-finished"><h1>접수가 확인됐습니다</h1>
      <ReceiptNote text={savedNote}/>
      <p>제출한 한글 문서가 필요하면 지금 저장하세요. 정정하려면 같은 작성 링크에서 다시 제출하세요.</p>
      <div className="actions">
        <button className="primary" onClick={()=>download(sent,sent.name)}>실제 제출본 저장</button>
        <button className="secondary" onClick={exit}>작성 종료</button>
      </div>
    </section>
  </main>;
  const filling=!editing&&!previous&&!recovery.checking&&!recovery.blocked;
  return <><Topbar writer={!!reply} step={editing?1:reply?1:2} home={leave} back={!busy&&!reply?.link?()=>edit(true):undefined}
    next={editing&&map&&!busy&&!reply?.link?backToDraft:undefined}/>
  <main className={filling?"work filling":"work"} inert={sending} spellCheck={false}>
    <dialog ref={leaveDialog}><h2>{reply?"작성을 종료할까요?":"다른 서식을 열까요?"}</h2>
      <p>{reply?.link&&!sent?closing?"저장 상태를 확인하고 있습니다.":recovery.message||"기존 초안은 유지됩니다.":"저장하지 않은 연결과 입력한 원고가 사라집니다."}</p>
      <div className="actions"><button className="secondary" onClick={()=>leaveDialog.current?.close()}>계속 작성</button>
      <button className="primary" disabled={closing||recovery.busy||sending} onClick={finish}>목록으로 돌아가기</button></div></dialog>
    {waiting&&<div className="lab-wait local-wait"><span role="status">{progress||"이 기기에서 서식을 처리하고 있습니다."}</span>
      <button type="button" onClick={leave}>작업 종료</button></div>}
    <div className="file-line">
      <strong title={source.name}>{source.name}</strong>
      {reply?.label&&<b>{reply.label}</b>}
      {editing&&reply&&!reply.link&&<button className="secondary" disabled={busy} onClick={backToDraft}>원고로 돌아가기</button>}
      {reply&&!reply.example&&!reply.link&&!host.trial&&!editing&&<button className="secondary" disabled={busy} onClick={saveDraft}>초안 저장</button>}
      {filling&&<button type="button" className="secondary" disabled={busy||sending||closing||recovery.busy}
        onClick={clearCurrent}>현재 작성 내용 지우기</button>}
      {savedNote&&<span role="status">{savedNote}</span>}
      <small className="local-badge">{reply?"이 PC에서 작성 · AI 전송은 선택":"이 PC에서 처리 중"}</small>
      {editing&&<select aria-label="검사 방식" disabled={!!map||busy} value={press?"press":"general"} onChange={e=>mode(e.target.value==="press")}><option value="general">일반 문서</option><option value="press">보도자료</option></select>}
      {local&&editing&&!reply&&pictures.length>0&&<>
        <button className="secondary" disabled={busy} onClick={()=>pick(picked?undefined:current)}>그림 선택</button>
        <small>{source.applied?"선택":"추천"} · 유지 {current.length} / 제외 {pictures.length-current.length}</small>
      </>}
      {!reply?.example&&!reply?.link&&!editing&&(blank&&shared?.mapping===map?<><small>빈 서식만 저장·공유</small><SaveButton item={blank}/><button className="secondary" onClick={()=>collect(blank.file)}>문서 취합 요청</button><Share item={blank}/></>:
        map&&<Publish review={title=>hostApi(auth,"export",{title,press,mapping:map})} write={writeForm}/>)}
      {!reply?.link&&<button className="secondary" disabled={busy&&!local} onClick={leave}>다른 서식 열기</button>}
    </div>
    {local&&editing&&!reply&&pictures.length>0&&<>
      {picked&&<PictureGallery local={local} pictures={pictures} picked={picked} pick={pick} apply={applyPictures}
        busy={busy} status={artBusy?progress||"원본에서 그림을 가져오고 있습니다.":error}/>}
    </>}
    {!!source.restored&&<p role="status">그림 {source.restored}개를 PNG로 교체했습니다. 원본은 그대로입니다. 위치를 다시 연결하고 그림을 대조하세요.</p>}
    {!!source.unconvertedVectors&&!reply&&<div className="warn">
      <span role="status">자동 변환하지 않은 WMF·EMF 그림이 {source.unconvertedVectors}개 있습니다. 선택한 범위 밖의 그림은 사본에 포함되지 않습니다. 필요한 그림은 보이는 부분만 PNG로 바꾸세요.</span>
      {local&&!!art&&!map&&<div className="actions">
        <span>같은 그림을 쓰는 모든 위치가 바뀝니다. 그림 속 글자와 연락처를 확인하세요.</span>
        <select value={art} aria-label="교체할 그림" disabled={busy} onChange={e=>pickArt(e.target.value)}>
          {source.choices?.map(n=><option value={n} key={n}>{n.slice(8)}</option>)}
        </select>
        <label className="pick">PC에서 PNG로 교체<input type="file" aria-label="PC에서 PNG로 교체" accept=".png" disabled={busy} onChange={e=>{
          const file=e.target.files?.[0];e.target.value="";if(file)void restore(file);
        }}/></label>
        {artBusy&&<span role="status">그림을 확인하고 있습니다.</span>}
      </div>}
    </div>}
    {!!(source.converted||source.reduced||source.singleFace)&&<p className="tip" role="status">
      {source.converted?(local?"이 기기에서 WMF·EMF ":"WMF ")+source.converted+"개를 PNG로 변환했습니다. ":""}
      {source.reduced?"대형 그림 "+source.reduced+"개의 해상도를 줄였습니다. ":""}
      {source.singleFace?"글꼴 이름의 앞뒤 공백을 정리하고 여러 이름이 있으면 첫 글꼴을 사용했습니다. ":""}
      원본 파일은 그대로입니다. 글자·색상·선명도는 원본과 대조하세요.</p>}
    {reply?.link&&!sent&&<>
      {recovery.warning&&<p role="alert" className="warn">{recovery.warning}</p>}
      {recovery.checking?<small role="status">보관한 초안을 확인하고 있습니다.</small>:
      recovery.blocked?<section className="copy-summary" role="alert">{recovery.offline}{" "}
        <button className="secondary" onClick={recovery.retry}>권한 다시 확인</button></section>:
      previous?<section className="copy-summary" role="region" aria-label="제출 초안 복원">
        <b>{moved?"배포판 또는 제출 상태가 바뀌었습니다.":"이전 입력값이 있습니다. 접수 내역을 먼저 확인하세요."}</b>
        {recovery.choices.length>1&&<div className="draft-choices" role="group" aria-label="초안 선택">
          {recovery.choices.map((c,i)=>
            <button key={c.slot?.id??"tab"} disabled={recovery.busy} className="secondary" aria-pressed={previous===c}
              onClick={()=>recovery.select(c)}>
              <strong>초안 {i+1}{previous===c&&" · 선택됨"}</strong>
              <span>{c.slot?"이 PC":"이 탭"} · {new Date(c.expires-ttl).toLocaleTimeString("ko-KR",{timeZone:"Asia/Seoul"})}</span>
              <span>{Object.values(c.values).find(v=>v.trim())?.trim().slice(0,60)}</span>
            </button>)}
        </div>}
        <p>{previous.slot?"이어서 작성하면 이 PC에 계속 암호화 저장합니다.":"이 탭에서만 임시 저장합니다."} 같은 이름의 항목 {Object.keys(restored).length}개를 가져올 수 있습니다. 새 서식과 내용을 확인한 후 제출하세요.</p>
        {previous.slot&&host.guest&&<p>공용 PC에서 같은 작성 링크를 쓰는 다른 비회원도 초안을 볼 수 있습니다. 본인의 초안인지 확인하세요.</p>}
        {gone.length>0&&<div className="copy-summary" role="alert">
          <p>표가 늘어났거나 항목 이름이 바뀌어 {gone.length}개 항목을 자동으로 옮길 수 없습니다. 이어쓰기 전에 이전 입력값을 저장하고, 새 서식에서 직접 옮기세요.</p>
          <button className="secondary" disabled={recovery.busy} onClick={()=>recovery.resume(()=>{
            const text=Object.entries(previous.values).map(([name,value])=>"["+name+"]\n"+value).join("\n\n");
            download(new Blob(["\ufeff",text],{type:"text/plain;charset=utf-8"}),"이전 입력값.txt");
          },true)}>이전 입력값 저장(.txt)</button>
          <small> 내려받은 파일은 암호화되지 않습니다.</small>
        </div>}
        <details key={previous.slot?.id??"tab"}><summary>이전 입력값 확인</summary>{Object.entries(previous.values).map(([k,v])=>
          <p key={k}><strong>{k}{!Object.hasOwn(restored,k)&&" · 새 서식에 없음"}</strong> {v}</p>)}</details>
        <div className="actions">
          <button className="primary" disabled={recovery.busy||!Object.keys(restored).length} onClick={async()=>{
            if(gone.length&&!confirm("옮기지 못하는 항목을 따로 보관했나요? 다음 항목은 제외됩니다. "+gone.join(", ")))return;
            await recovery.resume(()=>{setValues(restored);mark(true);fill(undefined);});
          }}>{moved?"같은 항목 가져오기":"이어서 작성"}</button>
          <button className="secondary" disabled={recovery.busy} onClick={recovery.discard}>초안 폐기</button>
        </div>
      </section>:<div className="actions" style={{marginBlock:6}}>
        <small role="status">{recovery.message}</small>
        {recovery.ready&&<button className="secondary" style={{fontSize:13,padding:"4px 10px"}} disabled={busy||recovery.busy}
          onClick={recovery.toggle}>{recovery.persistent?"이 PC 저장 끄기":"탭을 닫아도 이어쓰기"}</button>}
      </div>}
    </>}
    {error&&<p className="warn" role="alert">{error}</p>}
    {editing&&<>
    {source.applied&&<small>범위 밖의 선택 그림도 사본 끝에 추가합니다. 그림 속 개인정보를 확인하세요.</small>}
    <div className="template-shelf skill-studio"><div className="skill-form">
    <PositionReview key={String(press)} auth={auth} file={file} model="" press={press} current={map}
      pictureSelection={pictures.length>0} locked={busy} confirm={accept} close={backToDraft}/>
    </div></div></>}
    {(!editing||reply)&&<div className="fill-grid" inert={recovery.busy} style={filling?undefined:{display:"none"}}><section className="entry">
      <div className="form-scroll">
      {!!map?.through&&<div className="warn scope-note">
        <b>작성 범위 · 첫 구역 {map.through}번째 문단까지</b>
        <p>범위 뒤에 있는 본문과 표는 사본에 들어가지 않습니다. 선택한 그림은 별도로 붙을 수 있습니다.</p>
        {source.frontOnly?<small>전체 문서를 읽을 수 없어 앞부분만 사용합니다.</small>:!reply?.link&&
          <button type="button" className="secondary" disabled={busy} onClick={()=>edit(true)}>작성 범위 확인·변경</button>}
      </div>}
      {reply&&local?<Draft mapping={map} changeMapping={reply.link?undefined:accept} packet={source.packet} rescope={rescope} names={names} local={local} url={"/write/"+host.model} values={values} files={reply.refs}
        editing={editing} notes={reply.plan?.review??[]} unmapped={!map} locked={wait} correct={reply.link?undefined:()=>edit(true)}
        apply={next=>{setValues(next);mark(true);fill(undefined);}}/>:<>
      <div className="bar"><strong>시험 입력</strong><small>{names.length-missing.length} / {names.length}개 입력</small></div>
      <progress max={names.length||1} value={names.length-missing.length}/>
      <small>시험 원고는 서식에 저장되지 않습니다. 위 ‘서식 저장·공유’에서 빈 서식을 만드세요.</small>
      <div className="actions modes">{["항목별 입력","한 번에 붙여넣기"].map((name,i)=>
        <button key={name} disabled={busy} aria-pressed={paste===!!i} onClick={()=>{
          if(paste===!!i)return;
          if(i){
            saved.current={text:manuscript,values};
            write(originalPaste.current??manuscript);
          }else{
            if(text!==saved.current?.text&&text!==originalPaste.current&&dirty&&!window.confirm("항목에 연결되지 않은 줄은 폼에서 빠질 수 있습니다. 항목별 입력으로 전환할까요?"))return;
            originalPaste.current=text;
            setValues(text===saved.current?.text?saved.current.values:parse(text,names));
          }
          toggle(!!i);
        }}>{name}</button>)}</div>
      <div className="actions samples">예시 원고 {choices.map(([name,body])=><button className="secondary" disabled={busy} key={name} onClick={()=>{
        if(!dirty)return chooseSample(body);
        replace(body);dialog.current?.showModal();
      }}>{name}</button>)}</div>
      <dialog ref={dialog}><h2>작성 중인 원고를 예시로 바꿀까요?</h2>
        <div className="actions"><button className="secondary" onClick={()=>dialog.current?.close()}>계속 작성</button>
        <button className="primary" onClick={()=>chooseSample(sample)}>예시로 바꾸기</button></div></dialog>
      {paste?<><textarea autoComplete="off" aria-label="시험 원고" disabled={busy} maxLength={60000} value={text} onChange={e=>{write(e.target.value);mark(true);fill(undefined);}}/>
        <small>첫 ##만 제목이 되고 추가 ##는 본문에 포함됩니다. 부제는 제목 바로 아래에 - 로 시작하고 본문 앞에 빈 줄을 넣으세요. 별도 항목은 제목 위에 ‘항목명: 값’으로 적으세요.</small></>:
        names.map(k=><label className="field" key={k}>{k}<textarea autoComplete="off" disabled={busy} rows={["본문","전체"].includes(k)?9:2} value={Object.hasOwn(values,k)?values[k]:""} onChange={e=>{
          originalPaste.current=undefined;setValues(Object.assign(Object.create(null),values,{[k]:e.target.value}));mark(true);fill(undefined);
        }}/></label>)}
      {!paste&&omitted.length>0&&<p className="warn">별도 칸이 없는 {omitted.join(" · ")} 항목은 입력 폼에서 제외됩니다. {originalPaste.current?"원고 전체를 적용하려면 ‘한 번에 붙여넣기’를 선택하세요.":"필요한 문구는 본문에 입력하세요."}</p>}
      <p className="tip" role="status">연결 {names.length}개 중 {names.length-missing.length}개 입력 {missing.length?" · 미입력 "+missing.join(" · "):""}</p></>}
      {manuscript.length>60000&&<p className="warn">원고를 6만 자 이내로 줄여 주세요.</p>}

      {result&&<div className="copy-summary" role="status">
        {result.info.layoutChanges?.map(change=><p key={change}>자동 보정 · {change}</p>)}
        {result.info.layoutNotes?.map(note=><p role="alert" className="warn" key={note}>{note}</p>)}
        <p>반영한 항목&#12288;{result.info.filled.join(" · ")}</p>
        <p>본문 앞에 자동 포함한 미연결 항목&#12288;{result.info.included?.join(" · ")||"없음"}</p>
        {!paste&&omitted.length>0&&<p className="warn">항목별 입력에서 제외한 항목&#12288;{omitted.join(" · ")}</p>}
        {!!result.info.excluded?.length&&<p className="warn">연결되지 않아 제외된 항목&#12288;{result.info.excluded.join(" · ")}</p>}
        {(["unplaced","pending","retained"] as const).map((k,i)=>result.info[k]?.length?<p key={k} className="warn">{["배치하지 못한 항목","값이 없는 항목","이전 문구 유지"][i]}&#12288;{result.info[k].join(" · ")}</p>:null)}
        {!!result.info.omittedPictures&&<p className="warn">안전하게 처리할 수 없는 그림 {result.info.omittedPictures}개가 제외됐습니다.</p>}
        <p>원문과 그림에 연락처가 남아 있는지 확인하세요. 편집기에서 바꾼 내용은 별도로 저장하세요.</p>
        </div>}
      </div>
      <div className={reply?.link?"save-row delivery-actions":"save-row"}>
        {reply?.link&&<small>{sending?"접수 상태를 확인하고 있습니다.":"저장한 사본은 PC에만 남습니다. 담당자에게 보내려면 ‘이 사본 제출’을 누르세요."}</small>}
        {!reply&&<button className="secondary" disabled={busy} onClick={()=>edit(true)}>← 칸 다시 고르기</button>}
        <button className="save-copy" disabled={!previewFile||pending} onClick={()=>previewFile&&download(previewFile,reply?(source.packet&&!source.packet.whole&&!source.packet.failed?"제출용.hwpx":"작성본.hwpx"):"서식-시험본.hwpx")}>{source.packet&&!source.packet.whole&&!source.packet.failed?"제출용 ":""}HWPX 사본 저장</button>
        {source.preview&&<button disabled={!previewFile||busy||pending} className="secondary" onClick={downloadWhole}>전체본 저장</button>}
        {!reply?.example&&(!host.trial||reply?.link)&&<button className={local&&!reply?.link?"primary":"secondary edit-copy"} disabled={!result||pending||busy} onClick={()=>previewFile&&(reply?.link?editCopy(previewFile,reply.label||"제출처",reply.link,send):host.editor(previewFile)).catch(()=>fail("온편집을 열 수 없습니다. 사본을 저장해 주세요."))}>온편집에서 바로 다듬기</button>}
        {reply?.link&&<button className="primary" disabled={!previewFile||pending||busy} onClick={()=>previewFile&&send(previewFile).catch(()=>{})}>이 사본 제출</button>}
      </div>
    </section><CopyView compare={result?(blankFile??received):undefined} original={!!received&&!result} file={previewFile??(!ready?(blankFile??received):undefined)} pending={pending} local={local}/></div>}
  </main></>;
}

function Lab(){
  const [writer,writing]=useState(!host.manage);
  const [source,start]=useState<Source>();
  const [error,fail]=useState("");
  const [opening,wait]=useState<"local"|null>(null);
  const busy=!!opening;
  const [progress,report]=useState("");
  const [retry,setRetry]=useState<File>();
  const session=useRef<LocalForms|undefined>(undefined);
  const launchInfo=useRef<Partial<Recipient>>({});
  useEffect(()=>{if(host.file){
      const {file,refs}=host;
      delete host.file;delete host.refs;
      void open(file,undefined,host.author?undefined:refs??[]);
    }},[]);
  function restore(raw:string){
    const data=JSON.parse(raw);
    const file=new File([Uint8Array.from(atob(data.content),c=>c.charCodeAt(0))],data.name||"작성 중.hwpx");
    launchInfo.current={restored:data};void open(file,undefined,[],data.bounds);
  }
  function closeLocal(){
    const local=session.current;
    session.current=undefined;
    local?.close();
    report("");
  }
  useEffect(()=>{
    function leavePage(){
      setRetry(undefined);
      launchInfo.current={};
      if(session.current){closeLocal();start(undefined);wait(null);}
    }
    window.addEventListener("pagehide",leavePage);
    return ()=>{window.removeEventListener("pagehide",leavePage);closeLocal();};
  },[]);
  function launch(s:Source){
    start(s);fail("");setRetry(undefined);report("");window.scrollTo(0,0);
  }
  function exit(){
    closeLocal();
    if(host.invitation){host.close();return;}
    launchInfo.current={};
    start(undefined);window.scrollTo(0,0);
  }
  function cancel(){
    closeLocal();wait(null);fail("");
  }
  function openError(detail:string){
    if(detail==="lab_hwp")return "온편집으로 변환할 수 없는 HWP입니다. 한/글에서 다른 이름으로 저장 → HWPX를 선택하세요.";
    if(detail==="lab_expanded")return "압축을 푼 내용이 64MB를 넘습니다. 그림 용량을 줄인 사본을 사용하세요.";
    if(detail==="editor_template_positions")return "사용 가능한 앞부분을 찾지 못했습니다. 문서를 나눠 HWPX로 다시 여세요.";
    if(detail==="editor_size")return "30MB 이하의 HWPX 파일을 선택하세요.";
    if(detail==="editor_weekly_busy")return "점검 요청이 많습니다. 잠시 후 파일을 다시 선택하세요.";
    return /[가-힣]/.test(detail)?detail:"파일을 열 수 없습니다. 암호 없이 저장한 HWPX인지 확인하세요.";
  }
  const [drag,setDrag]=useState(false);
  useEffect(()=>{
    function preventFile(event:DragEvent){
      if(event.dataTransfer?.types.includes("Files"))event.preventDefault();
    }
    window.addEventListener("dragover",preventFile);
    window.addEventListener("drop",preventFile);
    return ()=>{window.removeEventListener("dragover",preventFile);window.removeEventListener("drop",preventFile);};
  },[]);
  async function open(file:File,demo?:string,refs?:File[],bounds?:number[]){
    const context=launchInfo.current;launchInfo.current={};
    const shared=!!refs&&/\.galpi$/i.test(file.name);
    setRetry(undefined);

    if(!shared&&(!/\.hwpx?$/i.test(file.name)||!file.size||file.size>30*1024**2)){fail(openError("editor_size"));return;}
    closeLocal();wait("local");fail("");report("파일 형식을 확인하고 있습니다.");window.scrollTo(0,0);
    let local:LocalForms|undefined;
    try{
      local=new LocalForms(
        message=>{if(session.current===local)report(message);},
        reason=>{
          if(session.current!==local)return;
          closeLocal();wait(null);start(undefined);fail(reason);window.scrollTo(0,0);
        });
      session.current=local;
      if(shared){
        const data=await local.openShared(file);
        if(session.current!==local)return;
        if(context.restored?.mapping)context.restored.mapping.handle=data.handle;
        wait(null);launch({handle:data.handle,name:data.name,local,shared:data,reply:{...context,original:file,refs:refs??[]}});return;
      }
      const details=await local.open(file,refs?(bounds??[]):undefined,!!context.example);
      if(session.current!==local)return;
      const converted=!context.example&&file!==local.inputFile;
      file=local.inputFile??file;
      let reply:Recipient|undefined;
      if(refs){
        reply={...context,refs,original:file};
        try{reply.plan=await local.recipient();}
        catch{if(session.current!==local)return;}
        if(session.current!==local)return;
      }
      if(reply?.example&&reply.plan){
        reply.restored={values:sampleInputs(reply.example,Object.values(reply.plan.mapping.slots))};
      }
      if(reply?.restored?.mapping){
        const saved=reply.restored.mapping;
        if(saved.sha256!==((shared?undefined:reply.plan?.mapping)?.sha256??saved.sha256))throw Error("서식이 변경됐습니다.");
        saved.handle=details.handle;
      }
      wait(null);launch({...details,name:converted?"HWP 변환본 · 배치 확인 필요 · "+file.name:file.name,upload:true,local,demo,reply});
    }catch(error){
      if(session.current!==local)return;
      const detail=error instanceof Error?error.message:"";
      closeLocal();wait(null);fail(openError(detail));
      if(!refs&&!["lab_hwp","lab_expanded","editor_size","editor_template_positions"].includes(detail))setRetry(file);
    }
  }
  function writeForm(file:File,refs:File[]=[]){
    if(source){
      if(!window.confirm("제작을 마치고 빈 서식으로 작성할까요? 시험 입력값은 지워집니다."))return;
      exit();
    }
    writing(true);void open(file,undefined,refs);
  }
  function tryDemo(kind:string,name:string){
    const encoded=kind==="press"?__DEMO_PRESS__:__DEMO_PLAN__;
    void open(new File([Uint8Array.from(atob(encoded),c=>c.charCodeAt(0))],name+".hwpx"),kind);
  }
  return <>{!source&&(host.picker?<header className="lab-top"><div><strong>취합 서식 선택</strong></div></header>:
    <Topbar writer={writer} step={0} switchMode={host.invitation||busy?undefined:()=>{
      writing(!writer);fail("");setRetry(undefined);window.scrollTo(0,0);
    }}/>)}
    {source?<Work rescope={bounds=>{
      const r=source.reply;
      if(!r?.original||!window.confirm("범위를 바꾸면 입력한 내용과 초안은 지워집니다. 원본과 처음 첨부한 자료로 다시 열까요?"))return;
      if(!host.invitation)exit();else closeLocal();
      launchInfo.current={link:r.link,label:r.label,example:r.example};void open(r.original,undefined,r.refs,bounds);
    }} writeForm={writeForm} reopen={launch} key={source.handle} source={source} exit={exit} progress={progress}/>:<main className="lab-start">
      {busy&&<div className="opening" role="status" aria-live="polite">
        <div><strong>이 PC에서 서식 분석 중</strong><p>{progress||"서식 데이터를 읽고 있습니다."}</p></div>
        <button type="button" className="secondary" onClick={cancel}>열기 취소</button>
      </div>}
      <Shelf manage={!writer} restore={restore} receive={(file,link,label)=>{launchInfo.current={link,label};writeForm(file);}} open={writeForm} busy={busy} demo={()=>writeForm(
        new File([Uint8Array.from(atob(__DEMO_PLAN__),c=>c.charCodeAt(0))],"사업 계획.hwpx"),
        [new File(["사업명은 숲 체험 교실이며 교육과가 주관하고 가람문화원이 협조한다. 9월부터 11월까지 운영하며 소요예산은 300만 원이다.\n매주 토요일에 숲 해설과 나무 관찰 활동을 진행한다."],"가상 사업 자료.txt")])}/>{!writer&&<>

      <section className="intro"><h1>함께 쓸 한글 서식 만들기</h1>
      <p>입력할 칸을 지정하고 시험한 뒤 ‘서식 저장·공유’에서 빈 서식을 확인하세요.</p>
      <label className={"drop-form"+(drag?" dragging":"")} onDragOver={e=>{e.preventDefault();setDrag(true);}}
        onDragLeave={()=>setDrag(false)} onDrop={e=>{e.preventDefault();setDrag(false);const f=e.dataTransfer.files[0];if(f&&!busy)void open(f);}}>
        <svg width="48" height="48" viewBox="0 0 48 48" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinejoin="round" strokeLinecap="round" aria-hidden="true">
          <path d="M27 5H11a3 3 0 0 0-3 3v32a3 3 0 0 0 3 3h25a3 3 0 0 0 3-3V17L27 5Z" fill="white"/><path d="M27 5v12h12M23 35V22m-6 6 6-6 6 6"/></svg>
        <strong>{busy?"여는 중…":"HWP 또는 HWPX 파일을 끌어 놓거나 클릭해 선택하세요"}</strong>
        <small>최대 30MB · 내 PC에서 처리 · 원본을 유지하고 새 사본으로 저장</small>
        <input aria-label="내 HWPX 열기" disabled={busy} type="file" accept=".hwp,.hwpx" onChange={e=>{const f=e.target.files?.[0];if(f)void open(f);e.target.value="";}}/>
      </label>
      <div className="demo-cards">{[["press","보도자료","제목과 본문을 바꾸고 배치 확인"],["plan","사업 추진 계획","표 안의 사업명과 주관부처 지정"]].map(([kind,name,desc])=>
        <button type="button" key={kind} disabled={busy} onClick={()=>tryDemo(kind,name)}>
          <svg width="32" height="32" viewBox="0 0 32 32" stroke="currentColor" strokeWidth="1.7" fill="none" strokeLinejoin="round" aria-hidden="true"><rect x="4" y="4" width="24" height="24" rx="3"/><path d={kind==="press"?"M9 10h14M9 15h5v7H9zM17 15h6m-6 4h6m-6 4h6":"M4 11h24M4 19h24M13 11v17"}/></svg>
          <span><b>{name} 예시로 시작</b><small>{desc}</small></span>›</button>)}</div>
      </section>
      <Examples busy={busy} open={example=>{
        launchInfo.current={example,label:example.name+" · 연습용"};
        writeForm(new File([Uint8Array.from(atob(__DEMO_PLAN__),c=>c.charCodeAt(0))],example.name+".hwpx"));
      }}/>
      <details className="local-note"><summary>파일 처리와 개인정보 안내</summary>
        <strong>내 파일은 PC에서 처리합니다.</strong> HWP는 온편집으로 HWPX 사본을 만들어 분석합니다. 변환 결과를 확인하세요. 계정 저장·취합·온편집으로 열기를 선택하면 해당 파일이 온AI에 저장됩니다.
        <small>처음 사용할 때 처리 도구를 내려받습니다. · HWPX 최대 30MiB · 압축 해제 후 최대 64MiB · 작업을 마치기 전에 사본을 내려받으세요.</small>
      </details>
      </>}
      {error&&<p className="warn" role="alert">{error}</p>}
      {retry&&<p>다른 HWPX를 선택해 주세요.</p>}
    </main>}
  </>;
}
// Only the embedding application can supply a session. Keep the HTML links
// available even if the script fails or the parent never completes the handshake.
const statusLine=document.getElementById("form-start")!;
if(window.parent===window){
  statusLine.textContent="이 주소로는 서식을 바로 열 수 없습니다. 온AI에서 서식 채우기를 선택하세요.";
}else{
  statusLine.textContent="서식 채우기를 준비하고 있습니다.";
  const timeout=window.setTimeout(()=>{
    statusLine.textContent="온AI에 연결되지 않았습니다. 서식 채우기를 다시 열어 주세요.";
  },10000);
  window.addEventListener("galpi-form-open",e=>{
    window.clearTimeout(timeout);
    bind((e as CustomEvent<Launch>).detail);
    createRoot(document.getElementById("root")!).render(<Lab/>);
  },{once:true});
}
