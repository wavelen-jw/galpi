import { useEffect, useRef, useState } from "react";
import { SERVICE_NAME } from "./serviceName";
import { Brand, Icon, Modal } from "./ui";
import board from "./collection-example/board.png";
import interim from "./collection-example/interim.png";
import updated from "./collection-example/updated.png";
import "./landing.css";

// A public, self-contained example. No workspace, model or editor session is opened.
const features = [
  {
    title: "AI 보고서 작성",
    text: "업무자료와 회의 내용을 바탕으로 공공보고서 형식에 맞춰 초안을 씁니다.",
    request: "회의 자료를 토대로 공공도서관 야간 개방 추진계획을 작성해 줘.",
    detail: "AI가 회의에서 정한 운영 시간과 대상 도서관, 시범 운영 기간을 찾아 초안을 작성합니다.",
  },
  {
    title: "선택 영역 수정",
    text: "선택한 문단만 AI로 다듬고, 원문과 수정안을 비교한 뒤 반영합니다.",
    request: "운영 요일과 시간은 그대로 두고, 이 문장만 간결하게 다듬어 줘.",
    detail: "온편집에서 선택한 문장의 수정안을 확인합니다. 적용을 누르기 전까지 원문은 그대로 유지됩니다.",
  },
  {
    title: "한글 문서 공동편집",
    text: "동료의 검토 의견과 부서별 자료를 한 문서에 반영하고 HWPX로 저장합니다.",
    request: "3월에 저희 팀이 야간 출입구와 비상등을 점검합니다. 일정에 추가해 주세요.",
    detail: "시범 운영 기간은 유지하고 시설팀의 점검 일정을 추가했습니다. 온편집에서 최종 확인 후 HWPX로 저장합니다.",
  },
];

function FeatureIcon({index}:{index:number}) {
  return <svg width="28" height="28" viewBox="0 0 28 28" fill="none" stroke="currentColor"
    strokeWidth="1.85" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    {index===0 ? <>
      <path d="M13 3H6a2 2 0 0 0-2 2v18a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-9M9 12h4m-4 5h8m-8 4h5"/>
      <path d="M20 2c.8 4 2 5.2 6 6-4 .8-5.2 2-6 6-.8-4-2-5.2-6-6 4-.8 5.2-2 6-6Z" fill="currentColor" strokeWidth=".8"/>
    </> : index===1 ? <>
      <path d="M14 4H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-8"/>
      <path d="m11 14 10-10a2.45 2.45 0 0 1 3.5 3.5l-10 10-5 1.5ZM19 6l3.5 3.5"/>
    </> : <>
      <circle cx="10.5" cy="9" r="4.5"/><path d="M2.5 23v-1.2c0-3.2 3.5-5.4 8-5.4s8 2.2 8 5.4V23M19 5a4.4 4.4 0 0 1 0 8.5m2 3.4c3 .8 4.5 2.6 4.5 5V23"/>
    </>}
  </svg>;
}

function Spark() {
  return <svg viewBox="0 0 28 28" width="24" height="24" aria-hidden="true" fill="currentColor">
    <path d="M11 4c1.6 8.1 2.9 9.5 11 11-8.1 1.6-9.4 2.9-11 11C9.4 17.9 8.1 16.6 0 15 8.1 13.5 9.4 12.1 11 4Z"/>
    <path d="M22 0q.8 5 6 6-5.2.8-6 6-.8-5.2-6-6 5-.9 6-6Z"/>
  </svg>;
}

