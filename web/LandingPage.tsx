import { useEffect, useRef, useState } from "react";
import { PageFlow } from "./PageFlow";
import { ServiceWordmark, Icon, Modal } from "./ui";
import governmentLab from "./ai-government-lab.png";
import "./landing.css";

import coauthor from "./stories/coauthor.png";
import forms from "./stories/forms.png";
import collection from "./stories/collection.png";

// Captured from isolated sessions with synthetic accounts and documents.
const stories = [
  {
    id:"coauthor", label:"공동편집", icon:"collaborate", time:"오후 1시 40분", event:"2시 개방 준비 회의",
    team:"도서관운영과", title:"공공도서관 야간 개방 계획", status:"회의 초안",
    notice:["시설팀 이주무관","어느 파일에 점검 일정을 넣을까요?"],
    image:coauthor, alt:"운영팀이 입력한 오후 9시 폐관 시각과 시설팀이 작성 중인 3월 25일 점검 일정",
    steps:[
      {heading:["회의 20분 전,","최종본이 세 개다."],copy:"운영팀은 개방 시간을, 시설팀은 점검 일정을 고쳤습니다. 회의에 올릴 파일은 어느 쪽일까요?",action:"공동편집 화면 보기"},
      {heading:["두 팀이 함께 쓴","하나의 최종본."],copy:"운영팀이 폐관 시각을 오후 9시로 바꾼 문서에 시설팀이 점검 일정을 적습니다. 동료가 어디를 고치는지도 바로 보입니다.",action:"다음 예시 · 서식 채우기"},
    ],
  },
  {
    id:"forms", label:"서식 채우기", icon:"fillForm", time:"오전 10시 30분", event:"오전 중 성과 제출",
    team:"교육지원과", title:"교육사업 성과 제출 요청", status:"서식 5종",
    notice:["평가 담당자","저희 부서 서식으로 제출해 주세요."],
    image:forms, alt:"사업명과 예산 등 7개 항목을 입력하고 한글 문서에 반영된 위치를 확인하는 화면",
    steps:[
      {heading:["사업은 하나,","제출할 곳은 다섯."],copy:"같은 사업의 성과를 다섯 곳에서 요청했습니다. 서식은 제각각인데, 같은 내용을 다섯 번 옮겨 적어야 할까요?",action:"서식 채우기 화면 보기"},
      {heading:["같은 사업 실적을","서식에 맞춰 쏙."],copy:"제출처별 서식을 열고 사업명과 예산을 어디에 넣을지 확인하세요. 원본은 그대로 두고 제출용 사본을 각각 저장합니다.",action:"다음 예시 · 문서 취합"},
    ],
  },
  {
    id:"collection", label:"문서 취합", icon:"collectFiles", time:"오후 4시 50분", event:"5시 제출 마감",
    team:"교육지원과", title:"상반기 교육사업 계획 취합", status:"회신 확인",
    notice:["교육지원과 김주무관","아직 안 낸 곳에만 연락해 주세요."],
    image:collection, alt:"상반기 교육사업 계획을 요청한 세 기관 중 두 곳의 제출과 한 곳의 미제출을 확인하는 화면",
    steps:[
      {heading:["마감 10분 전,","어디가 빠졌지?"],copy:"세 기관에 요청한 교육사업 계획서가 하나씩 도착합니다. 아직 회신하지 않은 곳만 빠르게 확인할 수 있을까요?",action:"문서 취합 화면 보기"},
      {heading:["세 곳 중 두 곳 제출,","한 곳만 확인하면 끝."],copy:"온누리시만 아직 제출하지 않았습니다. 새봄시와 한빛시가 보낸 두 문서는 한글 파일 하나로 모을 수 있습니다.",action:"처음부터 다시 보기"},
    ],
  },
] as const;

function StoryPaper({scene}:{scene:typeof stories[number]["id"]}) {
  if (scene==="coauthor") return <>
    <strong>평일 개방 시간</strong><p>오전 9시부터 오후 6시까지</p>
    <strong>사전 시설 점검</strong><p>일정 협의 중</p>
    <strong>시범 운영</strong><p>4월부터 6월까지 시립도서관 3곳</p>
  </>;
  if (scene==="forms") return <>
    {["기획과","예산과","평가팀","교육원","정책실"].map((team,i)=>
      <div key={team} className="story-file"><Icon name="file"/>{team}<b>{["추진 실적","예산 집행 내역","성과 지표","교육 운영 결과","주요 성과 요약"][i]}.hwpx</b></div>)}
  </>;
  return <>
    <strong>회신 요청 기관</strong>
    {["새봄시","한빛시","온누리시"].map(city=>
      <div key={city} className="story-file"><Icon name="file"/>{city}<b>교육사업 계획.hwpx</b></div>)}
  </>;
}

