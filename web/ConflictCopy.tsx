import {downloadFile} from "./turnStream";
import {useEffect,useState} from "react";
import type {Control} from "./documents";
import type {Editor} from "./onedit";
import {same} from "./selectionStatus";
import {Modal} from "./ui";
import type {ComparisonDoc,Paragraph} from "./conflictText";
import "./conflictCopy.css";

type Latest={id:string;name:string;version:number;lines:string[];partial:boolean};
type Reader=typeof import("./conflictText");
type Pair={
  latest:Latest;binding:NonNullable<Editor["state"]>["binding"];
  saved:ComparisonDoc;draft:ComparisonDoc;savedFile?:ArrayBuffer;draftFile:ArrayBuffer;
  result:ReturnType<Reader["compareDocs"]>;formatLabel:Reader["formatLabel"];
};

function Text({value}:{value:Paragraph}){
  if(!value.runs.length)return <>{value.text||"\u00a0"}</>;
  return <>{value.runs.map((run,i)=><span key={i} style={{
    fontWeight:run.bold?750:400,fontStyle:run.italic?"italic":undefined,
    textDecoration:run.underline?"underline":undefined,
    fontSize:run.size?Math.min(24,Math.max(12,run.size))+"px":undefined,
  }}>{run.text}</span>)}</>;
}

function Picture({data,label}:{data?:Uint8Array;label:string}){
  const [source,setSource]=useState("");
  useEffect(()=>{
    if(!data)return;
    const url=URL.createObjectURL(new Blob([new Uint8Array(data)],{type:"image/png"}));
    setSource(url);
    return ()=>URL.revokeObjectURL(url);
  },[data]);
  return source?<img src={source} alt={label} onError={()=>setSource("")}/>:<small>{label} · 원본에서 확인</small>;
}

function Preview({doc,title,download}:{doc:ComparisonDoc;title:string;download?():void}){
  return <section>
    <div className="conflict-heading"><strong>{title}</strong>
      {download&&<button type="button" className="team-link" onClick={download} aria-label={title+" 전체 파일 받기"}>전체 파일 받기</button>}
    </div>
    <div role="region" aria-label={title+" 미리보기"} tabIndex={0} className="conflict-sheet">
      {doc.blocks.map((block,i)=>{
        if(block.kind==="text")return <div key={i}><Text value={block}/></div>;
        if(block.kind==="picture")return <Picture key={i} data={block.png} label={block.label}/>;
        const rows=Array.from({length:block.rows},()=>[] as typeof block.cells);
        for(const cell of block.cells)rows[cell.row-1].push(cell);
        return <div key={i} className="conflict-grid"><table>
          <caption>{block.label} · {block.rows}행 {block.cols}열</caption>
          <thead><tr><th/>{Array.from({length:block.cols},(_,col)=><th scope="col" key={col}>{col+1}열</th>)}</tr></thead>
          <tbody>{rows.map((cells,r)=><tr key={r}><th scope="row">{r+1}행</th>
            {cells.map(c=><td key={c.col} rowSpan={c.rows} colSpan={c.cols} title={c.value.label}><Text value={c.value}/></td>)}
          </tr>)}</tbody>
        </table></div>;
      })}
      {!doc.blocks.length&&<small>미리 볼 본문이 없습니다.</small>}
    </div>
    {!!doc.omitted.length&&<small>미리보기에서 제외 · {doc.omitted.join(", ")}</small>}
  </section>;
}

async function readSaved(auth:Control["auth"],latest:Latest,signal:AbortSignal,max:number){
  if(!/\.hwpx$/i.test(latest.name))return;
  const url=auth.apiRoot+"/files/"+encodeURIComponent(latest.id)+"/download";
  return downloadFile(url,auth.headers,response=>readBounded(response,max),signal);
}

