import {useRef, useState} from "react";
import type {Memory} from "./chatTypes";
import {MEMORY_IMPORT_PROMPT, MEMORY_SECTIONS, parseMemoryImport} from "./memoryImport";
import {Icon, Modal} from "./ui";
import {WorkspaceOptions, type Space} from "./workspace";
import "./memoryTransfer.css";

const services = ["ChatGPT", "Claude", "Gemini", "Grok", "Copilot", "Perplexity", "DeepSeek", "기타"];
const keyOf = (value:string) => value.normalize().trim().replace(/\s+/g, " ").toLowerCase();
type Usage = NonNullable<Memory["imported"]>["usage"];
type Choice = {usage:Usage;workspace:string};
type Review = ReturnType<typeof parseMemoryImport>["items"][number] & Choice & {selected:boolean};
const recordKey = (scope:string,body:string)=>JSON.stringify([scope,keyOf(body)]);
const initialUsage = (section:number):Usage=>section===5?"default":"related";
const selectableTogether = (item:Review)=>item.section!==5 && item.usage==="related";
type Props = {
  memories: Pick<Memory,"body"|"scope"|"kind">[];
  spaces: Space[];
  enabled: boolean;
  close: () => void;
  save: (batch:{source:string,items:{section:number,body:string,usage?:Usage,workspace?:string}[]}) => Promise<void>;
};

export function MemoryUse({label,usage,workspace,spaces,disabled,change}:Choice & {
  label:string;spaces:Space[];disabled:boolean;change:(choice:Choice)=>void;
}) {
  return <div className="memory-use">
    <select aria-label={label+" 활용 방식"} value={usage} disabled={disabled}
      onChange={e=>change({usage:e.target.value as Usage,workspace})}>
      <option value="related">관련 질문만</option>
      <option value="default">기본으로 참고</option>
    </select>
    <select aria-label={label+" 적용 범위"} value={workspace} disabled={disabled}
      onChange={e=>change({usage,workspace:e.target.value})}>
      <WorkspaceOptions spaces={spaces} defaultLabel="모든 업무"/>
      {workspace&&!spaces.some(s=>s.name===workspace)&&<option value={workspace}>{workspace}</option>}
    </select>
  </div>;
}

