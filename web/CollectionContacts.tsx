import {Modal} from "./ui";
import {useEffect,useRef,useState} from "react";
import {parseCSV,splitContacts,type Person} from "../scripts/form_lab/contacts";
import type {TeamClient} from "./Teams";
import {request} from "./Teams";
import type {Mailbox} from "./WorksMail";
type Contact={name:string;email:string;person?:string};
type Props={pending:(value:boolean)=>void;client:TeamClient;mailbox:Mailbox;apply:(rows:Contact[])=>void;existing:Set<string>};

export function DirectorySearch({client,mailbox,display}:{client:TeamClient;mailbox:Mailbox;display:(rows:Contact[])=>void}){
  const [query,search]=useState(""),[problem,fail]=useState("");
  const [found,show]=useState<{people:Contact[];groups:{name:string;id:string}[]}>(),[busy,lock]=useState(false);
  const generation=mailbox.works?.generation;
  const path="/collections/directory";
  const enabled=mailbox.works?.canReadDirectory;
  useEffect(()=>{
    let current=true;show(undefined);fail("");
    if(!query.trim()||!enabled)return;
    const timer=setTimeout(()=>{
      void request(client,path,"POST",{generation,directory:true,search:query}).then(
        data=>{if(current)show(data);},()=>{if(current)fail("기관 주소록 권한과 연결 상태를 확인하세요.");});
    },350);
    return ()=>{clearTimeout(timer);current=false;};
  },[query,generation,enabled,client]);
  async function lookup(id:string){
    lock(true);
    try{display(await request(client,path,"POST",{generation,directory:true,group:id}));}
    catch{fail("구성원을 모두 확인할 수 없습니다. 연결 권한을 확인하세요.");}
    finally{lock(false);}
  }
  if(!enabled)return null;
  return <div className="contact-lookup">
    <input type="search" aria-label="기관 주소록 검색" placeholder="구성원·연락처·부서·그룹 검색" value={query}
      onKeyDown={e=>{if(e.key==="Enter")e.preventDefault();}} onChange={e=>search(e.target.value)}/>
    {found?.people.map(p=><button key={p.email} type="button" onClick={()=>display([p])}>{p.name} {p.person} · {p.email}</button>)}
    {found?.groups.map(g=><button key={g.id} disabled={busy} type="button" onClick={()=>lookup(g.id)}>{g.name} 구성원</button>)}
    {found&&!found.groups.length&&!found.people.length&&<small>일치하는 구성원이나 그룹이 없습니다.</small>}
    {problem&&<p role="alert">{problem}</p>}
  </div>;
}

