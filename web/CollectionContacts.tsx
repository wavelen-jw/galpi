import {useEffect,useState} from "react";
import {parseCSV,splitContacts,type Person} from "../scripts/form_lab/contacts";
import type {TeamClient} from "./Teams";
import {request} from "./Teams";
import type {Mailbox} from "./WorksMail";
type Contact={name:string;email:string;person?:string};
type Props={client:TeamClient;mailbox:Mailbox;apply:(rows:Contact[])=>void;existing:Set<string>};

export function Contacts({client,mailbox,apply,existing}:Props){
  const [people,set]=useState<Person[]>([]),[paste,text]=useState(""),[group,choose]=useState("");
  const [problem,fail]=useState(""),[query,search]=useState(""),[term,filter]=useState("");
  const [found,show]=useState<{people:Contact[];groups:{name:string;id:string}[]}>(),[busy,lock]=useState(false);
  const key="galpi.recipients."+client.headers["X-Galpi-Workspace"];
  const [recent,remember]=useState<Person[]>(()=>{
    try{
      const rows=JSON.parse(sessionStorage.getItem(key)||"[]");
      return Array.isArray(rows)?rows.filter(item=>item&&typeof item.name==="string"&&typeof item.email==="string"&&
        typeof item.dept==="string"&&(item.group==null||typeof item.group==="string")).slice(0,50):[];
    }catch{return [];}
  });
  const generation=mailbox.works?.generation;
  const path="/collections/directory";
  const enabled=mailbox.works?.canReadDirectory;
  useEffect(()=>{
    let current=true;show(undefined);
    if(!query.trim()||!enabled)return;
    const timer=setTimeout(()=>{
      void request(client,path,"POST",{generation,directory:true,search:query}).then(
        data=>{if(current)show(data);},()=>{if(current)fail("기관 주소록 권한과 연결 상태를 확인하세요.");});
    },350);
    return ()=>{clearTimeout(timer);current=false;};
  },[query,generation,enabled,client]);
  function display(list:Contact[]){
    set(list.map(p=>({name:p.person||p.name,dept:p.person?p.name:"",email:p.email})));choose("");filter("");fail("");
  }
  async function lookup(id:string){
    lock(true);
    try{display(await request(client,path,"POST",{generation,directory:true,group:id}));}
    catch{fail("구성원을 모두 확인할 수 없습니다. 연결 권한을 확인하세요.");}
    finally{lock(false);}
  }
  function save(rows:Person[]){
    remember(rows);
    try{if(rows.length)sessionStorage.setItem(key,JSON.stringify(rows));else sessionStorage.removeItem(key);}
    catch{fail(rows.length?"최근 담당자는 이 화면을 닫을 때까지만 표시됩니다.":"탭의 최근 기록을 삭제하지 못했습니다. 공용 PC에서는 탭을 닫아 주세요.");}
  }
  function confirmRows(){
    const selected=people.filter(p=>(!group||group===p.group)&&[p.name,p.email,p.dept].join(" ").toLowerCase().includes(term.toLowerCase()));
    const byMail=new Map(selected.filter(p=>!existing.has(p.email.toLowerCase())).map(p=>[p.email.toLowerCase(),p]));
    const rows=[...byMail.values()];
    if(!rows.length)return fail("추가할 주소가 없습니다. 중복과 검색 조건을 확인하세요.");
    if(!confirm(rows.length+"명 추가 · 중복 "+(selected.length-rows.length)+"명 제외\n"+rows.map(p=>p.name+" "+p.email).join("\n")+"\n명단만 추가하며 메일은 발송하지 않습니다."))return;
    apply(rows.map(p=>({name:p.dept||p.name,email:p.email})));
    fail("");save([...rows,...recent.filter(p=>!byMail.has(p.email.toLowerCase()))].slice(0,50));set([]);text("");
  }
  return <details className="intake-controls"><summary>담당자 이메일 · CSV · 최근 담당자</summary>
    <textarea value={paste} aria-label="이메일 여러 명 붙여넣기" placeholder="김담당 &lt;staff@example.test&gt;" onChange={e=>text(e.target.value)}/>
    <button type="button" className="secondary" onClick={()=>{
      const parsed=splitContacts(paste);
      set([]);choose("");filter("");
      if(parsed.errors.length)return fail("입력 형식 확인 · "+parsed.errors.join(", "));
      set(parsed.people);fail("");
    }}>주소 확인</button>
    <label>주소록 CSV<input type="file" accept=".csv,.tsv" onChange={async e=>{
      const file=e.target.files?.[0];e.target.value="";if(!file)return;
      set([]);choose("");filter("");fail("");
      try{if(file.size>2**20)throw Error("1MB 이하 CSV를 사용하세요.");set(parseCSV(await file.text()));}
      catch(e){fail((e as Error).message);}
    }}/></label>
    {recent.length>0&&<><button type="button" className="secondary" onClick={()=>{set(recent);choose("");filter("");}}>최근 담당자 {recent.length}명 · 이 탭</button>
      <button type="button" onClick={()=>{save([]);set([]);}}>최근 기록 삭제</button></>}
    {mailbox.works?.available&&(enabled?<label>구성원·연락처·부서·그룹<input aria-label="기관 주소록 검색" value={query} onChange={e=>search(e.target.value)}/></label>:
      <button type="button" className="secondary" onClick={()=>mailbox.connect(false,true,true)}>네이버웍스 조직도·주소록 연결</button>)}
    {found?.people.map(p=><button key={p.email} type="button" onClick={()=>display([p])}>{p.name} {p.person} · {p.email}</button>)}
    {found?.groups.map(g=><button key={g.id} disabled={busy} type="button" onClick={()=>lookup(g.id)}>{g.name} 구성원</button>)}
    {!!people.length&&<><input type="search" aria-label="가져온 주소 검색" value={term} onChange={e=>filter(e.target.value)}/>
    <select aria-label="CSV 그룹" value={group} onChange={e=>choose(e.target.value)}><option value="">모든 그룹</option>{[...new Set(people.map(p=>p.group))].map(g=>g&&<option key={g}>{g}</option>)}</select>
    <button type="button" className="secondary" onClick={confirmRows}>수신자 확인 후 추가</button></>}
    {problem&&<p role="alert">{problem}</p>}
  </details>;
}