export function MemoryTransfer({memories, spaces, enabled, close, save}:Props) {
  const [pasted, paste] = useState("");
  const [copied, copyStatus] = useState("");
  const [items, setItems] = useState<Review[]>([]);
  const [reviewing, review] = useState(false);
  const [source, setSource] = useState("");
  const [skipped, setSkipped] = useState(0);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const prompt = useRef<HTMLTextAreaElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);

  async function copy() {
    try {
      await navigator.clipboard.writeText(MEMORY_IMPORT_PROMPT);
      copyStatus("복사했습니다.");
    } catch {
      const details = prompt.current?.closest("details");
      if (details) details.open = true;
      prompt.current?.select();
      copyStatus("선택된 요청문을 직접 복사해 주세요.");
    }
  }

  function preview() {
    if (items.length) {
      review(true);
      return;
    }
    if (pasted.length > 100000) return setError("내용을 10만 자 이내로 나누어 붙여넣어 주세요.");
    const result = parseMemoryImport(pasted);
    if (!result.items.length) return setError("분류된 기억을 찾지 못했습니다. 요청문에 맞춰 받은 답변을 분류 제목과 함께 붙여넣어 주세요.");
    if (result.items.length > 100) return setError("한 번에 100개까지 검토할 수 있습니다. 분류 제목을 포함해 나누어 붙여넣어 주세요.");
    setSource(services.find(s=>keyOf(s)===keyOf(result.source)) ?? "기타");
    setSkipped(result.skipped);
    setItems(result.items.map(item=>({...item, selected:false,usage:initialUsage(item.section),workspace:""})));
    review(true);
    setError("");
  }

  const known = new Set(memories.map(m=>recordKey(m.scope,m.body)));
  const rows = items.map((item,id)=>{
    const key = recordKey(item.workspace||"global",item.body);
    const issue = !item.body.trim() ? "내용을 입력해 주세요." :
      item.body.length>4000 ? "4,000자 이내로 줄여 주세요." :
      known.has(key) ? "이 범위에 이미 있는 기억입니다." : "";
    if (!issue) known.add(key);
    return {...item,id,issue};
  });
  const chosen = rows.filter(r=>r.selected && !r.issue);
  const info = rows.filter(r=>selectableTogether(r) && !r.issue);
  const allInfo = info.length>0 && info.every(r=>r.selected);
  function update(id:number, patch:Partial<Review>) {
    setItems(old=>old.map((item,i)=>i===id ? {...item,...patch} : item));
  }
  async function submit() {
    if (!chosen.length || saving) return;
    setSaving(true);
    setError("");
    try {
      // Serialize the reviewed fields only. Never forward the paste, quotations or dates.
      await save({source, items:chosen.map(({section,body,usage,workspace})=>({
        section,body:body.trim(),usage:usage===initialUsage(section)?undefined:usage,workspace:workspace||undefined
      }))});
    } catch (err) {
      setError(err instanceof Error ? err.message : "저장하지 못했습니다. 다시 시도해 주세요.");
      setSaving(false);
    }
  }

  return <Modal title={reviewing?"가져올 기억 선택":"다른 AI에서 기억 가져오기"}
    variant="memory-transfer" closeLabel="기억 가져오기 닫기" close={()=>{if(!saving) close();}}>
    <div className="panel-body" key={reviewing?"review":"paste"}>
      {!reviewing ? <>
        <h3><span>1</span>다른 AI에게 기억 정리 요청</h3>
        <p>아래 요청문을 복사해 ChatGPT, Claude, Gemini 등 사용하던 AI의 대화창에 보내세요.</p>
        <button className="secondary copy-prompt" onClick={copy} data-initial-focus>
          <Icon name={copied==="복사했습니다."?"check":"copy"} size={16}/>요청문 복사</button>
        <span role="status">{copied}</span>
        <details><summary>요청문 보기</summary>
          <textarea aria-label="복사용 요청문" ref={prompt} readOnly rows={7} value={MEMORY_IMPORT_PROMPT}/>
        </details>
        <h3><span>2</span><label htmlFor="memory-paste">받은 답변 붙여넣기</label></h3>
        <textarea id="memory-paste" ref={input} rows={6} value={pasted} spellCheck={false} autoComplete="off"
          placeholder="분류 제목부터 마지막 ‘가져온 위치’까지 붙여넣으세요."
          onChange={e=>{paste(e.target.value);setItems([]);setError("");}}/>
        <p>붙여넣은 답변은 이 브라우저에서만 검토합니다. 비공개 업무자료와 민감한 개인정보는 빼 주세요.</p>
      </> : <>
        <div className="transfer-toolbar">
          <label>가져온 위치
            <select autoFocus value={source} disabled={saving} onChange={e=>setSource(e.target.value)}>
              {services.map(name=><option key={name}>{name}</option>)}
            </select>
          </label>
          {info.length>0 && <button disabled={saving} onClick={()=>setItems(items.map((item,i)=>
            !selectableTogether(item) || rows[i].issue ? item : {...item,selected:!allInfo}))}>
            {allInfo?"정보 선택 해제":"정보 전체 선택"}</button>}
        </div>
        <p>질문과 관련된 정보만 찾아봅니다. 말투나 작성 방식은 <b>기본으로 참고</b>를 선택하세요.
          업무공간을 지정하면 그곳에서만 쓰며 구성원에게 공유되지 않습니다.</p>
        {skipped>0 && <p role="status">목록 형식이 아니거나 내용이 없는 {skipped}개 줄은 제외했습니다.</p>}
        <p className="transfer-note">{enabled?"선택한 기억은 이후 AI에 전달될 수 있습니다. 근거와 날짜는 저장하지 않습니다.":
          "기억 활용이 꺼져 있습니다. 저장해도 직접 켜기 전에는 답변에 사용하지 않습니다."}</p>
        {MEMORY_SECTIONS.map((title,i)=>{
          const group = rows.filter(r=>r.section===i+1);
          if (!group.length) return null;
          return <section key={title}>
            <h3>{title}</h3>
            {i===4 && <p>계속 참고할 요청을 하나씩 선택하세요.</p>}
            {group.map(({id,body,issue,date,evidence,selected,usage,workspace})=>
              <div key={id} className="transfer-row">
                <input type="checkbox" checked={selected&&!issue} disabled={saving||!!issue}
                  aria-label={body+" 선택"} onChange={e=>update(id,{selected:e.target.checked})}/>
                <div>
                  <textarea aria-label={title+" 기억 "+(id+1)} disabled={saving} rows={Math.min(6,Math.ceil(body.length/34)||1)}
                    spellCheck={false} autoComplete="off" value={body} onChange={e=>update(id,{body:e.target.value})}/>
                  <MemoryUse label={title+" 기억 "+(id+1)} usage={usage} workspace={workspace} spaces={spaces} disabled={saving}
                    change={choice=>update(id,choice)}/>
                  {issue && <small>{issue}</small>}
                  {(evidence || date) && <details><summary>근거 보기{date && " · "+date}</summary>
                    <blockquote>{evidence}</blockquote></details>}
                </div>
              </div>)}
          </section>;
        })}
      </>}
    </div>
    {error && <div role="alert">{error}</div>}
    <footer>
      {reviewing && <button className="transfer-back" disabled={saving} onClick={()=>{
        review(false);setError("");requestAnimationFrame(()=>input.current?.focus());
      }}>다시 붙여넣기</button>}
      <button className="secondary" onClick={close} disabled={saving}>취소</button>
      {reviewing ? <button className="primary" disabled={saving||!chosen.length} onClick={submit}>
        {saving?"저장 중…":chosen.length+"개 저장"}</button> :
        <button className="primary" disabled={!pasted.trim()} onClick={preview}>기억 검토</button>}
    </footer>
  </Modal>;
}
