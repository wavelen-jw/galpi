import {DirectorySearch} from "./CollectionContacts";
import {useEffect,useState} from "react";
import {Modal} from "./ui";
import {request,type TeamClient} from "./Teams";
import type {Mailbox} from "./WorksMail";
import {agency,type Recipient} from "./CollectionMail";

type Contact=Recipient & {person?:string};
type Row=Contact & {checked:boolean};
type Group={title:string;revision:string;rows:Contact[]};
type Tag={id:string;name:string;company:boolean};
type Props={client:TeamClient;mailbox:Mailbox;excluded:Set<string>;current:Recipient[];close:()=>void;apply:(rows:Recipient[])=>void};
const directory="/collections/directory",groups="/collections/groups";

export function Directory({client,mailbox,excluded,current,close,apply}:Props){
  const {works}=mailbox;
  const [term,setTerm]=useState("");
  async function lookup(feature:string){
    lock(true);fail("");
    try{
      const {rows}=await request(client,"/works","POST",{feature,consent:true,data:{query:term}});
      display(rows.map((r:{name:string;unit:string;email:string})=>({name:r.unit||r.name,person:r.name,email:r.email})),"기관 구성원",false);
      if(!rows.length)fail("일치하는 구성원이 없습니다.");
    }catch{fail("기관 구성원 검색 권한과 연결을 확인해 주세요.");}
    finally{lock(false);}
  }
  const generation=works?.generation;
  const [tags,setTags]=useState<Tag[]>([]);
  const [saved,setSaved]=useState<Group[]>([]);
  const [rows,load]=useState<Row[]>([]);
  const [title,nameGroup]=useState("");
  const [query,search]=useState("");
  const [busy,lock]=useState(false);
  const [error,fail]=useState("");
  const [notice,tell]=useState("");
  const [source,choose]=useState("");
  const [reload,retry]=useState(0);
  const [editing,edit]=useState<number>();
  const [issues,showIssues]=useState(false);
  const [limit,expand]=useState(100);
  useEffect(()=>{
    let active=true;
    request(client,groups).then(list=>{if(active)setSaved(list);}).catch(()=>{if(active)fail("저장한 그룹을 불러오지 못했습니다.");});
    if(works?.canReadContacts){
      request(client,directory,"POST",{generation}).then(list=>{if(active)setTags(list);})
        .catch(()=>{if(active)fail("주소록 태그를 불러오지 못했습니다. 연결 권한을 확인하세요.");});
    }
    return ()=>{active=false;};
  },[client,generation,works?.canReadContacts,reload]);
  function display(list:Contact[],label:string,select=true){
    choose(label);search("");edit(undefined);showIssues(false);expand(100);nameGroup("");fail("");tell("");
    load(list.map(r=>({...r,checked:select&&!excluded.has(agency(r.name))})));
  }
  async function read(tag:string,label:string){
    lock(true);fail("");tell("");load([]);choose("");
    try{display(await request(client,directory,"POST",{generation,tag}),label,!!tag);}
    catch{fail("주소록을 모두 불러오지 못했습니다. 연결 권한을 확인하고 다시 선택하세요.");}
    finally{lock(false);}
  }
  function change(i:number,patch:Partial<Row>){
    load(rows.map((r,j)=>i===j?{...r,...patch}:r));tell("");
  }
  const filter=query.trim().toLowerCase();

  const selected=rows.filter(r=>r.checked&&!excluded.has(agency(r.name)));
  const pairs=new Map<string,Recipient>();
  const owners=new Map<string,Set<string>>();
  for(const r of selected){
    const name=agency(r.name),email=r.email.trim().toLowerCase();
    pairs.set(JSON.stringify([name,email]),{name,email});
    if(email)owners.set(email,new Set([...(owners.get(email)??[]),name]));
  }
  const result=[...pairs.values()];
  const missing=result.filter(r=>!r.name).length;
  const badEmail=(email:string)=>email.trim()!==""&&!/^[^\s@<>,;]+@[^\s@<>,;]+$/.test(email.trim());
  const invalid=result.some(r=>badEmail(r.email));
  const conflict=[...owners.values()].some(set=>set.size>1);
  function problem(r:Row){
    if(!agency(r.name))return "기관명 필요";
    if(badEmail(r.email))return "이메일 확인";
    if((owners.get(r.email.trim().toLowerCase())?.size??0)>1)return "주소 중복";
    return "";
  }
  const visible=rows.map((r,i)=>({...r,i})).filter(r=>editing===r.i||(
    (!issues||problem(r))&&[r.name,r.email,r.person].some(v=>v?.toLowerCase().includes(filter))));
  const ready=!!result.length&&!missing&&!invalid&&!conflict&&!busy;
  const existing=saved.find(g=>g.title===agency(title));
  async function save(remove?:Group){
    const label=remove?.title??agency(title);
    if((remove||existing)&&!confirm(label+" 그룹을 "+(remove?"삭제":"선택한 명단으로 교체")+"할까요?"))return;
    lock(true);fail("");
    try{
      setSaved(await request(client,groups,"POST",{title:label,revision:(remove??existing)?.revision,rows:remove?null:result}));
      tell(label+(remove?" 그룹을 삭제했습니다.":" 그룹을 저장했습니다."));nameGroup("");
    }catch{fail("그룹을 변경하지 못했습니다. 최신 명단을 다시 확인하세요.");}
    finally{lock(false);}
  }
  return <Modal title="주소록·수신처 그룹" close={close} variant="collection directory">
    <div className="panel-body roster-picker">
      {!source&&<>
      {!works?.available&&<div className="directory-empty">
        <b>네이버웍스 주소록 미연결</b>
        <p>기관 관리자에게 연결 설정을 문의하세요. 요청서에서 이메일을 직접 입력하거나 주소록 CSV를 가져올 수 있습니다.</p>
      </div>}
      {works?.available&&works.allowContacts===false&&<small>기관에서 네이버웍스 개인 주소록 연결을 허용하지 않았습니다.</small>}
      {!!current.length&&<button className="secondary" disabled={busy} onClick={()=>display(current,"현재 명단")}>현재 명단으로 그룹 만들기</button>}
      {!!saved.length&&<>
        <b>내 수신처 그룹</b>
        {saved.map(g=><div className="saved-group" key={g.revision}>
          <button className="collection-job" aria-label={g.title} disabled={busy} onClick={()=>display(g.rows,g.title)}>
            <strong>{g.title}</strong><small>{new Set(g.rows.map(r=>r.name)).size}곳</small>
          </button>
          <button className="collection-more" disabled={busy} aria-label={g.title+" 삭제"} onClick={()=>void save(g)}>삭제</button>
        </div>)}
      </>}
      {works?.features?.some(k=>["directory","organization"].includes(k))&&<div className="roster-actions">
        <input aria-label="네이버웍스 조직·구성원" placeholder="네이버웍스 조직·구성원" value={term} onChange={e=>setTerm(e.target.value)}/>
        {works.features.includes("directory")&&<button className="secondary" disabled={busy||!term.trim()} onClick={()=>void lookup("directory")}>기관 구성원 검색</button>}
        {works.features.includes("organization")&&<button className="secondary" disabled={busy||!term.trim()} onClick={()=>void lookup("organization")}>조직 검색</button>}
      </div>}
      {works?.available&&works.allowContacts!==false&&<>
        <b>네이버웍스 주소록</b>
        <DirectorySearch client={client} mailbox={mailbox} display={rows=>display(rows,"기관 주소록")}/>
        {!works.canReadDirectory&&<button className="secondary" disabled={mailbox.busy}
          onClick={()=>void mailbox.connect(false,true,true)}>네이버웍스 조직도·주소록 연결</button>}
        {works.canReadContacts?<div className="roster-actions">
          <select aria-label="주소록 태그" disabled={busy} value="" onChange={e=>{
            const t=tags.find(tag=>tag.id===e.target.value);
            if(t)void read(t.id,t.name);
          }}>
            <option value="" disabled>회사·개인 태그 선택</option>
            {tags.map(t=><option key={t.id} value={t.id}>{t.name} · {t.company?"회사":"개인"}</option>)}
          </select>
          <button className="secondary" disabled={busy} onClick={()=>void read("","전체 연락처")}>전체 연락처 보기</button>
        </div>:<>
          <small>메일 연결과 주소록 읽기 권한을 요청합니다. 연결만으로 메일을 보내지 않습니다.</small>
          <button className="secondary" disabled={mailbox.busy} onClick={()=>void mailbox.connect(false,true)}>
            {mailbox.busy?"연결 확인 중…":"네이버웍스 주소록 연결"}</button>
        </>}
        {mailbox.error&&<small role="alert">{mailbox.error}</small>}
      </>}
      {!saved.length&&<small>저장한 수신처 그룹이 없습니다. </small>}
      {!saved.length&&!current.length&&<small>{works?.available?"태그를 고르면 그룹 전체가 선택됩니다. 필요한 기관만 남겨 내 그룹으로 저장할 수 있습니다.":"대상 기관에 명단을 붙여 넣은 뒤 내 그룹으로 저장할 수 있습니다."}</small>}
      </>}
      {error&&<p role="alert">{error} <button className="collection-more" onClick={()=>{fail("");retry(n=>n+1);}}>다시 확인</button></p>}
      {notice&&<small role="status">{notice}</small>}
      {busy&&<small role="status">처리 중…</small>}
      {source&&<div className="directory-title"><b>{source} · {rows.length}명</b>
        <button className="collection-more" disabled={busy} onClick={()=>display([],"")}>다른 명단 선택</button></div>}
      {source&&!rows.length&&<small>이 명단에는 연락처가 없습니다.</small>}
      {!!rows.length&&<>
        <input type="search" placeholder="기관명·담당자·이메일 검색" aria-label="연락처 검색" value={query} onChange={e=>{edit(undefined);search(e.target.value);expand(100);}}/>
        <div className="roster-actions">{[true,false].map(check=><button key={String(check)} className="collection-more" onClick={()=>{
          const indices=new Set(visible.map(r=>r.i));
          load(rows.map((r,i)=>indices.has(i)?{...r,checked:check}:r));
        }}>{filter||issues?"검색 결과":"전체"} {check?"선택":"해제"}</button>)}
          {(issues||missing>0||invalid||conflict)&&<button className="collection-more" onClick={()=>{
            edit(undefined);search("");expand(100);showIssues(!issues);
          }}>{issues?"모두 보기":"확인할 항목만 보기"}</button>}
        </div>
        <ul>{visible.slice(0,limit).map(({i,name,email,checked,person})=>{
          const skip=excluded.has(agency(name));
          const issue=problem(rows[i]);
          return <li key={i} className={editing===i?"address-edit":"address-row"}>
            <label><input type="checkbox" checked={checked&&!skip} disabled={skip} onChange={e=>change(i,{checked:e.target.checked})}/>
              <span><b>{name||"소속 미상"}</b>{person&&<small>{person}</small>}{skip&&" · 대화에서 제외"}</span></label>
            {editing===i?<>
              <input aria-label={"기관명 "+(i+1)} placeholder="기관명 입력" value={name} onChange={e=>change(i,{name:e.target.value})}/>
              <input aria-label={"이메일 "+(i+1)} placeholder="이메일 없음" value={email} onChange={e=>change(i,{email:e.target.value})}/>
              <button className="collection-more" onClick={()=>edit(undefined)}>완료</button>
            </>:<>
              <span>{email||"이메일 없음"}</span>
              <button className="collection-more" aria-label={(name||person||i+1)+" 수정"} onClick={()=>edit(i)}>{issue||"수정"}</button>
            </>}
          </li>;
        })}{visible.length>limit&&<li><button className="collection-more" onClick={()=>expand(limit+100)}>더 보기 · {limit}/{visible.length}명</button></li>}</ul>
        <details><summary>선택한 명단을 내 그룹으로 저장</summary>
          <input aria-label="그룹 이름" placeholder="예: 시군 교육 담당자" value={title} onChange={e=>nameGroup(e.target.value)}/>
          <button className="secondary" disabled={!ready||!agency(title)} onClick={()=>void save()}>{existing?"그룹 교체":"그룹 저장"}</button>
          <small>저장한 주소는 네이버웍스에서 변경해도 자동으로 바뀌지 않습니다.</small>
        </details>

      </>}
    </div>
    {!!rows.length&&<footer>
      <div>
        <strong>선택 {new Set(result.map(r=>r.name).filter(Boolean)).size}곳 · 이메일 {owners.size}개</strong>
        {missing>0&&<small role="alert">기관명이 없는 {missing}건을 입력하거나 선택 해제하세요.</small>}
        {invalid&&<small role="alert">이메일 형식을 확인하세요.</small>}
        {conflict&&<small role="alert">같은 이메일이 여러 기관에 있습니다. 해당 주소를 수정하거나 제외하세요.</small>}
        {result.some(r=>!r.email)&&<small>이메일이 없는 기관은 링크를 직접 전달하세요.</small>}
        <small>기존 명단에 추가합니다. 메일은 따로 발송하세요.</small>
      </div>
      <button className="primary" disabled={!ready} onClick={()=>apply(result)}>선택한 명단 가져오기</button>
    </footer>}
  </Modal>;
}
