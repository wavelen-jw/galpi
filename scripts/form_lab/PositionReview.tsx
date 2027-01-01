import {FormChecks,FormFields,type FormPlan,type FormReport} from "../../web/FormChecks";
import {PositionProperties,RepeatTableOption} from "../../web/PositionProperties";
import type {Position,Rule,Rules,FrontChoice,GuideSelection} from "../../web/layoutProposal";
import {PositionCanvas} from "../../web/PositionCanvas";
import {useEffect,useRef,useState} from "react";
import {explain,hostApi,type HostAccess,type TemplateFile} from "../../web/onedit";
import {positionSummary,repeatCoverage,toggleRepeat,titleAlternative,subtitleAlternative,structureHints,preserveCleared,canHangSubtitle,pressFitOptions,pressPlacement,activePositions,blankUnassigned,checkSource,connectGuides,guideRows,lastLinked,keys,positionGroups,replacePositions,proposalGuide,proposalRequest,singleBodyId,suggestions,type LayoutMap,type Scan} from "../../web/layoutProposal";
import {studioRun} from "../../web/studioRun";

function GuideReview({scan,slots,rules,locked,apply}:{
  scan:Scan;slots:LayoutMap["slots"];rules:Rules;locked:boolean;
  apply:(slots:LayoutMap["slots"],rules:Rules)=>void;
}){
  const [open,setOpen]=useState(false);
  const [picks,setPicks]=useState<GuideSelection>({});
  const [message,notify]=useState("");
  if(!scan.guides?.title?.length&&!scan.guides?.body?.length)return null;
  function connect(){
    if(locked)return;
    const next=connectGuides(scan,slots,rules,picks);
    if(!next){notify("위치가 이미 사용 중이거나 연결이 바뀌었습니다. 다시 선택하세요.");return;}
    if(next.moved.length&&!window.confirm(next.moved.join("\n")+"\n기존 위치는 ‘비우기’로 바뀌며 이전 위치와 새 위치의 속성이 초기화됩니다. 연결을 옮길까요?"))return;
    apply(next.slots,next.properties);
    setPicks({});notify("연결했습니다. 위치를 확정하고 시험 결과를 확인하세요.");
  }
  return <details onToggle={e=>setOpen(e.currentTarget.open)}>
    <summary>제목·본문 위치 검토</summary>
    {open && <fieldset disabled={locked}>
      <p>구역과 위치, 원문을 확인하고 바꿀 항목만 선택하세요. 다른 항목이 연결된 곳은 선택할 수 없습니다. 후보가 없거나 글자가 작은 경우 아래 위치 목록이나 원본에서 직접 확인하세요.</p>
      {guideRows(scan,slots,rules).map(({key,label,current,reason,candidates})=>{
        const selected=candidates.find(c=>c.item.id===picks[key])?.item;
        const other=picks[key==="title"?"body":"title"];
        return <label key={key}>{label} 위치
          <select aria-label={label+" 위치"} disabled={!!reason||!candidates.length} value={picks[key]??""}
            onChange={e=>{setPicks({...picks,[key]:e.target.value});notify("");}}>
            <option value="">{current?"기존 연결 유지 · "+current:candidates.length?"위치 선택":"후보 없음"}</option>
            {candidates.map(({item,taken})=><option value={item.id} key={item.id} disabled={!!taken||item.id===other}>
              {item.location}{item.fontPt?" · "+item.fontPt+"pt":""} · {item.sample||"빈칸"}{taken?" ("+taken+" 연결됨)":""}
            </option>)}
          </select>
          {reason?<small>{reason}</small>:selected&&<small>{selected.location}{selected.fontPt?" · "+selected.fontPt+"pt":""} · {selected.sample||"빈칸"}</small>}
        </label>;
      })}
      <button type="button" className="secondary" disabled={!picks.title&&!picks.body} onClick={connect}>선택한 위치에 연결</button>
      {message&&<p role="status">{message}</p>}
      <p>빈 붙임이 길면 ‘앞부분만 사용’에서 ‘마지막 연결까지’를 눌러 범위를 확인하세요.</p>
    </fieldset>}
  </details>;
}

type Props={finishLabel?:string;pictureSelection?:boolean;press:boolean;auth:HostAccess;file:TemplateFile;model:string;current?:LayoutMap;
  confirm:(map:LayoutMap)=>void;close:()=>void;locked:boolean};