function Flow() {
  return <svg className="intro-flow" viewBox="0 0 1440 660" preserveAspectRatio="none" aria-hidden="true">
    <defs>
      <linearGradient id="flow-light" x1="0" x2="1" y1="0" y2="0">
        <stop stopColor="#98baff"/><stop offset=".38" stopColor="#bbb1ff"/><stop offset="1" stopColor="#8b76ff"/>
      </linearGradient>
      <linearGradient id="flow-tint" x2="0" y2="1">
        <stop stopColor="#b4b9ff" stopOpacity=".64"/><stop offset="1" stopColor="#e9efff" stopOpacity="0"/>
      </linearGradient>
    </defs>
    <path fill="url(#flow-tint)" d="M0 477C395 800 931 613 1440 131V660H0Z"/>
    <g fill="none" stroke="url(#flow-light)" strokeWidth=".9">
      {Array.from({length:42},(_,i)=><path key={i} opacity={.62-i*.009}
        d={`M0 ${453+i*6.4}C355 ${830-i*6.5} 1020 ${675-i*6.2} 1440 ${116+i*10}`}/>)}
    </g>
    <g fill="none" stroke="white" strokeWidth="1.15" opacity=".82">
      {Array.from({length:28},(_,i)=><path key={i}
        d={`M0 ${512+i*7}C470 ${925-i*9} 924 ${150+i*13} 1440 ${546+i*6}`}/>)}
    </g>
  </svg>;
}

function Marker({name,tone}:{name:string;tone:string}) {
  return <span className={"report-marker "+tone}>
    <svg viewBox="0 0 24 26" width="24" height="26" fill="currentColor">
      <path d="M3 1.5 22 15a1 1 0 0 1-.5 1.8l-9 1.2-5.3 6.3a1 1 0 0 1-1.7-.6L1.4 2.5A1 1 0 0 1 3 1.5Z"
        stroke="white" strokeWidth="1.5" strokeLinejoin="round"/>
    </svg>
    <span>{name}</span>
  </span>;
}

const title="공공도서관 야간 개방 추진계획";
const before="평일 오후 6시인 폐관 시각을 오후 9시로 연장";
const change="평일 폐관 시각 18시에서 21시로 연장";
const reason="직장인과 학생의 평일 저녁 도서관 이용 기회 확대";
const scope="시립도서관 3곳에서 시범 운영 후 단계적 확대";

const scenes = ["draft", "edit", "review"] as const;

function ReportArt({paused,toggle}:{paused:boolean;toggle:()=>void}) {
  const [index,setIndex]=useState(0);
  const scene=scenes[index];
  const label=paused?"예시 재생":"예시 일시정지";
  return <div className="report-art" data-scene={scene} role="group" aria-label="기획보고서 작성 예시">
    <div className="report-sheet">
      <div className="report-file">
        <span><Icon name="file" size={19}/>기획보고서.hwpx</span>
        <div className="report-people" aria-hidden="true"><span>김</span><span>이</span><span>박</span></div>
        <button type="button" className="report-toggle" onClick={toggle} title={label} aria-label={label}>
          <svg width="16" height="16" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true">
            {paused ? <path d="M4 2v12l10-6z"/> : <path d="M4 3h3v10H4zm5 0h3v10H9z"/>}
          </svg>
        </button>
        {/* The progress animation is the only clock. Pausing it also holds the scene. */}
        <div className="report-track" aria-hidden="true">
          {scenes.map((name,i)=><span key={name} className={i<index?"done":""}>
            {name===scene && <i onAnimationEnd={()=>setIndex((index+1)%scenes.length)}/>}
          </span>)}
        </div>
      </div>
      <div className="report-body" aria-hidden="true">
        <div className="report-title">{title}</div>
        <strong>추진 배경</strong>
        <p>{reason}</p>
        <strong>주요 추진 내용</strong>
        <p><span className="report-revision">
          {scene!=="review" && <span>{before}</span>}
          {scene!=="draft" && <mark>{change}</mark>}
        </span></p>
        <p>{scope}</p>
        <strong>추진 일정</strong>
        <div className="report-table">
          <b>단계</b><b>기간</b><b>주요 내용</b>
          {scene==="review" && <><span>준비</span><span>3월</span><span>출입구·비상등 점검</span></>}
          <span>시범 운영</span><span>4~6월</span><span>야간 개방 및 이용 조사</span>
        </div>
      </div>
      <div aria-hidden="true">
        <Marker name="김주무관" tone="mint"/>
        <Marker name="이팀장" tone="purple"/>
      </div>
    </div>
    <div className="report-suggestion" key={scene} aria-hidden="true">
      {scene==="draft" && <>
        <div><Spark/>AI 초안 작성</div>
        회의 내용을 기획보고서로 정리해 줘.
        <span className="report-source"><Icon name="clip" size={15}/>도서관 야간 개방 회의록.hwpx</span>
      </>}
      {scene==="edit" && <>
        <div><Spark/>AI 수정 제안</div>
        <del>{before}</del>
        <span className="report-replacement">{change}</span>
      </>}
      {scene==="review" && <>
        <div><Icon name="chat"/>시설팀 검토 의견</div>
        3월에 야간 출입구와 비상등을 점검합니다.<br/>추진 일정에 추가해 주세요.
      </>}
    </div>
  </div>;
}

