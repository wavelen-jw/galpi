import {host} from "./member";
import {useState} from "react";
import type {Inputs} from "./entry";

// Non-identifying catalogue keys only. Never ship a ministry file, name or contact.
const codes="N02 N03 N04 N06 N07 N08 N09 N11 N12 N14 N15 N16 N17 N18 N19 N22 N23 N24 N25 N26 N27 N28 N29 N30 N31 N32 N33 N34 N35 N36 N37 N38 N39 N40 N41 N42 N43 N45 N47 N48 N49 N50 X001 X002 X003 X004 X005 X006 X007 X008 X009 X010 X011 X012 X013 X014 X015 X016 X017 X018 X019 X020 X021 X022 X023 X024 X025 X026 X027 X028 X029 X030 X031 X032 X033 X034 X035 X036 X037 X038 X039 X040 X041 X042 X043 X044 X045 X046 X047 X048 X049 X050 X051 X052 X053 X054 X055 X056 X057 X058 X059 X060 X061 X062 X063 X064 X065 X066 X067 X068 X069 X070 X071 X072 X073 X074 X075 X076 X077 X078 X079 X080 X081 X082 X083 X084 X085 X086 X087 X088 X089 X090 X091 X092 X093 X094 X095 X096 X097 X098 X099 X100".split(" ");
const subjects=["독서 교실","청년 상담","하천 정비","안전 점검","공원 조성","주민 설명회","디지털 교육","산불 예방","농촌 지원","돌봄 교실","에너지 절약","공공데이터 개방"];
const types=["시행 계획","수요 조사","참여 신청","추진 현황","협조 요청","점검 결과","예산 검토","변경 신청","운영 보고","기관 의견","지원 계획","후속 조치"];
const records=codes.map((id,i)=>({id,subject:subjects[i%12],category:types[Math.floor(i/12)],index:i}));
const variants=["짧은 원고","긴 제목","긴 본문"];
export type Example={name:string;variant:number};
export function sampleInputs(item:Example,names:string[]):Inputs {
  const title=item.name+(item.variant===1?" · 지역 주민과 관계 부서가 함께 추진하는 연간 사업 추진 방안과 세부 운영 일정 안내":"");
  const detail="가상교육과는 9월부터 11월까지 주민 의견을 모으고, 매주 토요일 운영 결과를 점검합니다.";
  const data:Inputs={제목:title,사업명:title,주관부처:"가상교육과",협조기관:"가상지원센터",담당자:"가상 담당자",기간:"9월~11월",소요예산:"300만 원"};
  return Object.fromEntries(names.map(k=>[k,data[k]??Array(item.variant===2?15:1).fill(detail).join("\n")]));
}
export function Examples({open,busy}:{open:(item:Example)=>void;busy:boolean}){
  const [q,search]=useState(""),[type,filter]=useState(""),[index,pick]=useState(0);
  const found=records.filter(r=>(!type||r.category===type)&&[r.id,r.subject,r.category].join(" ").toLowerCase().includes(q.trim().toLowerCase()));
  const item=found.find(r=>r.index===index)??found[0];
  return <details className="case-library" open={host.cases}><summary>업무 사례 {records.length}종으로 연습하기</summary>
    <p>검사 번호별로 만든 가상 자료입니다. 예시 담당자와 내용을 자동으로 채웁니다. 원본과 적용본을 비교하고 항목을 바꿔 보세요.</p>
    <div className="actions"><input type="search" placeholder="번호 또는 업무 검색" aria-label="사례 검색" value={q} onChange={e=>search(e.target.value)}/>
    <select aria-label="사례 구분" value={type} onChange={e=>filter(e.target.value)}><option value="">전체 업무</option>{types.map(t=><option key={t}>{t}</option>)}</select>
    <button className="secondary" onClick={()=>{search("");filter("");pick(0);}}>추천 사례</button>
    <small>{found.length}종</small></div>
    {item?<><select size={5} aria-label="사례 선택" value={item.index} onChange={e=>pick(Number(e.target.value))}>{found.map(r=>
      <option value={r.index} key={r.id}>{r.id} · {r.subject} {r.category}</option>)}</select>
    <div className="actions">{variants.map((text,variant)=><button key={text} className="secondary" disabled={busy}
      onClick={()=>open({name:"[가상 "+item.id+"] "+item.subject+" "+item.category,variant})}>{text} 시험</button>)}</div></>:<p>검색 조건에 맞는 사례가 없습니다.</p>}
  </details>;
}
