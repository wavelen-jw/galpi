import {host} from "./member";
import {useEffect,useRef,useState} from "react";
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
  const project=item.name.split("] ").pop()??item.name;
  const subject=subjects.find(s=>project.startsWith(s))??project;
  const detail="가상교육과는 9월부터 11월까지 "+subject+" 관련 주민 의견을 모으고, 매주 토요일 운영 결과를 점검합니다.";
  const data:Inputs={
    제목:title,사업명:subject,과제:subject,업무명:subject,행사명:subject,교육명:subject,담당자:"가상 담당자",
    주관부처:"가상교육과",주관부서:"가상교육과",담당부서:"가상교육과",협조기관:"가상지원센터",협조부서:"가상지원과",
    기관:"가상시",신청기관:"가상시",신청인:"가상 신청인",작성자:"가상 담당자",참여기관:"가상지원센터",
    기간:"9월~11월",사업기간:"9월~11월",일정:"9월 첫째 주",신청기간:"8월 중",일시:"9월 3일 오전 10시",
    총예산:"300만 원",소요예산:"300만 원",집행액:"100만 원",소요액:"200만 원",지원금:"30만 원",
    장소:"가상시 시민회관",인원:"30명",참여인원:"30명",목표:"40명",실적:"30명",달성률:"75%",지표명:"참여 인원",
    품목:"안내 책자",수량:"100부",단가:"1만 원",금액:"100만 원",작성일:"9월 1일",
    기존:"월 1회",변경:"월 2회",개선전:"방문 접수",개선후:"온라인 접수 병행",결과:"양호",항목:subject,
    신청방법:"방문 또는 온라인",지원규모:"10개 기관",사업규모:"3개 권역",진행사항:"담당자 협의 중",
    교육과정:"그림책 함께 읽기",신청분야:"기초 디지털 활용",추진목표:"취약 구간 순찰",성과지표:"전년 대비 사용량",
    자료명:"가상시 공공시설 현황",추진과제:subject,교육내용:subject+" 실습",신청내용:subject+" 참여",
    지원대상:"관내 10개 기관",지원내용:"안내 자료와 실습 교구",문제점:"접수 시간 부족",개선방안:"야간 접수 병행",
    현행:"방문 접수",신청사유:"지역 주민 수요 반영",사유:"신청자 증가",요청사항:"담당자 지정 및 현황 회신"
  };
  const fields=names.filter(k=>k!=="비우기");
  return Object.fromEntries(fields.map((k,i)=>[k,item.variant===2&&i===fields.length-1?
    Array.from({length:20},(_,j)=>(j+1)+". "+detail).join("\n"):data[k.replace(/ \d+행$/,"")]??detail]));
}
export function Examples({open,busy}:{open:(item:Example)=>void;busy:boolean}){
  const [q,search]=useState(""),[type,filter]=useState(""),[index,pick]=useState(0);
  const found=records.filter(r=>(!type||r.category===type)&&[r.id,r.subject,r.category].join(" ").toLowerCase().includes(q.trim().toLowerCase()));
  const item=found.find(r=>r.index===index)??found[0];
  const section=useRef<HTMLDetailsElement>(null);
  useEffect(()=>{if(host.cases)section.current?.scrollIntoView({block:"start"});},[]);
  return <details ref={section} className="case-library" open={host.cases}><summary>업무 사례 {records.length}종으로 연습하기</summary>
    <p>업무별 12가지 서식에 가상 담당자와 예시를 채웁니다. 예산 검토·점검 결과 등은 행을 추가해 볼 수 있습니다. 원본과 적용본을 비교하고 항목을 바꿔 보세요.</p>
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