function Example({step,select,close}:{step:number;select:(step:number)=>void;close:()=>void}) {
  const feature=features[step];
  return <Modal title="공공보고서 활용 예시" variant="intro-example" close={close}>
    <div className="panel-body">
      <div className="example-steps" role="group" aria-label="활용 단계">
        {["초안 작성","부분 수정","공동편집"].map((label,i)=><button key={label} aria-pressed={i===step}
          onClick={()=>select(i)}>{i+1}. {label}</button>)}
      </div>
      <div aria-live="polite" className="example-content">
        <div key={step}>
          <p className={"example-request"+(step===2?" from-colleague":"")}>
            {step===2 && <b>시설팀 검토 의견</b>}{feature.request}
          </p>
          <div className="example-paper">
            <h3>{title}</h3>
            <b>□ 추진 배경</b>
            <p>○ {reason}</p>
            <b>□ 주요 추진 내용</b>
            <p>{step<2 && <span className={step===1?"example-old":""}>○ {before}</span>}
              {step>0 && <span className={step===1?"example-new":""}>○ {change}</span>}
              <span>○ {scope}</span>
            </p>
            <b>□ 추진 일정</b>
            <p>{step===2 && <span className="example-new">○ 3월 시설팀 주관 야간 출입구 및 비상등 점검</span>}
              <span>○ 4~6월 야간 개방 및 이용자 만족도 조사</span></p>
          </div>
          <p>{feature.detail}</p>
        </div>
      </div>
      {step<2 ? <button className="intro-action" onClick={()=>select(step+1)}>다음 단계<Icon name="arrow"/></button>
        : <a className="intro-action" href="#login">시작하기<Icon name="arrow"/></a>}
    </div>
  </Modal>;
}

// Screens from one synthetic training survey, with no live mailbox or workspace access.
const collectionSteps = [
  {
    title:"제출 현황", image:board,
    detail:"47곳 중 30곳이 제출했습니다. 미제출 15곳과 작성 중인 2곳을 한눈에 확인하세요.",
    alt:"자료 취합 현황판에서 30/47 기관 반영과 미반영·보완 17곳을 표시한 화면",
  },
  {
    title:"중간보고", image:interim,
    detail:"30곳에서 1,035명이 교육을 받았습니다. 한 쪽 보고서에는 대체 인력을 요청한 14곳의 사정도 담겼습니다.",
    alt:"온편집에서 연 한 쪽 중간보고서. 지원 수요에 응답한 29곳 중 14곳이 대체 인력을 요청했습니다.",
  },
  {
    title:"정정 반영", image:updated,
    detail:"17곳이 더 제출하고 2곳이 정정해 총 2,031명이 됐습니다. 직전 확정본보다 996명 늘어난 이유도 보고서에 담겼습니다.",
    alt:"온편집에서 연 47곳의 종합보고서. 추가 제출로 986명, 정정으로 10명 증가했습니다.",
  },
];