export function PositionReview({finishLabel,pictureSelection,press,auth,file,model,current,confirm,close,locked}:Props){
  const [correction,offer]=useState<{changes:string[],next:LayoutMap,apply:(preview?:FormReport)=>void}>();
  const dialog=useRef<HTMLDialogElement>(null);
  const [selected,pickIds]=useState<string[]>([]);
  const [full,approve]=useState(false);
  const lab=auth.headers["X-Form-Lab"]==="1";
  const [list,setList]=useState(false);
  const [protect,setProtect]=useState(true);
  const started=useRef(false);
  const [mode,setMode]=useState("");
  const [notes,setNotes]=useState<string[]>([]);
  const [checking,checkingNow]=useState(false);
  const [result,show]=useState<{key:string;report:FormReport}>();
  const [undo,remember]=useState<()=>void>();
  const root=useRef<HTMLElement>(null);
  const [scan,setScan]=useState<Scan>();
  const [front,setFront]=useState<{sha256:string;choices:FrontChoice[]}>();
  const [end,setEnd]=useState(0);
  const [clearOther,setClearOther]=useState(current?.clearOtherText??false);
  const trimChosen=useRef(false);
  const [trimTail,setTrimTail]=useState(lab&&!!current?.labTrim);
  const trialIndex=useRef(0);
  const [art,setArt]=useState(lab&&!!current?.labArt);
  const [appendPage,setAppendPage]=useState(lab&&!!current?.labAppendPage);
  const [flowTables,setFlowTables]=useState(lab&&!!current?.labFlow);
  const [fitPlacement,setFitPlacement]=useState(current?.fitPlacement??false);
  const [blankVectors,setBlankVectors]=useState(current?.blankVectors??false);
  const [scanning,setScanning]=useState(true);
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
  const [notice,notify]=useState("");
  const task=useRef<AbortController|null>(null);
  useEffect(()=>{
    if(file.frontOnly && !current?.through){
      setScanning(false);
      return ()=>task.current?.abort();
    }
    const ctrl=new AbortController();
    hostApi<Scan>(auth,"template-scan",{handle:file.handle,through:current?.through,flattenField:current?.flattenField},ctrl.signal).then(data=>{
      if(ctrl.signal.aborted)return;
      checkSource(file.handle,data,current);
      setScan(data);
    }).catch(err=>{if(!ctrl.signal.aborted)notify(explain(err));})
      .finally(()=>{if(!ctrl.signal.aborted)setScanning(false);});
    return ()=>{ctrl.abort();task.current?.abort();};
  },[auth,current,file.handle,file.frontOnly]);
  const [group,selectGroup]=useState(0);
  const groups=positionGroups(scan?.items??[]);
  const items=groups[group]??[];
  const {slots:chosen,properties}=activePositions(scan?.items??[],slots,rules);
  const local=Object.fromEntries(items.filter(x=>chosen[x.id]).map(x=>[x.id,chosen[x.id]]));
  const last=front&&lastLinked(front.choices,chosen);
  const compact=front&&lastLinked(front.choices,chosen,true);
  const picked=front?.choices.find(row=>row.through===end);
  async function scope(list:boolean,through?:number,cut?:string){
    if(scanning||busy||locked)return;
    setScanning(true);notify("");
    const controller=new AbortController();
    task.current=controller;
    try{
      const handle=file.handle;
      const prior=scan??current;
      if(list){
        const data=await hostApi<{sha256:string;choices:FrontChoice[]}>(auth,"template-front",{handle},controller.signal);
        if(controller.signal.aborted)return;
        checkSource(handle,{handle,sha256:data.sha256},prior);
        setFront(data);
        const row=cut&&data.choices.find(c=>c.lastIndex>=Number(cut.split("_")[1]));
        setEnd(row?row.through:0);
        if(cut&&!row)notify("이 위치에서 안전하게 자를 수 없습니다. 다른 문단을 선택하세요.");
        requestAnimationFrame(()=>root.current?.querySelector(".range")?.scrollIntoView({block:"center"}));
      }else{
        const flattenField=through?picked?.flattenField:undefined;
        const data=await hostApi<Scan>(auth,"template-scan",{handle,through,flattenField},controller.signal);
        if(controller.signal.aborted)return;
        checkSource(handle,data,prior);
        if(front)checkSource(handle,data,{handle,sha256:front.sha256});
        const previous=scan?chosen:current?.slots??{};
        if(flattenField || (prior && through!==prior.through && (Object.keys(previous).length||prior.through))){
          const next=activePositions(data.items,slots,rules).slots;
          const removed=Object.keys(previous).filter(id=>!next[id]).map(id=>previous[id]);
          const fields=removed.filter(key=>key!=="비우기");
          const names=[...new Set(fields)].slice(0,4).join(" · ");
          const warning=[
            through?"첫 구역 "+through+"번째 문단까지 사용합니다. 이후 문구·표·그림은 사본에서 빠집니다.":"모든 구역을 사용합니다.",
            ...(flattenField?["선택한 문단에 걸친 입력란은 사본에서 일반 문단으로 바뀝니다. 입력란 기능과 안내 문구가 사라집니다."]:[]),
            "같은 위치의 연결과 속성을 유지합니다. 제외되는 연결 "+fields.length+"곳"+(names?" ("+names+(fields.length>4?" 등":"")+")":"")+
              ", 비우기 "+(removed.length-fields.length)+"곳.",
            "범위를 다시 넓히면 원문이 남을 수 있습니다. 공유 전 고정 문구와 그림을 다시 검토하세요.",
            "범위를 바꿀까요?",
          ].join("\n");
          if(!window.confirm(warning))return;
        }
        pickIds([]);approve(false);remember(undefined);setMode("");setScan(data);setFront(undefined);selectGroup(0);
        setProposed(undefined);setSuggested(undefined);openCanvas(false);
        if(prior)notify("범위를 변경했습니다. 기존 문구와 그림을 확인하고 위치를 확정하세요.");
      }
    }catch(e){if(!controller.signal.aborted)notify(explain(e));}
    finally{if(!controller.signal.aborted){setScanning(false);task.current=null;}}
  }
  async function propose(retain=false){
    if(!scan || busy || covered.size)return;
    if(Object.keys(local).length && !window.confirm(retain?"연결은 그대로 두고 속성을 다시 제안받을까요?":"현재 위치와 속성을 새 제안으로 바꿀까요?"))return;
    setBusy(true);notify("문단과 표 위치를 분석하고 있습니다…");
    const controller=new AbortController();
    task.current=controller;
    try{
      const result=await studioRun(auth,model,file.workspace,proposalRequest(items,retain?local:{})+(mode?structureHints(items,local):""),[],
        {studio:"test",prompt:proposalGuide},controller.signal);
      if(controller.signal.aborted)return;
      const plan=suggestions(result.turn.answer,{...scan,items},retain?local:{});
      snapshot();
      const proposal=replacePositions(slots,items,retain?local:preserveCleared(items,local,plan.slots));
      if(mode&&!retain){setMode("AI 위치 제안");setNotes([]);}
      const properties=replacePositions(rules,items,retain
        ? Object.fromEntries(Object.keys(local).map(id=>[id,{...(plan.properties?.[id]??rules[id]),
          ...(rules[id]?.textStyle?{textStyle:rules[id].textStyle}:{}),
          ...(rules[id]?.indent?{indent:rules[id].indent}:{}),
          ...(rules[id]?.pressFit?{pressFit:rules[id].pressFit}:{}),
          ...(rules[id]?.lead?{lead:rules[id].lead}:{}),
          ...(rules[id]?.overflow?{overflow:rules[id].overflow,size:"auto"}:{})}]))
        : plan.properties??{});
      setRules(properties);setProposed(properties);
      setSlots(proposal);setSuggested(proposal);
      if(groups.length===1)openCanvas(true);
      notify("제안된 위치와 속성을 확인하세요. 원문 유지를 선택한 곳은 이전 문구가 그대로 남습니다.");
    }catch(e){notify(controller.signal.aborted?"제안을 중지했습니다.":explain(e));}
    finally{task.current=null;setBusy(false);}
  }
  const body=singleBodyId(chosen);
  const inlineSubtitle=press && body && !Object.values(chosen).includes("부제") && canHangSubtitle(rules[body]);
  const placement=press && scan && pressPlacement(scan.items,slots,rules);
  const locations=new Map(scan?.items.map(x=>[x.id,x.location.replace(/^구역 1 · /,"")]));
  const friendly=(s:string)=>lab?s.replace(/P\d+_\d+/g,id=>locations.get(id)??"선택 위치"):s;
  const leadOption=<>
    {placement && <div className="studio-line">
      <small>{placement.review.map(friendly).join(" · ")}</small>
      <button type="button" className="secondary" disabled={busy||locked||scanning||!!front} onClick={()=>{
        setSlots(placement.slots);setRules(placement.properties);setProposed(undefined);setSuggested(undefined);
        notify("보도자료 배치를 적용했습니다. 항목과 영역 속성을 검토한 뒤 위치를 확정하세요.");
      }}>보도자료 배치 적용</button>
    </div>}
    {press&&scan&&pressFitOptions(scan.items,chosen,properties).map(({id,fit,label})=><label key={fit}>
      <input type="checkbox" aria-label={label} disabled={busy||locked||scanning||!!front} checked={properties[id]?.pressFit===fit}
        onChange={e=>{
          const rule={...rules[id]};
          if(e.target.checked)rule.pressFit=fit;
          else delete rule.pressFit;
          changeRule(id,rule);
        }}/>
      {label}
      <small>{fit==="title"?"단독 제목 행과 한 열짜리 제목·부제 표에서 줄바꿈을 고려해 높이를 조정합니다. 병합 상태와 보호 설정에 따라 원본 배치를 유지합니다.":fit==="inline"?"‘보도시점’ 뒤에 두 시점을 빗금으로 구분해 넣습니다.":"같은 칸에 두 시점이 있으면 날짜를 숫자로 표시합니다. 시점이 길면 빈 배포 칸 너비의 일부를 쓸 수 있습니다."}</small>
    </label>)}
    {body&&<label>
      <input type="checkbox" disabled={busy||locked||scanning||!!front} checked={!!properties[body]?.lead}
        onChange={e=>{
          const rule={...rules[body]};
          if(e.target.checked)rule.lead=inlineSubtitle?"hanging":press?"marked":"unmapped";
          else delete rule.lead;
          changeRule(body,rule);
        }}/>
      따로 연결하지 않은 부제와 보도시점을 본문 앞에 넣기
    </label>}
    {body&&inlineSubtitle&&properties[body]?.lead&&<label>
      <input type="checkbox" aria-label="본문 앞 부제 내어쓰기" disabled={busy||locked||scanning||!!front}
        checked={properties[body].lead==="hanging"}
        onChange={e=>changeRule(body,{...rules[body],lead:e.target.checked?"hanging":"marked"})}/>
      본문 앞 부제 내어쓰기
      <small>항목마다 - 기호를 붙이고 둘째 줄부터 첫 글자에 맞춥니다.</small>
    </label>}
  </>;
  const flowConflict=Object.values(properties).some(rule=>rule.overflow&&(!body||rule.size==="fixed"));
  const disabled=flowConflict||locked||!!front||scanning||busy||!Object.values(chosen).some(v=>v!=="비우기");
  const mapping:LayoutMap|undefined=scan?{labTrim:trimTail||undefined,labArt:art||undefined,labFlow:flowTables||undefined,labAppendPage:appendPage||undefined,handle:scan.handle,sha256:scan.sha256,through:scan.through,flattenField:scan.flattenField,fitPlacement:fitPlacement||undefined,clearOtherText:clearOther||undefined,blankVectors:scan.vectors&&blankVectors||undefined,slots:chosen,properties}:undefined;
  const apply=()=>{if(mapping&&!disabled)confirm(mapping);};
  const fixed=busy||locked||scanning||!!front;
  const signatureOf=(m?:LayoutMap)=>JSON.stringify([press,m?.handle,m?.sha256,m?.through,m?.flattenField,
    !!m?.labTrim,!!m?.labArt,!!m?.labFlow,!!m?.labAppendPage,!!m?.fitPlacement,!!m?.clearOtherText,!!m?.blankVectors,m?.slots,m?.properties]);
  const signature=signatureOf(mapping);
  const report=result?.key===signature?result.report:undefined;
  function snapshot(){
    if(lab&&undo)return;
    remember(()=>()=>{
      pickIds([]);setScan(scan);setSlots(slots);setRules(rules);setMode(mode);setNotes(notes);
      setSuggested(suggested);setProposed(proposed);
      setTrimTail(trimTail);setArt(art);setFlowTables(flowTables);setFitPlacement(fitPlacement);setClearOther(clearOther);setBlankVectors(blankVectors);
      selectGroup(group);remember(undefined);show(result);notify("변경 전으로 되돌렸습니다.");
    });
  }
  function locate(id:string){
    const at=groups.findIndex(g=>g.some(x=>x.id===id));
    if(at<0)return;
    selectGroup(at);
    requestAnimationFrame(()=>{
      const input=root.current?.querySelector<HTMLInputElement>('[data-field="'+id+'"]');
      input?.focus({preventScroll:true});input?.scrollIntoView({block:"center"});
    });
  }
  async function generate(verify=false,whole=false){
    if(fixed||task.current)return;
    if(large&&!full&&!(lab&&pictureSelection&&!whole)){void scope(true);return;}
    if((current||Object.keys(chosen).length)&&!window.confirm("현재 범위·위치·속성을 새 자동 연결안으로 바꿀까요? 확정 전에는 되돌릴 수 있습니다."))return;
    const controller=new AbortController();
    task.current=controller;
    setScanning(true);notify("");
    try{
      const data=await hostApi<FormPlan>(auth,"template-suggest",{handle:file.handle,press,...(lab&&whole?{whole:true}:lab&&scan?.through?{through:scan.through,flattenField:scan.flattenField}:{})},controller.signal);
      if(controller.signal.aborted)return;
      checkSource(file.handle,data.scan,scan??current);
      const plan=(data.press&&pressPlacement(data.scan.items,data.slots,data.properties))||data;
      const next=activePositions(data.scan.items,plan.slots,plan.properties);
      snapshot();
      setScan(data.scan);setSlots(next.slots);setRules(next.properties);
      setSuggested(next.slots);setProposed(next.properties);selectGroup(0);setMode(data.mode);setNotes(data.review);
      const trim=trimTail||(lab&&!!data.labTrim&&!current&&!trimChosen.current);
      setTrimTail(trim);
      setClearOther(data.clearOtherText);setFitPlacement(true);show(undefined);
      if(verify&&Object.values(next.slots).some(v=>v!=="비우기")){
        const {handle,sha256,through,flattenField,vectors}=data.scan;
        // Match the manual check's option order so unchanged lab requests can share a result.
        try{await inspect({labTrim:trim||undefined,labArt:art||undefined,labFlow:flowTables||undefined,labAppendPage:appendPage||undefined,handle,sha256,through,flattenField,fitPlacement:true,
          clearOtherText:data.clearOtherText||undefined,blankVectors:vectors&&blankVectors||undefined,...next},controller);}
        catch(e){if(!controller.signal.aborted)notify("위치는 연결했습니다. "+explain(e)+" 서식 검사를 다시 눌러 주세요.");}
      }else if(!Object.keys(next.slots).length)notify("자동으로 연결할 위치를 찾지 못했습니다. 원본에서 항목을 선택하세요.");
    }catch(e){if(!controller.signal.aborted)notify(explain(e)+" 앞부분 범위를 지정하거나 불필요한 개체를 제거한 사본을 사용하세요.");}
    finally{if(!controller.signal.aborted){task.current=null;setScanning(false);checkingNow(false);}}
  }
  async function inspect(next:LayoutMap,controller:AbortController){
    checkingNow(true);show(undefined);
    const report=await hostApi<FormReport>(auth,"template-check",{mapping:next,press},controller.signal);
    if(!controller.signal.aborted)show({key:signatureOf(next),report});
  }
  async function check(next=mapping){
    if(!next||disabled||task.current)return;
    const controller=new AbortController();
    task.current=controller;
    setScanning(true);checkingNow(true);notify("");show(undefined);
    try{
      await inspect(next,controller);
    }catch(e){if(!controller.signal.aborted)notify(explain(e));}
    finally{if(!controller.signal.aborted){task.current=null;setScanning(false);checkingNow(false);}}
  }
  function setOption(key:"labTrim"|"labArt"|"labFlow"|"labAppendPage",enabled:boolean){
    if(key==="labTrim")trimChosen.current=true;
    ({labTrim:setTrimTail,labArt:setArt,labFlow:setFlowTables,labAppendPage:setAppendPage})[key](enabled);
    if(mapping&&Object.keys(chosen).length)void check({...mapping,[key]:enabled||undefined});
  }
  const warnings=report?.trials.flatMap(t=>t.issues);
  const move=press&&scan&&warnings&&subtitleAlternative(scan.items,chosen,properties,warnings);
  const titleFit=scan&&warnings&&titleAlternative(scan,chosen,properties,warnings);
  const flow=body&&scan?.items.some(x=>x.id===body&&x.canFlow)&&!rules[body]?.overflow;
  function correct(clean:boolean){
    if(!mapping||!scan||!report||disabled)return;
    const fields={...chosen},props={...properties};
    const changes:string[]=[];
    let fit=fitPlacement,clear=clearOther;
    if(clean){
      for(const id of report.review.kept){
        if(covered.has(id))continue;
        if(fields[id])props[id]={...props[id],missing:"blank"};
        else fields[id]="비우기";
      }
      if(report.review.objects)clear=true;
      changes.push("검토 대상 문구 "+report.review.kept.length+"곳과 개체 안 문구 "+report.review.objects+"곳을 비웁니다. 연결 항목은 값이 없는 경우에만 비웁니다.");
    }else{
      if(!fit){fit=true;changes.push("표와 그림의 넘침 보정");}
      if(flow&&body){props[body]={...props[body],size:"auto",overflow:"afterTable"};changes.push("표 안의 긴 본문을 표 뒤에 이어 쓰기");}
      if(move){
        changes.push(...move.review);
        Object.assign(fields,move.slots);
        for(const id of Object.keys(props))if(!move.properties[id])delete props[id];
        Object.assign(props,move.properties);
      }else if(placement){
        changes.push(...placement.review);
        Object.assign(fields,placement.slots);
        for(const [id,r] of Object.entries(placement.properties))props[id]={...props[id],...r};
        if(flow&&body)props[body].size="auto";
      }
      if(titleFit&&fields[titleFit.id]==="제목"){
        changes.push(titleFit.review);
        props[titleFit.id]={...props[titleFit.id],textStyle:titleFit.style};
      }
    }
    const active=activePositions(scan.items,fields,props);
    const next={...mapping,...active,fitPlacement:fit||undefined,clearOtherText:clear||undefined};
    chooseTrial(Math.max(0,report.trials.findIndex(t=>t.issues.some(i=>!i.notice))));
    offer({changes,next,apply:(preview)=>{

    snapshot();setRules(active.properties);setSlots(active.slots);setFitPlacement(fit);setClearOther(clear);
    if(preview)show({key:signatureOf(next),report:preview});else void check(next);
    }});
    dialog.current?.showModal();
  }
  function bulk(ids:string[],key:string){
    if(fixed)return;
    const next={...slots},props={...rules};
    for(const id of ids){
      if(covered.has(id))continue;
      if(key)next[id]=key;else delete next[id];
      delete props[id];
    }
    if(lab&&!undo)snapshot();
    setSlots(next);setRules(props);pickIds([]);
  }
  const large=lab&&scan&&!scan.through&&(scan.large||scan.items.length>=250||(scan.tableCount??0)>=30);
  useEffect(()=>{
    if(!lab||started.current||fixed||!scan&&!file.frontOnly||large&&!full&&!pictureSelection)return;
    started.current=true;
    if(!current)void generate(true);
    else if(mapping&&!disabled)void check();
  },[lab,fixed,scan,full,large,current]);
  const counts=new Map<string,number>();
  for(const v of Object.values(chosen))if(v!=="비우기")counts.set(v,(counts.get(v)??0)+1);
  const keep=scan?.items.filter(x=>!chosen[x.id] && !covered.has(x.id) && x.length).length;
  const visual=lab&&!list&&!front&&(!large||full||!!pictureSelection);
  const labels=scan?.items.filter(x=>(x.fixedLabel||x.columnHeading)&&!(suggested??current?.slots??chosen)[x.id])??[];
  function toggleProtection(){
    if(!protect){
      const assigned=labels.filter(x=>chosen[x.id]);
      if(assigned.length){
        if(!window.confirm("머리글로 인식한 칸의 연결을 해제하고 원문을 유지할까요?"))return;
        bulk(assigned.map(x=>x.id),"");
      }
    }
    setProtect(!protect);
  }
  const problems=warnings?.filter(x=>!x.notice)??[];
  const retained=report?.review.kept.length??0;
  useEffect(()=>{
    if(!lab||!visual||!auth.headers["X-Local-Form"]||!result||report||disabled||large)return;
    const timer=setTimeout(()=>void check(),650);
    return ()=>clearTimeout(timer);
  },[visual,signature,disabled,report,result,large]);
  const resetDialog=useRef<HTMLDialogElement>(null);
  const [comparison,compare]=useState<FormReport|null>();
  const [trial,chooseTrial]=useState(0);
  useEffect(()=>{
    if(!correction||!lab)return;
    const controller=new AbortController();
    const {signal}=controller;
    hostApi<FormReport>(auth,"template-check",{mapping:correction.next,press},signal)
      .then(r=>{if(!signal.aborted)compare(r);})
      .catch(()=>{if(!signal.aborted)compare(null);});
    return ()=>controller.abort();
  },[correction,lab,auth,press]);
  function advanced(){
    setList(true);
    window.scrollTo(0,0);
  }
  return <section ref={root} className={"position-review"+(visual?" visual-review":"")}>
    <dialog ref={resetDialog}><h2>전체 그대로 두기</h2>
      <p>모든 연결과 비우기를 해제합니다. 원문 속 개인정보가 사본에 남을 수 있습니다.</p>
      <div className="studio-line"><button type="button" className="secondary" onClick={()=>resetDialog.current?.close()}>취소</button>
        <button type="button" className="primary" onClick={()=>{
          snapshot();setSlots({});setRules({});setClearOther(false);pickIds([]);
          if(!visual){setBlankVectors(false);setFitPlacement(false);}
          resetDialog.current?.close();
        }}>연결 해제</button></div>
    </dialog>
    <dialog className={lab?"lab-compare":undefined} ref={dialog} onClose={()=>{offer(undefined);compare(undefined);}}>
      <h2>사본 보정 전후 비교</h2>
      {correction?.changes.map((v,i)=><p key={i}>{friendly(v)}</p>)}
      {lab&&report&&correction&&<>
        <div className="modes">{report.trials.map((t,i)=><button type="button" key={i} aria-pressed={i===trial} onClick={()=>chooseTrial(i)}>{t.name}</button>)}</div>
        <div className="proof-pair">{[report,comparison].map((r,i)=>{
          const t=r?.trials[trial];
          return <section key={i}><b>{i?"보정 후":"보정 전"} {t&&" · "+t.count+"쪽"}</b>
            {t?.svg?[t.svg,...(t.more??[])].map((svg,n)=><img key={n} alt={(i?"보정 후 ":"보정 전 ")+(n+1)+"쪽"} src={"data:image/svg+xml;base64,"+svg}/>):
            <p role="status">{r===undefined?"같은 시험 원고로 검사 중…":"비교 화면을 만들지 못했습니다. 적용 시 다시 검사합니다."}</p>}</section>;
        })}</div>
      </>}
      <p>원본은 유지됩니다. 사본에 적용하고 다시 검사할까요?</p>
      <div className="studio-line"><button type="button" className="secondary" onClick={()=>dialog.current?.close()}>취소</button>
      <button type="button" className="primary" disabled={lab&&comparison===undefined} onClick={()=>{dialog.current?.close();correction?.apply(comparison??undefined);}}>적용하고 재검사</button></div>
    </dialog>
    {visual&&scan&&<PositionCanvas auth={auth} scan={scan} slots={slots} name={file.name} suggested={suggested}
      key={scan.sha256+"-"+scan.through+"-"+scan.flattenField}
      cut={id=>{advanced();void scope(true,undefined,id);}} assign={(id,key)=>bulk([id],key)}
      covered={covered} toggleTable={toggleTable} locked={fixed} leadOption={leadOption}
      rules={rules} proposed={proposed} changeRule={changeRule} change={setSlots} close={advanced}
      disabled={disabled} confirm={apply}
      inline={{finishLabel,protectedIds:new Set(protect?labels.map(x=>x.id):[]),tools:<div className="map-tools">
        {!!labels.length&&<button type="button" aria-pressed={protect} disabled={fixed} onClick={toggleProtection}>표 머리글 보호 {protect?"켜짐":"꺼짐"}</button>}
        <button type="button" disabled={fixed} onClick={()=>resetDialog.current?.showModal()}>전체 그대로 두기</button>
        <button type="button" disabled={fixed} onClick={()=>void generate(true)}>자동 추천 복원</button>
      </div>,panel:<>
        <section className="map-check">
          <div className="pc-row"><strong>자동 검사</strong>
            <button type="button" disabled={disabled} onClick={()=>void check()}>다시 검사</button></div>
          <div className={"check-text "+(problems.length?"attention":"")} role="status">
            {scanning?"서식을 분석하고 있습니다…":report?problems.length?"확인할 항목 "+problems.length+"건":"예시 원고 3종 검사 완료":"칸을 바꾼 뒤 다시 검사해 주세요."}
            {problems.length>0&&<p>{problems[0].message}</p>}
            {report&&!problems.length&&!!warnings?.length&&<p>{warnings[0].message}</p>}
            {!!retained&&<p>원문 유지 {retained}곳 · 개인정보를 확인하세요.</p>}
          </div>
          {notice&&<p className="warn">{notice}</p>}
          {flowConflict&&<p className="warn">본문을 표 뒤에 이어 쓰려면 한 칸에만 연결하세요.</p>}
          {report?.review.sensitive.length?<p className="warn">개인정보가 남을 수 있는 위치를 검사 상세에서 확인하세요.</p>:null}
          {[...counts].map(([name,n])=>n>1&&<p key={name}>{name} {n}곳 연결 · 중복 여부를 확인하세요.</p>)}
          {!!scan.through&&<><small>첫 구역 {scan.through}번째 문단까지만 사용합니다.</small>
            {!file.frontOnly&&<button type="button" disabled={fixed} onClick={()=>void scope(false)}>전체 문서 선택</button>}</>}
          {!!problems.length&&(!fitPlacement||flow||move||placement||titleFit)&&<button type="button" disabled={disabled} onClick={()=>correct(false)}>보정안 확인·재검사</button>}
          <button type="button" onClick={advanced}>검사 상세 · 범위와 전체 목록 →</button>
        </section>
        <details className="map-options"><summary>고급 배치 설정</summary>
          {([["fitPlacement","표와 제목 맞춤","긴 제목과 표의 겹침을 줄입니다.",fitPlacement],
             ["labTrim","빈 문단 정리","비운 본문 주변의 빈 줄을 줄입니다.",trimTail],
             ["labArt","그림과 앞 표 함께 배치","그림 앞의 빈 줄을 정리합니다.",art],
             ["labFlow","떠 있는 표 겹침 보정","떠 있는 표를 글자처럼 배치합니다.",flowTables],
             ...(report?.review.appendedPictures||appendPage?[["labAppendPage","추가 그림은 항상 새 쪽에","기본은 잘릴 때만 이동합니다.",appendPage] as const]:[])] as const).map(([key,label,help,on])=>
            <button type="button" key={key} role="switch" aria-checked={on} disabled={fixed}
              onClick={()=>{
                if(key!=="fitPlacement")return setOption(key,!on);
                setFitPlacement(!on);if(mapping&&!disabled)void check({...mapping,fitPlacement:!on||undefined});
              }}><span>{label}<small>{help}</small></span><i/></button>)}
        </details>
      </>}}/>}
    {visual&&!scan&&scanning&&<div role="status" className="map-loading">서식의 표와 문단을 확인하고 있습니다…</div>}
    {(!visual||!scan&&!scanning)&&<>
    {lab&&scan&&!front&&<button type="button" className="secondary back-to-canvas" onClick={()=>{setList(false);window.scrollTo(0,0);}}>← 문서에서 칸 지정</button>}
    {large&&!full&&!pictureSelection&&<div className="doc-warning"><b>표가 많거나 긴 문서입니다. 앞부분만 선택하면 더 빠르게 확인할 수 있습니다.</b>
      <button type="button" disabled={fixed} onClick={()=>scope(true)}>사용 범위 정하기</button>
      <button type="button" disabled={fixed} onClick={()=>approve(true)}>전체 검사 허용</button></div>}
    {[...counts].map(([k,n])=>n>1&&<p key={k} className="doc-warning">{k} {n}곳 연결됨 · 나눠 넣는 항목이 아니면 중복을 확인하세요.</p>)}
    <b>{file.name} · v{file.version}</b>
    {file.frontOnly && <p className="doc-warning">문서 구조가 복잡해 전체를 읽지 못했습니다. 자동 연결하거나 ‘앞부분만 사용’에서 마지막 문단을 선택하세요. 원본 전체는 검색되지 않습니다.</p>}
    <p>자동 연결과 검사는 AI 호출 없이 원본을 보존한 채 사본으로 진행합니다.</p>
    <div className="studio-line">
      {!current&&!Object.keys(chosen).length&&<button type="button" className="primary" disabled={fixed} onClick={()=>void generate(true)}>자동 연결·검사</button>}
      {lab&&!pictureSelection&&scan?.hasPictures&&!scan.through&&<button type="button" className="secondary" disabled={fixed||!!large&&!full} onClick={()=>{
        if(window.confirm("자동 연결 범위를 문서 끝까지 넓힙니다. 붙임과 그림에 원래 내용이나 개인정보가 남을 수 있습니다. 안전하게 처리하지 못하는 그림은 제외됩니다. 계속할까요?"))void generate(true,true);
      }}>뒷부분 그림까지 전체 연결·검사</button>}
      <button type="button" className="secondary" disabled={fixed} onClick={()=>void generate()}>서식 자동 연결</button>
      <button type="button" className="secondary" disabled={!mapping||disabled||!!large&&!full} onClick={()=>void check()}>서식 검사</button>
      {undo&&!lab&&<button type="button" className="secondary" disabled={fixed} onClick={undo}>자동 변경 되돌리기</button>}
      {undo&&lab&&<button type="button" className="secondary" disabled={fixed} onClick={()=>{if(window.confirm("직접 고친 위치와 속성도 첫 변경 전 상태로 돌아갑니다. 계속할까요?"))undo();}}>처음 상태로 되돌리기</button>}
    </div>
    {lab&&<label><input type="checkbox" checked={trimTail} disabled={fixed} onChange={e=>setOption("labTrim",e.target.checked)}/> 비운 문단 정리 · 비운 본문과 이어진 빈 줄을 줄이고 끝에 남은 빈 문단을 제거합니다. 표와 그림은 유지합니다.</label>}
    {lab&&(report?.review.appendedPictures||appendPage)&&<label><input type="checkbox" checked={appendPage} disabled={fixed} onChange={e=>setOption("labAppendPage",e.target.checked)}/> 끝에 추가한 그림을 항상 새 쪽에서 시작 · 기본으로 쪽 아래에서 잘릴 때만 자동으로 옮깁니다.</label>}
    {lab&&<label><input type="checkbox" checked={art} disabled={fixed} onChange={e=>setOption("labArt",e.target.checked)}/> 그림과 앞 표 함께 배치 · 그림 앞의 연속 빈 줄과 입력란 안에서 비운 문단을 줄입니다. 앞 표의 긴 입력값은 왼쪽으로 정렬할 수 있습니다. 쪽 구성을 다시 확인하세요.</label>}
    {lab&&<label><input type="checkbox" checked={flowTables} disabled={fixed} onChange={e=>setOption("labFlow",e.target.checked)}/> 떠 있는 표 겹침 보정 · 첫 구역에서 위아래로 이동된 단독 표와 제목 위에 겹친 표를 글자처럼 배치합니다. 쪽 구성이 달라질 수 있습니다.</label>}
    {mapping&&(mode||(lab&&counts.size>0))&&<FormFields mode={mode||"직접 연결"} mapping={mapping} locations={locations} locate={locate} locked={fixed}/>}
    {mode&&notes.length>0&&<p className="doc-warning">최초 제안에서 확인할 점 · {friendly(notes.join(" "))}</p>}
    {lab&&scanning&&!auth.headers['X-Local-Form']&&<small>혼잡할 때는 요청 순서대로 처리합니다. 잠시 기다려 주세요.</small>}
    {checking&&<p role="status">가상 원고 3종을 채워 쪽별 배치를 확인하고 있습니다…</p>}
    {result&&!report&&<p role="status">연결 또는 속성이 바뀌었습니다. 서식을 다시 검사하세요.</p>}
    {report&&mapping&&<FormChecks option={lab?setOption:undefined} trialIndex={lab?trialIndex:undefined} range={lab&&!front?()=>scope(true):undefined} auth={auth} mapping={mapping} report={report} locations={locations} assign={(id,name)=>bulk([id],name)} fields={chosen} locate={locate} locked={disabled} clear={()=>correct(true)}
      fix={(!fitPlacement||flow||move||placement||titleFit)?()=>correct(false):undefined}/>}
    {model&&<p>AI 제안을 선택하면 시험 모델에 위치·항목 유형·글자 수·글자 모양 번호·기호 유형·그림 인접 여부·상대 배치 단서와 기존 연결 유형을 전송합니다. 파일과 원문 미리보기는 보내지 않습니다.</p>}
    <div className="studio-line">
      <button type="button" className="secondary" disabled={busy||locked||scanning||!!front} onClick={()=>void scope(true)}>앞부분만 사용</button>
      {scan?.through && <><small>첫 구역 · {scan.through}번째 문단까지 사용{scan.flattenField?" · 입력란 해제":""}</small>
        {!file.frontOnly && <button type="button" className="secondary" disabled={busy||locked||scanning} onClick={()=>void scope(false)}>전체 문서 선택</button>}</>}
      {scanning && !checking && <span role="status">문서 구조 확인 중…</span>}
    </div>
    {front && <fieldset className="range" disabled={busy||locked||scanning}>
      <p>첫 구역에서 선택한 문단과 그 앞부분만 사용합니다. 표는 통째로 포함됩니다. 이후의 문단과 붙임은 사본에서 빠지고 원본에는 남습니다.</p>
      <p>범위 안의 연결과 속성은 유지합니다. 확정 후 범위를 늘리면 이전에 비운 문구가 다시 나타날 수 있습니다.</p>
      {last ? <button type="button" className="secondary" onClick={()=>setEnd(last.through)}>마지막 연결까지</button>
        : Object.values(chosen).some(v=>v!=="비우기") && <small>연결한 위치가 선택 가능한 첫 구역 범위를 벗어납니다.</small>}
      {last && <small>‘비우기’를 제외한 마지막 연결과 입력란을 포함하려면 {last.through}번째 문단까지 필요합니다. 뒤에 필요한 문구나 그림이 있는지 확인하세요.</small>}
      {compact?.flattenField && <>
        <p className="doc-warning">마지막 연결은 {compact.through}번째 문단입니다. 입력란 끝까지 포함하면 뒤에 빈 쪽이 생길 수 있습니다. 뒤쪽 내용이 필요 없으면 사본에서 입력란을 풀어 범위를 줄일 수 있습니다.</p>
        <button type="button" className="secondary" onClick={()=>setEnd(compact.through)}>입력란을 풀고 마지막 연결까지</button>
      </>}
      <label>마지막 문단<select value={end} onChange={e=>setEnd(Number(e.target.value))}>
        <option value={0}>첫 구역에서 선택</option>
        {front.choices.map(c=><option key={c.through} value={c.through}>{c.through}{c.flattenField?" · 입력란 해제":""} · {c.sample||"빈 문단 또는 개체"}</option>)}
      </select></label>
      {picked?.flattenField && <p className="doc-warning">이 입력란은 {picked.fieldEnd}번째 문단까지 이어집니다. 사본의 입력란 기능을 해제하고 선택한 부분의 내용만 남깁니다. 원본은 그대로 유지됩니다.</p>}
      <button type="button" disabled={!end} className="secondary" onClick={()=>void scope(false,end)}>이 문단까지 사용</button>
      <button type="button" className="secondary" onClick={()=>setFront(undefined)}>범위 선택 닫기</button>
    </fieldset>}
    {scan && <GuideReview key={scan.through??"all"} scan={scan} slots={slots} rules={rules}
      locked={busy||locked||scanning||!!front} apply={(next,properties)=>{
        setSlots(next);setRules(properties);setProposed(undefined);setSuggested(undefined);
      }}/>}
    {groups.length>1 && <label>검토 구간
      <select value={group} disabled={busy||locked||scanning||!!front} onChange={e=>{selectGroup(Number(e.target.value));notify("");}}>
        {groups.map((part,i)=><option value={i} key={part[0].id}>
          {i+1} / {groups.length} · {part[0].location}부터 · {part.length}곳 중 {part.filter(x=>chosen[x.id]).length}곳 연결
        </option>)}
      </select>
    {model&&<small>AI 제안은 선택한 구간에만 적용됩니다. 다른 구간에서 지정한 위치도 함께 저장됩니다.</small>}
    </label>}
    <div className="studio-line">
      {model&&<button type="button" className="secondary" disabled={!scan||locked||!!front||scanning||!!covered.size} onClick={()=>busy?task.current?.abort():void propose()}>
        {busy?"제안 중지":"AI 위치 제안 · "+model}</button>}
      {model&&!!Object.keys(local).length&&<button type="button" className="secondary" disabled={!scan||locked||!!front||scanning||busy||!model||!!covered.size} onClick={()=>void propose(true)}>연결 유지 · AI 속성 제안</button>}
      <button type="button" className="secondary" disabled={!scan||locked||!!front||scanning||busy} onClick={()=>openCanvas(true)}>원본에서 위치 편집</button>
      <button type="button" className="secondary" disabled={busy} onClick={close}>취소</button>
    </div>
    {model&&!!covered.size&&<p>행 반복을 설정한 표의 머리글과 데이터 칸은 개별 연결할 수 없습니다. 모든 표의 행 반복을 해제하면 AI 제안을 다시 받을 수 있습니다.</p>}
    {notice && <p role="status">{notice}</p>}
    {scan && <>
      {canvas && <PositionCanvas auth={auth} scan={scan} slots={slots} name={file.name} suggested={suggested}
        cut={lab?(id)=>{openCanvas(false);void scope(true,undefined,id);}:undefined}
        assign={(id,key)=>bulk([id],key)} covered={covered} toggleTable={toggleTable} locked={fixed}
        leadOption={leadOption}
        rules={rules} proposed={proposed} changeRule={changeRule} change={setSlots} close={()=>openCanvas(false)} disabled={disabled} confirm={apply}/>}
      <p>원고의 항목명을 선택하거나 직접 입력하세요. 빈칸은 원문 유지, ‘비우기’는 기존 내용 삭제입니다. 연결한 값이 없으면 기본적으로 비웁니다. 같은 항목은 구역 안에서 문단 순서대로 채웁니다.</p>
      {scan.items.some(x=>x.repeatTable)&&<p>표의 행 수를 원고에 맞추려면 2행 1열에서 ‘원고 표에 맞춰 행 반복’을 선택하세요.</p>}
      <div className="studio-line">
        <button type="button" className="secondary" disabled={busy||locked||scanning||!!front||!keep} onClick={()=>{
          if(window.confirm("모든 검토 구간의 미연결 문구 "+keep+"곳을 비울까요? 고정할 문구는 지정값을 지워 복원하세요.")){
            setSlots(blankUnassigned(scan.items,slots,rules));notify("기존 연결은 유지했습니다. 고정할 문구와 그림을 확인하세요.");
          }
        }}>미연결 문구 모두 비우기</button>
        <label><input type="checkbox" checked={clearOther} disabled={busy||locked||scanning||!!front} onChange={e=>setClearOther(e.target.checked)}/>위치를 지정할 수 없는 문구 지우기</label>
      </div>
      {!!scan.unmappedText?.clearable && !clearOther && <p role="status" className="doc-warning">
        위치를 지정할 수 없는 문단 {scan.unmappedText.clearable}곳에 문구가 있습니다. ‘미연결 문구 모두 비우기’를 눌러도 남습니다. 이전 날짜나 담당자 정보가 있으면 위의 지우기 옵션을 선택하세요.
      </p>}
      {clearOther && <small>그림·표와 같은 문단에 있는 글자도 지웁니다. 공유 전에 고정 문구를 확인하세요.</small>}
      {!!scan.unmappedText?.protected && <p role="status" className="doc-warning">
        보호된 셀의 문단 {scan.unmappedText.protected}곳은 지울 수 없습니다. 공유할 수 없는 문구가 있으면 원본의 별도 사본에서 제거하세요.
      </p>}
      {!canvas && leadOption}
      <label><input type="checkbox" checked={fitPlacement} disabled={busy||locked||scanning||!!front} onChange={e=>setFitPlacement(e.target.checked)}/>
        표 안의 그림과 나란히 놓인 표의 넘침 보정</label>
      {lab&&fitPlacement&&auth.headers['X-Local-Form']&&<small>사본에서 긴 제목의 표 높이와 비운 표의 겹침을 조정합니다. 고정 글상자의 긴 제목은 가능한 경우 표와 본문을 이어 배치합니다.</small>}
      {fitPlacement && <small>원고를 채울 때 그림 전용 셀의 너비를 넘는 그림은 비율을 유지해 줄이고, 높이를 넘는 그림은 글자처럼 놓습니다. 마지막 그림 표를 다음 문단으로 옮기거나, 표 안의 빈 중복 머리말 때문에 가려진 그림을 표시할 수 있습니다. 사본에서 그림과 쪽수를 확인하세요.</small>}
      {scan.vectors && <label><input type="checkbox" checked={blankVectors} disabled={busy||locked||scanning||!!front} onChange={e=>setBlankVectors(e.target.checked)}/>
        공유용 사본에서 WMF·EMF 그림 자리 비우기 · 해당 그림은 표시되지 않습니다.</label>}
      {lab&&<div className="studio-line">
        <button type="button" disabled={fixed} onClick={()=>resetDialog.current?.showModal()}>전체 그대로 두기</button>
        <button type="button" disabled={fixed} onClick={()=>{snapshot();bulk(scan.items.filter(x=>x.fixedLabel).map(x=>x.id),"");notify("표 라벨을 유지합니다. 남아 있는 원문을 확인하세요.");}}>표 라벨 일괄 보호</button>
        <button type="button" disabled={fixed||!selected.length} onClick={()=>{snapshot();bulk(selected,"비우기");}}>선택 영역만 비우기 ({selected.length})</button>
      </div>}
      <datalist id="layout-keys">{keys.map(k=><option key={k} value={k}/>)}</datalist>
      <div className="position-list">
        {items.map(x=><div key={x.id}>{lab&&<label><input type="checkbox" checked={selected.includes(x.id)} disabled={fixed||covered.has(x.id)} onChange={e=>pickIds(e.target.checked?[...selected,x.id]:selected.filter(id=>id!==x.id))}/>선택 {x.fixedLabel?" · 표 라벨":""}</label>}<label>
          <span><small title={x.id}>{x.location}{x.fontPt?" · "+x.fontPt+"pt":""}</small><br/>{x.sample||"빈칸"}</span>
          <input list="layout-keys" placeholder={covered.get(x.id)??"원문 유지"} data-field={x.id} aria-label={x.id+" 항목"} maxLength={64}
            value={slots[x.id]??""} disabled={fixed||covered.has(x.id)}
            onChange={e=>!lab?setSlots({...slots,[x.id]:e.target.value}):bulk([x.id],e.target.value)}/>
        </label>
        <RepeatTableOption item={x} rule={rules[x.id]} change={r=>changeRule(x.id,r)} disabled={fixed} toggle={toggleTable}/>
        {!covered.has(x.id) && x.fontPt && x.fontPt<9 && ["본문","전체"].includes(chosen[x.id]) && !rules[x.id]?.textStyle &&
          <small className="doc-warning">이 위치는 {x.fontPt}pt입니다. 영역 속성에서 서식의 다른 글자 모양을 고를 수 있습니다.</small>}
        {!covered.has(x.id)&&chosen[x.id]&&chosen[x.id]!=="비우기"&&<details><summary>영역 속성</summary>
          <fieldset disabled={busy||locked||scanning||!!front}><PositionProperties field={chosen[x.id]} canFlow={x.canFlow&&chosen[x.id]==="본문"} styles={scan.textStyles} rule={rules[x.id]??{}} change={r=>changeRule(x.id,r)}/></fieldset>
        </details>}</div>)}
      </div>
      {flowConflict && <p role="alert">표 뒤에 이어 쓰려면 본문을 표 안 한 곳에만 연결하세요. 여러 위치를 쓰려면 영역 속성에서 이어 쓰기를 해제하세요.</p>}
      <p>{positionSummary(chosen,properties)} · 기존 문구 유지 {keep}곳</p>
      <button className="primary" type="button" disabled={disabled} onClick={apply}>위치 확정</button>
    </>}
    </>}
  </section>;
}