function WorkStories() {
  const [index,setIndex]=useState(0);
  const [step,setStep]=useState(0);
  const [paused,setPaused]=useState(false);
  const [visible,setVisible]=useState(!document.hidden);
  const hero=useRef<HTMLElement>(null);
  const story=stories[index];
  const [zoom,setZoom]=useState(false);
  const {status,notice}=story;
  const {heading,copy,action}=story.steps[step];
  const scene=story.id;
  const pauseLabel=paused?"예시 재생":"예시 일시정지";
  useEffect(()=>{
    let inView=true;
    const sync=()=>setVisible(inView && !document.hidden);
    const observer=new IntersectionObserver(([entry])=>{
      inView=entry.isIntersecting;
      sync();
    });
    observer.observe(hero.current!);
    document.addEventListener("visibilitychange",sync);
    return ()=>{
      observer.disconnect();
      document.removeEventListener("visibilitychange",sync);
    };
  },[]);

  function select(next:number) {
    setIndex(next);
    setStep(0);
  }
  function advance() {
    if (step===story.steps.length-1) select((index+1)%stories.length);
    else setStep(step+1);
  }
  function interact() {
    setPaused(true);
    advance();
  }
  return <section ref={hero} className="intro-hero" id="features" aria-labelledby="intro-heading"
    data-scene={scene} data-step={step} data-paused={paused || !visible}>
    <div className="story-stage intro-wrap">
      <div className="story-copy">
        <div className="story-time"><span>가상 업무 체험</span><Icon name="clock" size={17}/>{story.time}<i/>{story.event}</div>
        <div aria-live={paused?"polite":"off"} aria-atomic="true">
          <h1 id="intro-heading" key={heading[0]}>{heading[0]}{" "}<em>{heading[1]}</em></h1>
          <p>{copy}</p>
        </div>
        <div className="intro-actions">
          <button className="intro-action" onClick={interact}>{action}
            <Icon name={scene==="collection" && step===1?"refresh":"arrow"} size={20}/>
          </button>
          <a href="#login">로그인하고 시작</a>
        </div>
        <small className="intro-eligibility">소속 기관이 승인한 공무원 전용</small>
      </div>
      <div className="story-art">
        <PageFlow paused={!visible || paused}/>
        {step===0 ? <>
          <div className="story-paper" key={scene}>
            <div className="story-meta">{story.team}<span>{status}</span></div>
            <h2>{story.title}</h2>
            <StoryPaper scene={scene}/>
          </div>
          <button className="story-notice" onClick={interact} aria-label={notice.join(". ")+" · "+action}>
            <span className="story-icon"><Icon name={story.icon} size={26}/></span>
            <span><b>{notice[0]}</b>{notice[1]}</span><i/>
          </button>
        </> : <button className="story-screen" onClick={()=>{setPaused(true);setZoom(true)}} aria-haspopup="dialog">
          <img src={story.image} alt={story.alt}/>
          <span>{story.label} 화면 크게 보기 <Icon name="expand" size={16}/></span>
        </button>}
        {zoom && <Modal title={story.label+" 화면 예시"} variant="story-zoom" close={()=>setZoom(false)}>
          <div className="panel-body"><img src={story.image} alt={story.alt}/></div>
        </Modal>}
      </div>
    </div>
    <div className="story-controls intro-wrap">
      <span>가상 업무 체험</span>
      <div className="intro-features" role="group" aria-label="가상 업무 체험">
        {stories.map(({id,label,icon},i)=>
          <button key={id} aria-pressed={i===index} onClick={()=>{select(i); setPaused(true);}}>
            <Icon name={icon} size={19}/>{label}
            <span className="story-track" aria-hidden="true">
              {index===i && <i key={step} onAnimationEnd={()=>{if(!paused && visible) advance()}}/>}
            </span>
          </button>)}
      </div>
      <button className="story-toggle" onClick={()=>setPaused(!paused)} title={pauseLabel} aria-label={pauseLabel}>
        <svg width="15" height="15" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true">
          {paused ? <path d="M4 2v12l10-6z"/> : <path d="M4 3h3v10H4zm5 0h3v10H9z"/>}
        </svg>
      </button>
    </div>
  </section>;
}

export function LandingPage({institution}:{institution?:boolean}) {
  return <div className="intro-page">
    <header className="intro-nav" id="home">
      <div className="intro-wrap">
        <div className="intro-brand">
          <a className="wordmark" href="#home"><ServiceWordmark size={34}/></a>
          <span className="lab-cross" aria-hidden="true">×</span>
          <img className="lab-wordmark" src={governmentLab} alt="AI정부실험실 시범 서비스" width="104" height="24"/>
        </div>
        <div className="intro-access">
          <a href="#login">{institution?"기관 로그인":"로그인"}</a>
          {!institution && <a className="intro-register" href="#signup">회원가입</a>}
        </div>
      </div>
    </header>
    <main>
      <WorkStories/>
    </main>
    <footer className="intro-foot">
      <div className="intro-wrap">
        <span><ServiceWordmark size={22}/></span>
        <a href="/about/">서비스 소개</a>
        <a href="/about/#product">제품 정보 및 오픈소스</a>
        <a href="/about/#terms">서비스 이용약관</a>
        <a href="/about/#privacy">개인정보 처리방침</a>
      </div>
    </footer>
  </div>;
}