function CollectionExample() {
  const [index,select]=useState(0);
  const [view,setView]=useState<"preview"|"fit"|"zoom">("preview");
  const {title,image,detail,alt}=collectionSteps[index];
  return <section className="intro-collection" id="collection-example" aria-labelledby="collection-heading" tabIndex={-1}>
    <div className="intro-wrap">
      <div>
        <strong>자료 취합</strong>
        <h2 id="collection-heading">갑자기 중간보고를{" "}<br/>요청받았다면?</h2>
        <p>한글 서식 하나로 메일 회신과 공동편집 제출본을 모으세요. AI 작성을 켜면 새 자료가 들어올 때마다 한 쪽 보고서 초안도 갱신됩니다.</p>
        <div className="example-steps" role="group" aria-label="자료 취합 예시">
          {collectionSteps.map((item,i)=><button key={item.title} aria-pressed={i===index}
            onClick={()=>select(i)}>{item.title}</button>)}
        </div>
        <p aria-live="polite">{detail}</p>
      </div>
      <figure>
        <button className="collection-preview" onClick={()=>setView("fit")} aria-label={title+" 화면 크게 보기"}
          aria-haspopup="dialog">
          <span className={image===board?"board-view":"report-view"}>
            <img key={image} src={image} loading="lazy" alt={alt}/>
          </span>
          <span className="intro-enlarge"><Icon name="expand" size={16}/>크게 보기</span>
        </button>
        <figcaption>가상 기관 47곳의 교육 실적 취합 예시</figcaption>
      </figure>
    </div>
    <a className="collection-start" href="#login">로그인하고 시작하기<Icon name="arrow" size={18}/></a>
    {view!=="preview" && <Modal title={title+" · 자료 취합 예시"} variant="intro-screen" close={()=>setView("preview")}>
      <button className="intro-zoom" onClick={()=>setView(view==="fit"?"zoom":"fit")}>
        <Icon name="expand" size={16}/>{view==="fit"?"화면 확대":"너비에 맞추기"}
      </button>
      <div className="panel-body" data-view={view}><img src={image} alt={alt}/></div>
    </Modal>}
  </section>;
}

export function LandingPage({institution}:{institution?:boolean}) {
  const [step,setStep]=useState<number|null>(null);
  const [paused,setPaused]=useState(false);
  const [visible,setVisible]=useState(!document.hidden);
  const hero=useRef<HTMLElement>(null);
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
  return <div className="intro-page">
    <header className="intro-nav" id="home">
      <div className="intro-wrap">
        <a className="wordmark" href="#home"><Brand size={34}/>{SERVICE_NAME}</a>
        <div className="intro-access">
          <a href="#login">{institution?"기관 로그인":"로그인"}</a>
          {!institution && <a className="intro-register" href="#signup">회원가입</a>}
        </div>
      </div>
    </header>
    <main>
      <section ref={hero} className="intro-hero" aria-labelledby="intro-heading"
        data-paused={paused || !visible || step!==null}>
        <Flow/>
        <div className="intro-wrap">
          <div className="intro-copy">
            <a className="intro-highlight" href="#collection-example">
              <b>자료 취합</b>회신부터 한 쪽 보고서까지<Icon name="right" size={16}/>
            </a>
            <h1 id="intro-heading">공공보고서 작성부터<br/><span>공동편집까지</span></h1>
            <p>AI가 초안을 쓰고, 원하는 부분만 다듬어 드립니다.{" "}<br/>
              동료와 함께 한글 문서로 완성하세요.</p>
            <div className="intro-actions">
              <a className="intro-action" href="#login">시작하기<Icon name="arrow" size={21}/></a>
              <button onClick={()=>setStep(0)}>
                <svg aria-hidden="true" width="19" height="19" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.6">
                  <circle cx="10" cy="10" r="8.8"/><path d="m8.5 6.8 4.7 3.2-4.7 3.2Z" strokeLinejoin="round" fill="currentColor"/>
                </svg>활용 예시 보기
              </button>
            </div>
          </div>
          <ReportArt paused={paused} toggle={()=>setPaused(value=>!value)}/>
        </div>
      </section>
      <section id="features" className="intro-features intro-wrap" aria-label="주요 기능">
        {features.map(({title,text},index)=><button key={title} onClick={()=>setStep(index)}>
          <span className="intro-symbol"><FeatureIcon index={index}/></span>
          <span><strong>{title}<Icon name="right" size={19}/></strong>{text}</span>
        </button>)}
      </section>
      <CollectionExample/>
    </main>
    <footer className="intro-foot">
      <div className="intro-wrap">
        <span><Brand size={22}/>{SERVICE_NAME}</span>
        <a href="/about/">서비스 소개</a>
        <a href="/about/#terms">서비스 이용약관</a>
        <a href="/about/#privacy">개인정보 처리방침</a>
        <a href="/about/#architecture">기술 문서</a>
      </div>
    </footer>
    {step!==null && <Example step={step} select={setStep} close={()=>setStep(null)}/>}
  </div>;
}
