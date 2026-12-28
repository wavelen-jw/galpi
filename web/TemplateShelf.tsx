import {useEffect, useState} from "react";
import {explain, hostApi, type HostAccess, type TemplateFile} from "./onedit";
import type {WritingFiles} from "./WritingSkills";

// Pins are private workspace resources. Never serialize handles in a shared skill.
export function TemplateShelf({auth,files,locked,open}:{
  auth:HostAccess; files:WritingFiles; locked:boolean; open?:(file:TemplateFile)=>void;
}){
  const [items,setItems]=useState<TemplateFile[]>([]);
  const [error,issue]=useState("");
  const [grid,setGrid]=useState(false);
  const [busy,wait]=useState(false);
  const [revision,refresh]=useState(0);
  const workspace=files.workspace;
  const choices=[...new Map([...files.originals,...files.library,...files.saved]
    .filter(f=>/\.hwpx$/i.test(f.name) && (!f.workspace || f.workspace===workspace))
    .map(f=>[f.id,f])).values()];
  useEffect(()=>{
    let live=true;
    hostApi<TemplateFile[]>(auth,"templates",{workspace}).then(rows=>{
      if(live)setItems(rows.filter(row=>row.method==="document" || row.method==="document-grid"));
    }).catch(err=>{if(live)issue(explain(err));});
    return ()=>{live=false;};
  },[auth,workspace,revision]);
  async function change(operation:()=>Promise<unknown>){
    wait(true);issue("");
    try{await operation();refresh(v=>v+1);}
    catch(err){issue(explain(err));}
    finally{wait(false);}
  }
  function add(source:string){
    return hostApi(auth,"template-add",{workspace,source,method:grid?"document-grid":"document"});
  }
  return <details className="studio-setup template-shelf" onToggle={e=>{
    if(e.currentTarget.open && files.loadLibrary)void files.loadLibrary().catch(err=>issue(explain(err)));
  }}>
    <summary>내 HWPX 서식 · {items.length}개</summary>
    <p>한/글에서 문단이나 표 셀에 {"{{제목}}, {{본문}}, {{전체}}"}를 넣으세요. 답변의 ‘항목명: 값’과 장 제목도 {"{{항목명}}"}으로 연결합니다.</p>
    <p>본문이 여러 문단이면 표시만 한 문단에 따로 두세요. 서식은 이 업무공간에서 나만 사용하며, 등록할 때 모델에 보내지 않습니다.</p>
    <fieldset disabled={busy || locked} className="skill-form">
      <label className="template-grid"><input type="checkbox" checked={grid} onChange={e=>setGrid(e.target.checked)}/>
        등록할 서식의 표 빈칸도 채우기</label>
      <small>두 칸짜리 행에서 왼쪽 항목명이 답변과 일치하면 오른쪽 빈칸에 한 줄 값을 넣습니다. 병합 셀과 중복 항목은 건너뜁니다.</small>
      <label>보관함에 올려 서식 등록
        <input type="file" accept=".hwpx" onChange={e=>{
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
        <span>{f.name} · v{f.version}{f.method==="document-grid" && " · 표 빈칸 포함"}</span>
        {open && <button type="button" className="secondary" onClick={()=>open(f)}>시험 결과 채우기</button>}
        <button type="button" className="secondary" onClick={()=>void change(()=>hostApi(auth,"template-remove",{handle:f.handle}))}>등록 해제</button>
      </div>)}
    </fieldset>
    {error && <p role="alert">{error}</p>}
  </details>;
}
