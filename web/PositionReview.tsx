import {FormChecks,type FormReport} from "./FormChecks";
import {PositionProperties,RepeatTableOption} from "./PositionProperties";
import type {Position,Rule,Rules} from "./layoutProposal";
import {PositionCanvas} from "./PositionCanvas";
import {useEffect,useRef,useState} from "react";
import {explain,hostApi,type HostAccess,type TemplateFile} from "./onedit";
import {keys,positionSummary,proposalGuide,proposalRequest,repeatCoverage,suggestions,toggleRepeat,type LayoutMap,type Scan} from "./layoutProposal";
import {studioRun} from "./studioRun";

type Props={press:boolean;auth:HostAccess;file:TemplateFile;model:string;current?:LayoutMap;
  confirm:(map:LayoutMap)=>void;close:()=>void;locked:boolean};

export function PositionReview({press,auth,file,model,current,confirm,close,locked}:Props){
  const [scan,setScan]=useState<Scan>();
  const [slots,setSlots]=useState<Record<string,string>>(current?.slots??{});
  const [rules,setRules]=useState<Rules>(current?.properties??{});
  const [proposed,setProposed]=useState<Rules>();
  const covered=repeatCoverage(scan?.items??[],rules);
  function toggleTable(item:Position){
    if(locked||busy)return;
    const next=toggleRepeat(item,slots,rules);
    if(next.removed&&!window.confirm(`이 표의 기존 연결 ${next.removed}곳과 속성을 지우고 행 반복으로 바꿀까요?`))return;
    setSlots(next.slots);setRules(next.properties);
  }
  function changeRule(id:string,rule:Rule){
    const result={...rules,[id]:rule};
    const table=scan?.items.find(x=>x.id===id)?.location.split(" · ");
    if(scan&&table?.[1]?.startsWith("표 ")&&rule.next!==rules[id]?.next){
      const start=table.slice(0,2).join(" · ")+" · ";
      for(const x of scan.items)if(slots[x.id]&&x.location.startsWith(start))result[x.id]={...result[x.id],next:rule.next};
    }
    setRules(result);
  }
  const [canvas,openCanvas]=useState(false);
  const [suggested,setSuggested]=useState<Record<string,string>>();
  const [busy,setBusy]=useState(false);
  const [checking,setChecking]=useState(false);
  const [notice,notify]=useState("");
  const task=useRef<AbortController|null>(null);
  useEffect(()=>{
    const ctrl=new AbortController();
    hostApi<Scan>(auth,"template-scan",{handle:file.handle},ctrl.signal).then(data=>{
      if(current && data.sha256!==current.sha256)throw Error("서식 원본이 변경되었습니다.");
      setScan(data);
    }).catch(err=>{if(!ctrl.signal.aborted)notify(explain(err));});
    return ()=>{ctrl.abort();task.current?.abort();};
  },[auth,current,file.handle]);
  async function propose(retain=false){
    if(!scan || busy || covered.size)return;
    if(Object.values(slots).some(Boolean) && !window.confirm(retain?"연결은 그대로 두고 속성을 다시 제안받을까요?":"현재 위치와 속성을 새 제안으로 바꿀까요?"))return;
    setBusy(true);notify("문단과 표 위치를 분석하고 있습니다…");
    const controller=new AbortController();
    task.current=controller;
    try{
      const items=await hostApi<TemplateFile[]>(auth,"templates",{workspace:file.workspace},controller.signal);
      const currentFile=items.find(item=>item.handle===file.handle&&item.id===file.id);
      if(!currentFile?.edition?.approved){
        notify("서식 접근 권한과 AI 전송 허용 여부를 확인하세요. 위치는 직접 지정할 수 있습니다.");
        return;
      }
      const result=await studioRun(auth,model,file.workspace,proposalRequest(scan.items,retain?chosen:{}),[],
        {studio:"test",prompt:proposalGuide},controller.signal);
      if(controller.signal.aborted)return;
      const plan=suggestions(result.turn.answer,scan,retain?chosen:{});
      const proposal=retain?chosen:plan.slots;
      const properties=retain ? Object.fromEntries(Object.keys(chosen).map(id=>[id,plan.properties?.[id]??rules[id]??{}])) : plan.properties??{};
      setRules(properties);setProposed(properties);
      setSlots(proposal);setSuggested(proposal);openCanvas(true);
      notify("제안된 위치와 속성을 확인하세요. 원문 유지를 선택한 곳은 이전 문구가 그대로 남습니다.");
    }catch(e){notify(controller.signal.aborted?"제안을 중지했습니다.":explain(e));}
    finally{task.current=null;setBusy(false);}
  }
  const chosen=Object.fromEntries(Object.entries(slots).map(([k,v])=>[k,v.trim()]).filter(([,v])=>v));
  const disabled=locked||busy||!Object.values(chosen).some(v=>v!=="비우기");
  const mapping:LayoutMap|undefined=scan?{handle:scan.handle,sha256:scan.sha256,slots:chosen,properties:Object.fromEntries(Object.entries(rules).filter(([k,r])=>chosen[k]&&Object.keys(r).length))}:undefined;
  const apply=()=>{if(mapping&&!disabled)confirm(mapping);};
  const [checked,setChecked]=useState<{signature:string;report:FormReport}>();
  const signature=JSON.stringify({mapping,press});
  const list=useRef<HTMLDivElement>(null);
  async function inspect(){
    if(!mapping||disabled)return;
    const controller=new AbortController();
    task.current=controller;
    setChecking(true);setBusy(true);setChecked(undefined);notify("가상 원고 3종으로 배치를 확인하고 있습니다…");
    try{
      const report=await hostApi<FormReport>(auth,"template-check",{mapping,press},controller.signal);
      if(!controller.signal.aborted){setChecked({signature,report});notify("");}
    }catch(e){notify(controller.signal.aborted?"서식 검사를 중지했습니다.":explain(e));}
    finally{task.current=null;setBusy(false);setChecking(false);}
  }
  const keep=scan?.items.filter(x=>!chosen[x.id] && !covered.has(x.id) && x.length).length;
  return <section className="position-review">
    <b>{file.name} · v{file.version}</b>
    <p>시험 모델에 위치·항목 유형·글자 수·글자 모양 번호·기호 유형·그림 인접 여부와 기존 연결 유형을 전송합니다. 파일과 원문 미리보기는 보내지 않습니다.</p>
    <div className="studio-line">
      <button type="button" className="secondary" disabled={checking||!scan||locked||!model||!file.edition?.approved||!!covered.size} onClick={()=>busy?task.current?.abort():void propose()}>
        {busy&&!checking?"제안 중지":"AI 위치 제안 · "+model}</button>
      {!!Object.keys(chosen).length&&<button type="button" className="secondary" disabled={!scan||locked||busy||!model||!file.edition?.approved||!!covered.size} onClick={()=>void propose(true)}>연결 유지 · AI 속성 제안</button>}
      <button type="button" className="secondary" disabled={!scan||locked||busy} onClick={()=>openCanvas(true)}>원본에서 위치 편집</button>
      <button type="button" className="secondary" disabled={busy} onClick={close}>취소</button>
    </div>
    {!file.edition?.approved&&<p>AI 전송 미허용 · 위치를 직접 지정하거나 문서함에서 AI 전송을 허용한 후 다시 여세요.</p>}
    {!!covered.size&&<p>행 반복을 설정한 표의 머리글과 데이터 칸은 개별 연결할 수 없습니다. 모든 표의 행 반복을 해제하면 AI 제안을 다시 받을 수 있습니다.</p>}
    {notice && <p role="status">{notice}</p>}
    {scan && <>
      {canvas && <PositionCanvas assign={(id,value)=>setSlots(old=>({...old,[id]:value}))} auth={auth} scan={scan} slots={slots} name={file.name} suggested={suggested}
        covered={covered} toggleTable={toggleTable} locked={busy||locked}
        rules={rules} proposed={proposed} changeRule={changeRule} change={setSlots} close={()=>openCanvas(false)} disabled={disabled} confirm={apply}/>}
      <p>원고의 항목명을 선택하거나 직접 입력하세요. 빈칸은 원문 유지, ‘비우기’는 기존 내용 삭제입니다. 연결한 값이 없으면 기본적으로 비웁니다. 같은 항목은 구역 안에서 문단 순서대로 채웁니다.</p>
      {scan.items.some(x=>x.repeatTable)&&<p>표의 행 수를 원고에 맞추려면 2행 1열에서 ‘원고 표에 맞춰 행 반복’을 선택하세요.</p>}
      <datalist id="layout-keys">{keys.map(k=><option key={k} value={k}/>)}</datalist>
      <div ref={list} className="position-list">
        {scan.items.map(x=><div key={x.id}><label>
          <span><small>{x.location} · {x.id}</small><br/>{x.sample||"빈칸"}</span>
          <input list="layout-keys" placeholder={covered.get(x.id)??"원문 유지"} aria-label={x.id+" 항목"} maxLength={64}
            value={slots[x.id]??""} disabled={busy||locked||covered.has(x.id)}
            onChange={e=>setSlots({...slots,[x.id]:e.target.value})}/>
        </label>
        <RepeatTableOption item={x} rule={rules[x.id]} change={r=>changeRule(x.id,r)}
          disabled={busy||locked} toggle={toggleTable}/>
        {!covered.has(x.id)&&chosen[x.id]&&chosen[x.id]!=="비우기"&&<details><summary>영역 속성</summary>
          <fieldset disabled={busy||locked}><PositionProperties rule={rules[x.id]??{}} change={r=>changeRule(x.id,r)}/></fieldset>
        </details>}</div>)}
      </div>
      <p>{positionSummary(chosen,rules)} · 기존 문구 유지 {keep}곳</p>
      <small>가상 원고로 줄바꿈과 배치를 확인합니다. 원본은 변경되지 않으며 AI를 호출하지 않습니다.</small>
      <div className="studio-line">
        <button type="button" className="secondary" disabled={!checking&&disabled}
          onClick={()=>checking?task.current?.abort():void inspect()}>{checking?"검사 중지":"서식 검사 · 원고 3종"}</button>
        <button className="primary" type="button" disabled={disabled} onClick={apply}>위치 확정</button>
      </div>
      {mapping&&checked?.signature===signature&&<FormChecks auth={auth} mapping={mapping} report={checked.report}
        fields={chosen} locations={new Map(scan.items.map(x=>[x.id,x.location]))} locked={busy||locked}
        assign={(id,value)=>setSlots(old=>({...old,[id]:value}))}
        locate={id=>list.current?.querySelectorAll<HTMLInputElement>("input[list]")[scan.items.findIndex(x=>x.id===id)]?.focus()}/>}
    </>}
  </section>;
}
