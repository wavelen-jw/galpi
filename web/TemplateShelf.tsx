import {SkillLink,type LayoutStatus} from "./SkillLink";
import {PositionReview} from "./PositionReview";
import {positionSummary,type LayoutMap} from "./layoutProposal";
import {useEffect, useState} from "react";
import {explain, hostApi, type HostAccess, type TemplateFile} from "./onedit";
import type {WritingFiles} from "./WritingSkills";

// Pins are private workspace resources. Never serialize handles in a shared skill.
export function TemplateShelf({press=false,auth,files,locked,open,model,previous,mapping,choose,editing,review}:{
  previous?:LayoutStatus;press?:boolean; model:string; mapping?:LayoutMap; choose:(value?:LayoutMap)=>void;
  editing?:string; review:(handle?:string)=>void;
  auth:HostAccess; files:WritingFiles; locked:boolean; open?:(file:TemplateFile)=>void;
}){
  const [list,setList]=useState<TemplateFile[]>();
  const items=list??[];
  const linked=mapping&&items.find(f=>f.handle===mapping.handle&&f.method==="document");
  const [failed,setFailed]=useState(false);
  const [error,issue]=useState("");
  const [grid,setGrid]=useState(false);
  const [busy,wait]=useState(false);
  const [revision,refresh]=useState(0);
  const workspace=files.workspace;
  const file=items.find(x=>x.handle===editing);
  const choices=[...new Map([...files.originals,...files.library,...files.saved]
    .filter(f=>/\.hwpx$/i.test(f.name) && (!f.workspace || f.workspace===workspace))
    .map(f=>[f.id,f])).values()];
  useEffect(()=>{
    let live=true;
    setList(undefined);setFailed(false);
    hostApi<TemplateFile[]>(auth,"templates",{workspace}).then(rows=>{
      if(live)setList(rows.filter(row=>row.method==="document" || row.method==="document-grid"));
    }).catch(err=>{if(live){setFailed(true);issue(explain(err));}});
    return ()=>{live=false;};
  },[auth,workspace,revision]);
  async function change(operation:()=>Promise<unknown>){
    wait(true);issue("");
    try{await operation();refresh(v=>v+1);}
    catch(err){issue(explain(err));}
    finally{wait(false);}
  }
  function add(source:string,asGrid=grid){
    return hostApi<TemplateFile>(auth,"template-add",{workspace,source,method:asGrid?"document-grid":"document"}).then(item=>{
      if(!asGrid)review(item.handle);
    });
  }
  return <details className="studio-setup template-shelf" onToggle={e=>{
    if(e.currentTarget.open && files.loadLibrary)void files.loadLibrary().catch(err=>issue(explain(err)));
  }}>
    <summary>내 HWPX 서식 · {failed?"조회 실패":!list?"확인 중":items.length+"개"}
      {mapping&&list&&(linked?" · 위치 연결됨":" · 연결 확인 필요")}</summary>
    <button type="button" className="secondary" disabled={busy||locked||!!editing} onClick={()=>{
      issue("");refresh(v=>v+1);
      if(files.loadLibrary)void files.loadLibrary().catch(err=>issue(explain(err)));
    }}>서식 새로고침</button>
    <p>HWPX를 등록하고 입력 위치를 직접 지정하거나 AI 제안을 검토하세요. 스킬마다 서식 하나를 연결할 수 있습니다. 위치 확정 후 스킬을 저장하세요.</p>
    {mapping && <div className="studio-line">
      {linked?<div><SkillLink edition={linked.edition} spaces={files.spaces} name={linked.name} layout/>
        <div>{positionSummary(mapping.slots,mapping.properties)}</div>
        {linked.edition?.newer&&!editing&&<button type="button" className="secondary" disabled={busy||locked}
          onClick={()=>void change(()=>add(linked.edition!.newer!,false))}>최신본으로 위치 다시 설정</button>}
      </div>:list&&<div role="alert">
        {previous?.edition&&<SkillLink edition={previous.edition} layout spaces={files.spaces} name="이전 서식"/>}
        <p>{previous?.connected&&previous.scope!==workspace?"서식을 등록한 업무공간을 확인하세요.":"서식이 이동·삭제되었거나 등록 또는 접근 권한이 해제되었습니다."}
        {" "}기존 파일을 등록해 입력 위치를 다시 설정하거나 연결을 해제하세요.</p>
      </div>}
      <button className="secondary" type="button" disabled={locked||!!editing} onClick={()=>choose()}>연결 해제</button>
    </div>}
    <details><summary>직접 표시한 양식 사용법</summary><p>한/글에서 문단이나 표 셀에 {"{{제목}}, {{본문}}, {{전체}}"}를 넣으세요. 답변의 ‘항목명: 값’과 장 제목도 {"{{항목명}}"}으로 연결합니다.</p>
    <p>본문이 여러 문단이면 표시만 한 문단에 따로 두세요.</p></details>
    <p>원본은 나만 볼 수 있고 등록할 때 AI에 보내지 않습니다. 저장 후 스킬 수정에서 검토한 사본만 공유할 수 있습니다.</p>
    <fieldset disabled={busy || locked} className="skill-form">
      <details><summary>기존 표의 단순 빈칸 채우기 옵션</summary><label className="template-grid"><input type="checkbox" checked={grid} onChange={e=>setGrid(e.target.checked)}/>
        등록할 서식의 표 빈칸도 채우기</label>
      <small>두 칸짜리 행에서 왼쪽 항목명이 답변과 일치하면 오른쪽 빈칸에 한 줄 값을 넣습니다. 병합 셀과 중복 항목은 건너뜁니다.</small></details>
      {!editing && <>
      <label>보관함에 올려 서식 등록
        <input type="file" aria-label="보관함에 올려 서식 등록" accept=".hwpx" onChange={e=>{
          const file=e.target.files?.[0];e.target.value="";
          if(file)void change(async()=>add(await files.keep(file)));
        }}/>
      </label>
      <label>기존 파일 등록
        <select value="" onChange={e=>{const id=e.target.value;if(id)void change(()=>add(id));}}>
          <option value="">HWPX 선택</option>
          {choices.map(f=><option key={f.id} value={f.id}>{f.name} · v{f.version}</option>)}
        </select>
      </label>
      {items.map(f=><div className="studio-line" key={f.handle}>
        <span>{f.name} · v{f.version}{f.edition?.newer&&" · 최신본 v"+f.edition.latest}{f.edition?.blocked&&" · AI 전송 차단"}{f.method==="document-grid" && " · 표 빈칸 포함"}</span>
        {f.method==="document" && <button type="button" className="secondary" onClick={()=>review(f.handle)}>입력 위치 설정</button>}
        {open && <button type="button" className="secondary" onClick={()=>open({...f,layoutMap:mapping?.handle===f.handle?mapping:undefined})}>시험 결과 채우기</button>}
        <button type="button" className="secondary" disabled={mapping?.handle===f.handle} onClick={()=>void change(()=>hostApi(auth,"template-remove",{handle:f.handle}))}>등록 해제</button>
      </div>)}</>}
      {file && <PositionReview press={press} key={file.handle} auth={auth} file={file} model={model} locked={locked}
        current={mapping?.handle===file.handle?mapping:undefined} close={()=>review()}
        confirm={map=>{choose(map);review();}}/>}
      {editing && !file && <button type="button" onClick={()=>review()}>목록으로 돌아가기</button>}
    </fieldset>
    {error && <p role="alert">{error}</p>}
  </details>;
}