async function readBounded(response:Response,max:number){
  const length=Number(response.headers.get("content-length"));
  if(!response.ok||!response.body||length>max){
    await response.body?.cancel();
    return;
  }
  // A proxy may stream without a length, or provide the compressed length.
  const reader=response.body.getReader(),chunks:Uint8Array<ArrayBuffer>[]=[];
  let received=0;
  for(;;){
    const {done,value}=await reader.read();
    if(done)break;
    received+=value.byteLength;
    if(received>max){await reader.cancel();return;}
    chunks.push(value);
  }
  if(received&&(!length||received===length||response.headers.has("content-encoding")))return new Blob(chunks).arrayBuffer();
}

export function ConflictCopy({d,e,copy}:{d:Control;e:Editor;copy:(latest:boolean,text?:string)=>void}){
  const [pair,show]=useState<Pair>();
  const [limit,extend]=useState(64);
  const [chosen,chooseLine]=useState<number>();
  const [error,fail]=useState("");
  const close=()=>d.setConflict(undefined);
  const [copied,report]=useState("");
  async function copyLine(text:string,label:string){
    try{
      await navigator.clipboard.writeText(text);
      report("내 작업본 "+label+" 문구를 복사했습니다. 최신본의 적용 위치를 확인한 뒤 붙여넣으세요.");
    }catch{report("문구를 직접 선택하고 복사하세요.");}
  }
  const source=e.source;
  useEffect(()=>{
    const controller=new AbortController(),signal=controller.signal;
    async function compare(){
      if(!source||!e.state)throw Error();
      const binding=e.state.binding;
      const [latest,reader]=await Promise.all([
        d.read("/files/"+encodeURIComponent(source)+"/versions/latest-text","GET",undefined) as Promise<Latest>,
        import("./conflictText"),
      ]);
      if(signal.aborted)return;
      const snapshot=await e.export();
      try{
        if(!same(snapshot.binding,binding))throw Error("STALE_DOCUMENT");
      }finally{await e.releaseExport(snapshot);}
      if(signal.aborted)return;
      const draftFile=snapshot.bytes;
      let draft:ComparisonDoc;
      try{draft=reader.conflictText(draftFile);}
      catch{
        const context=await e.workingContext("1",binding.documentInstanceId);
        if(!same(context.binding,binding))throw Error("STALE_DOCUMENT");
        const lines=context.body.entries.flatMap(x=>x.text?.split(/\r?\n/).filter(t=>t.trim())??[]);
        draft=reader.plainPreview(lines,"크기 또는 문서 구조 제한으로 첫 본문 일부만 표시");
      }
      const savedFile=await readSaved(d.auth,latest,signal,reader.maxComparisonBytes).catch(()=>undefined);
      if(signal.aborted)return;
      let saved:ComparisonDoc;
      try{
        if(!savedFile)throw Error();
        saved=reader.conflictText(savedFile);
      }catch{
        saved=reader.plainPreview(latest.lines,latest.partial?"저장본에서 추출한 본문 일부만 표시":"파일 크기·형식 또는 읽기 제한으로 추출 본문만 표시");
      }
      if(!e.state||!same(e.state.binding,binding))throw Error("STALE_DOCUMENT");
      show({latest,binding,saved,draft,draftFile,savedFile,result:reader.compareDocs(saved,draft),formatLabel:reader.formatLabel});
    }
    show(undefined);chooseLine(undefined);report("");fail("");
    void compare().catch(()=>{if(!signal.aborted)fail("문서를 비교할 수 없습니다. 현재 내용을 사본으로 보관하세요.");});
    return ()=>controller.abort();
  },[e,source,d.read,d.auth]);
  const changed=pair&&(!e.state||!same(e.state.binding,pair.binding));
  const clean=e.unsaved===false && !e.saveError && !e.draftIssue && !e.privateRecovery;
  return <Modal title={clean?"새 저장본 · 변경 비교":"저장 충돌 · 변경 비교"} variant="doc-library conflict-copy" close={close}>
    <div className="panel-body">
      <p>{clean?"현재 문서에 저장하지 않은 변경이 없습니다. 최신본을 열거나 이전 버전을 계속 볼 수 있습니다.":
        e.privateRecovery?"개인 복구본에 보관했습니다. 정식 저장본은 바뀌지 않았습니다.":"기존 저장본을 변경하지 않았습니다. 현재 수정분을 먼저 사본으로 보관하세요."}</p>
      <div className="organize-actions">
        {clean&&pair&&!changed&&<button className="primary" onClick={()=>{close();void d.openNewest(pair.latest);}}>최신본 열기</button>}
        <button className={clean?"secondary":"primary"} onClick={()=>{close();copy(false);}}>사본으로 저장</button>
        {!clean&&pair&&!changed&&<button className="secondary" onClick={()=>{close();copy(true,chosen===undefined?undefined:pair.result.changes[chosen].draft?.text);}}>사본 저장 후 최신본 열기</button>}
        {e.privateRecovery&&<button className="secondary" onClick={()=>{close();void d.openRecovery(e.privateRecovery!);}}>개인 복구본 열기</button>}
        <button className="secondary" onClick={close}>계속 편집</button>
      </div>
      {error||changed?<p role="alert">{error||"비교하는 동안 작업본이 바뀌었습니다. 편집을 계속하거나 새 사본을 저장하세요."}</p>:!pair?<p>비교 중…</p>:<>
        {!!pair.result.summary.length&&<ul className="conflict-summary">{pair.result.summary.map(label=><li key={label}>{label}</li>)}</ul>}
        <div className="conflict-previews">
          <Preview doc={pair.saved} title={"최신 저장본 v"+pair.latest.version} download={pair.savedFile?
            ()=>d.saveMarkdown(new Blob([pair.savedFile!],{type:"application/hwp+zip"}),pair.latest.name):undefined}/>
          <Preview doc={pair.draft} title="내 작업본" download={()=>d.saveMarkdown(new Blob([pair.draftFile],{type:"application/hwp+zip"}),e.name.replace(/(?:\.hwpx?)?$/i," (작업본).hwpx"))}/>
        </div>
        <small>{!pair.result.plain&&"본문·표·그림은 각각 등장 순서로, 셀은 행과 열로 비교합니다. "}그림은 본문이 참조한 PNG만 표시합니다.
          쪽 배치·글꼴·색상·그림 효과·표 테두리 등 세부 서식은 전체 파일을 받아 한글에서 확인하세요.
          {!pair.savedFile&&" 최신 저장본은 업무공간의 버전 기록에서 받을 수 있습니다."}</small>
        {pair.result.plain&&<p role="alert">한쪽의 문서 구조를 읽을 수 없어 문구를 추출 순서로만 비교합니다. 표의 내용은 같은 위치에 대응하지 않을 수 있습니다.</p>}
        {chosen!==undefined&&<p role="status">내 작업본 {pair.result.changes[chosen].label}을 선택했습니다. 사본 저장 후 최신본을 열고 바꿀 위치를 선택하세요.</p>}
        {copied&&<p role="status">{copied}</p>}
        <div className="version-diff">
          <strong>{pair.result.plain?"추출한 문구 차이":"문구·글자 서식 차이"} {pair.result.changes.length}곳</strong>
          {pair.result.changes.slice(0,limit).map(({saved,draft,label,format},i)=><div className="diff-pair" key={label}>
            <div className="diff-before"><small>저장본 · {label}{format&&saved&&" · "+(pair.formatLabel(saved)||"기본")}</small>
              {saved?<Text value={saved}/>:"해당 위치 없음"}</div>
            <div className="diff-after"><small>내 작업본 · {label}{format&&draft&&" · "+(pair.formatLabel(draft)||"기본")}</small>
              {draft?<Text value={draft}/>:"해당 위치 없음"}
              {draft?.text&&<div><button type="button" className="team-link" onClick={()=>void copyLine(draft.text,label)}>이 문구 복사</button>
                {!clean&&draft.text.length<=4000&&<button type="button" className="team-link" aria-pressed={chosen===i} onClick={()=>chooseLine(chosen===i?undefined:i)}>{chosen===i?"✓ 선택 해제":"최신본에 가져오기"}</button>}</div>}
            </div>
          </div>)}
        </div>
        {pair.result.changes.length>limit&&<button className="secondary" onClick={()=>extend(n=>n+64)}>다음 구간 비교 · {pair.result.changes.length-limit}곳 남음</button>}
      </>}
    </div>
  </Modal>;
}
