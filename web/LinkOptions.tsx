import {useState} from "react";

export type LinkPolicy={role:"edit"|"view";days:number;until?:number;members:boolean;download:boolean};
export const defaults:LinkPolicy={role:"edit",days:7,members:false,download:true};
export function expiryText(until?:number){
  return until?new Date(until*1000).toLocaleString("ko-KR",{timeZone:"Asia/Seoul",month:"long",day:"numeric",hour:"2-digit",minute:"2-digit",hour12:false})+"까지":"공동편집 종료까지";
}
export function Period({value,onChange}:{value:LinkPolicy;onChange:(p:LinkPolicy)=>void}){
  const [date,setDate]=useState("");
  const day=(n:number)=>new Date(Date.now()+9*3600000+86400000*n).toISOString().slice(0,10);
  const until=(s:string)=>s?Date.parse(s+"T23:59:59+09:00")/1000:0;
  return <><label>유효기간<select value={value.until!==undefined?"date":value.days}
    onChange={e=>onChange({...value,days:e.target.value==="date"?7:Number(e.target.value),until:e.target.value==="date"?until(date):undefined})}>
    <option value="7">7일</option><option value="30">30일</option><option value="90">90일</option>
    <option value="0">공동편집 종료까지</option><option value="date">날짜 지정</option>
  </select></label>
  {value.until!==undefined&&<label>만료일 (한국시간 기준)<input type="date" required min={day(0)} max={day(365)} value={date}
    onChange={e=>{setDate(e.target.value);onChange({...value,until:until(e.target.value)});}}/></label>}</>;
}
export function LinkOptions({value,onChange,role=true}:{value:LinkPolicy;onChange:(p:LinkPolicy)=>void;role?:boolean}){
  return <div className="link-policy">
    <label>참여 대상<select value={value.members?"member":"all"} onChange={e=>onChange({...value,members:e.target.value==="member"})}>
      <option value="all">링크가 있는 모든 사람</option><option value="member">로그인한 회원만</option>
    </select></label>
    {role&&<label>참여 권한<select value={value.role} onChange={e=>onChange({...value,role:e.target.value==="view"?"view":"edit"})}>
      <option value="edit">편집 가능</option><option value="view">열람만</option></select></label>}
    <Period value={value} onChange={onChange}/>
    {!value.members&&<label className="with-password"><input type="checkbox" checked={value.download} onChange={e=>onChange({...value,download:e.target.checked})}/>게스트 파일 다운로드 허용</label>}
  </div>;
}