export function Contacts({client,mailbox,apply,existing,pending}:Props){
  const [people,set]=useState<Person[]>([]),[paste,text]=useState(""),[group,choose]=useState("");
  const [problem,fail]=useState(""),[term,filter]=useState("");
  const key="galpi.recipients."+client.headers["X-Galpi-Workspace"];
  const [recent,remember]=useState<Person[]>(()=>{
    try{
      const rows=JSON.parse(sessionStorage.getItem(key)||"[]");
      return Array.isArray(rows)?rows.filter(item=>item&&typeof item.name==="string"&&typeof item.email==="string"&&
        typeof item.dept==="string"&&(item.group==null||typeof item.group==="string")).slice(0,50):[];
    }catch{return [];}
  });
  const waiting=!!(people.length||paste.trim());
  useEffect(()=>{pending(waiting);return ()=>pending(false);},[waiting,pending]);
  const csv=useRef<HTMLInputElement>(null);
  function display(list:Contact[]){
    stage(list.map(p=>({name:p.person||p.name,dept:p.person?p.name:"",email:p.email})));
  }
  function save(rows:Person[]){
    remember(rows);
    try{if(rows.length)sessionStorage.setItem(key,JSON.stringify(rows));else sessionStorage.removeItem(key);}
    catch{fail(rows.length?"최근 담당자는 이 화면을 닫을 때까지만 표시됩니다.":"탭의 최근 기록을 삭제하지 못했습니다. 공용 PC에서는 탭을 닫아 주세요.");}
  }
  const selected=people.filter(p=>(!group||group===p.group)&&[p.name,p.email,p.dept].join(" ").toLowerCase().includes(term.toLowerCase()));
  const [review,preview]=useState<Person[]>();
  function confirmRows(){
    const byMail=new Map(selected.filter(p=>!existing.has(p.email.toLowerCase())).map(p=>[p.email.toLowerCase(),p]));
    const rows=[...byMail.values()];
    if(!rows.length)return fail("추가할 주소가 없습니다. 중복과 검색 조건을 확인하세요.");
    preview(rows);
  }
  function add(rows:Person[]){
    preview(undefined);
    const byMail=new Set(rows.map(r=>r.email.toLowerCase()));
    apply(rows.map(p=>({name:p.dept||p.name,email:p.email})));
    fail("");save([...rows,...recent.filter(p=>!byMail.has(p.email.toLowerCase()))].slice(0,50));set([]);text("");
  }
  function stage(rows:Person[]){
    const unique=new Map(people.map(row=>[row.email.toLowerCase(),row]));
    const before=unique.size;
    for(const row of rows){
      const key=row.email.toLowerCase();
      if(!existing.has(key)&&!unique.has(key))unique.set(key,row);
    }
    const skipped=rows.length-(unique.size-before);
    set([...unique.values()]);choose("");filter("");
    fail(skipped?"중복 주소 "+skipped+"개를 제외했습니다.":"");
  }
  function enter(value:string){
    const parsed=splitContacts(value);
    if(parsed.errors.length){text(value);fail("이메일 형식을 확인하세요. "+parsed.errors.join(", "));return;}
    stage(parsed.people);text("");
  }
  return <section className="contact-entry">
    {review&&<Modal title="수신자를 명단에 추가할까요?" variant="organize form-decision" close={()=>preview(undefined)}>
      <div className="panel-body">
        <p>{review.length}명 추가 · 중복 {selected.length-review.length}명 제외</p>
        <ul className="contact-review">{review.map(row=><li key={row.email}>{row.name} {row.dept} · {row.email}</li>)}</ul>
        <p>명단에만 추가하며 메일은 발송하지 않습니다.</p>
        <div className="organize-actions">
          <button type="button" data-initial-focus onClick={()=>preview(undefined)}>취소</button>
          <button type="button" className="primary" onClick={()=>add(review)}>명단에 추가</button>
        </div>
      </div>
    </Modal>}
    <b>담당자 이메일</b>
    <div className="address-input">
      {selected.slice(0,50).map(p=><span className="contact-chip" key={p.email}>
        {p.name} {p.dept} · {p.email}
        <button type="button" aria-label={p.email+" 제외"} onClick={()=>set(people.filter(row=>row!==p))}>×</button></span>)}
      {selected.length>50&&<small>외 {selected.length-50}명</small>}
      <input type="text" value={paste} aria-label="이메일 여러 명 붙여넣기" autoComplete="off"
        placeholder="이메일 입력 후 Enter 또는 여러 명 붙여넣기" onChange={e=>text(e.target.value)}
        onKeyDown={e=>{
          if(!e.nativeEvent.isComposing&&["Enter",",",";"].includes(e.key)){e.preventDefault();if(paste.trim())enter(paste);}
        }}
        onPaste={e=>{
          const value=e.clipboardData.getData("text/plain");
          if(!paste&&/[;,，\n\t]/.test(value)){e.preventDefault();enter(value);}
        }}/>
      {paste.trim()&&<button type="button" className="secondary" onClick={()=>enter(paste)}>주소 확인</button>}
    </div>
    <div className="roster-actions">
    <button type="button" className="secondary" onClick={()=>csv.current?.click()}>주소록 CSV 가져오기</button>
    <input hidden ref={csv} aria-label="주소록 CSV" type="file" accept=".csv,.tsv" onChange={async e=>{
      const file=e.target.files?.[0];e.target.value="";if(!file)return;
      fail("");
      try{if(file.size>2**20)throw Error("1MB 이하 CSV를 사용하세요.");stage(parseCSV(await file.text()));}
      catch(e){fail((e as Error).message);}
    }}/>
    {recent.length>0&&<><button type="button" className="secondary" onClick={()=>{stage(recent);}}>최근 담당자 {recent.length}명 · 이 탭</button>
      <button type="button" onClick={()=>{save([]);}}>최근 기록 삭제</button></>}
    </div>
    {mailbox.works?.available&&<DirectorySearch client={client} mailbox={mailbox} display={display}/>}
    {!!people.length&&<div className="roster-actions"><input type="search" aria-label="가져온 주소 검색" placeholder="선택한 담당자 검색" value={term} onKeyDown={e=>{if(e.key==="Enter")e.preventDefault();}} onChange={e=>filter(e.target.value)}/>
    {people.some(p=>p.group)&&<select aria-label="CSV 그룹" value={group} onChange={e=>choose(e.target.value)}><option value="">모든 그룹</option>{[...new Set(people.map(p=>p.group))].map(g=>g&&<option key={g}>{g}</option>)}</select>}
    <button type="button" className="secondary" disabled={!selected.length||!!paste.trim()} onClick={confirmRows}>수신자 확인 후 추가</button>
    <button type="button" className="collection-more" onClick={()=>{set([]);choose("");filter("");fail("");}}>선택 비우기</button>
    <small>{selected.length}명 선택 · 아직 명단에 추가되지 않았습니다.</small></div>}
    {problem&&<p role="alert">{problem}</p>}
  </section>;
}
