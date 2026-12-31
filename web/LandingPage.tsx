import { useEffect, useRef, useState } from "react";
import { PageFlow } from "./PageFlow";
import { SERVICE_NAME } from "./serviceName";
import { Brand, Icon, Modal } from "./ui";
import board from "./collection-example/board.png";
import interim from "./collection-example/interim.png";
import updated from "./collection-example/updated.png";
import "./landing.css";

// Synthetic stories only. Advancing a scene never sends mail, edits files or calls a model.
const stories = [
  {
    id:"collection", label:"문서 취합", icon:"report", time:"오전 9시 50분", event:"10시 간부회의",
    title:"민원 창구 교육 실적 보고", team:"교육지원과",
    steps:[
      {
        heading:["보고 10분 전,", "정정 메일이 왔다."],
        copy:"47개 기관의 회신을 모아 동료와 완성한 보고서. 마지막에 바뀐 숫자 하나, 어디까지 고쳐야 할까요?",
        action:"정정 메일 열기", status:"회의 자료",
        notice:["새봄시 교육과", "교육 이수 인원을 정정합니다."],
      },
      {
        heading:["한 곳의 정정,", "합계가 달라진다."],
        copy:"새봄시가 이수 인원을 38명에서 48명으로 정정했습니다. 전체 합계도 10명 늘었습니다. 보고서에 반영할까요?",
        action:"변경안 채택", status:"변경안 검토",
        notice:["새봄시 교육과 · 정정 회신", "38명 → 48명  (+10명)"],
      },
      {
        heading:["숫자는 최신으로,", "내 문장은 그대로."],
        copy:"교육 이수 인원을 2,031명으로 갱신했습니다. 동료와 함께 쓴 후속 조치는 그대로 남았습니다.",
        action:"공동편집 체험하기", status:"검토 완료",
        notice:["정정 회신 반영 완료", "47개 기관 · 2,031명"],
      },
    ],
  },
  {
    id:"coauthor", label:"공동편집", icon:"people", time:"오후 1시 40분", event:"2시 개방 준비 회의",
    title:"공공도서관 야간 개방 계획", team:"도서관운영과",
    steps:[
      {
        heading:["회의 20분 전,", "최종본이 세 개다."],
        copy:"운영팀은 개방 시간을, 시설팀은 점검 일정을 고쳤습니다. 두 팀이 한 문서에서 마무리하면 어떨까요?",
        action:"동료와 함께 열기", status:"회의 초안",
        notice:["시설팀 이주무관", "어느 파일에 점검 일정을 넣을까요?"],
      },
      {
        heading:["두 팀이 한 문서를", "동시에 고친다."],
        copy:"운영팀이 폐관 시각을 오후 9시로 고치는 동안 시설팀은 출입구와 비상등 점검 일정을 입력합니다.",
        action:"함께 쓴 문서 확인", status:"공동편집 중",
        notice:["운영팀과 시설팀이 함께 편집 중", "각 팀의 수정 위치가 실시간으로 보입니다."],
      },
      {
        heading:["회의 자료는", "이 한 부로 충분하다."],
        copy:"평일 개방 시간과 시설 점검 일정이 한 문서에 담겼습니다. 두 팀 모두 같은 링크에서 최신 내용을 확인합니다.",
        action:"AI 보고서 작성 체험", status:"저장 완료",
        notice:["공동편집 내용 저장 완료", "운영팀 · 시설팀 변경 사항 반영"],
      },
    ],
  },
  {
    id:"report", label:"AI 보고서 작성", icon:"pen", time:"오후 4시 30분", event:"5시 교육계획 보고",
    title:"공무원 실습교육 계획", team:"인재개발과",
    steps:[
      {
        heading:["자료는 세 건,", "보고는 한 쪽."],
        copy:"당초 계획은 80명, 결재본은 87명, 어제 들어온 변경 요청은 100명입니다. 어떤 숫자로 보고해야 할까요?",
        action:"AI에 초안 요청", status:"참고 자료",
        notice:["보고서 작성 요청", "결재된 계획과 변경 요청을 구분해 줘."],
      },
      {
        heading:["어제 온 요청은", "아직 검토 중이다."],
        copy:"AI가 세 자료를 대조해 결재된 87명과 증원 요청 13명을 구분했습니다. 근거를 확인하고 보고서로 열어 보세요.",
        action:"한 쪽 보고서 열기", status:"근거 확인",
        notice:["모두의 행정AI", "최종 결재본의 87명을 기준으로 썼습니다."],
      },
      {
        heading:["확정된 계획과", "검토할 일을 한눈에."],
        copy:"누리관에서 진행할 교육의 인원과 예산을 정리했습니다. 13명 증원 요청은 별도 검토사항으로 남겼습니다.",
        action:"처음부터 다시 보기", status:"보고서 초안",
        notice:["한 쪽 보고서 초안 완성", "실습교육 계획.hwpx · 1쪽"],
      },
    ],
  },
] as const;

type Scene = typeof stories[number]["id"];

function CollectionPaper({step}:{step:number}) {
  return <>
    <strong>교육 이수 인원</strong>
    <div className="story-total" key={step}>
      {step===1 && <><del>2,021</del><Icon name="arrow" size={24}/></>}
      {step===0?"2,021":"2,031"}<small>명</small>
    </div>
    <a className="story-detail" href="#collection-example" aria-label="문서 취합 화면 보기">
      전체 47개 기관 제출 완료<Icon name="right" size={15}/>
    </a>
    <strong>후속 조치</strong>
    <p><mark>대체 인력이 필요한 기관부터 우선 지원</mark>
      <span className="story-author">김주무관</span>
    </p>
  </>;
}

function CoauthorPaper({step}:{step:number}) {
  return <>
    <strong>평일 개방 시간</strong>
    <p>오전 9시부터 <mark>{step===0?"오후 6시":"오후 9시"}</mark>까지
      {step===1 && <span className="story-author">운영팀</span>}
    </p>
    <strong>사전 시설 점검</strong>
    <p>{step===0 ? "일정 협의 중" : <mark>3월 25일 출입구·비상등 점검</mark>}
      {step===1 && <span className="story-author">시설팀</span>}
    </p>
    <strong>시범 운영</strong>
    <p>4월부터 6월까지 시립도서관 3곳</p>
  </>;
}

function DraftPaper({step}:{step:number}) {
  if (step===2) return <>
    <strong>교육 개요</strong>
    <p>3월 누리관에서 2회 운영</p>
    <div className="story-totals">
      <span>1차<b>41명</b></span><span>2차<b>46명</b></span><span>합계<b>87명</b></span>
    </div>
    <p>소요 예산 <b>261만 원</b> · 1인당 3만 원</p>
    <strong>검토사항</strong>
    <p>13명 증원 요청은 승인 여부 확인 필요</p>
  </>;
  return <>
    {["당초 계획","최종 결재본","변경 요청"].map((label,i)=>
      <div key={label} className="story-file" data-selected={step===1 && i===1}>
        <Icon name="file"/>{label}{i===2 && <small>미승인</small>}
        <b>{[80,87,100][i]}명</b>
      </div>)}
    {step===1 && <p className="story-source">보고 기준 <mark>87명 확정</mark> · 13명 추가 요청</p>}
  </>;
}

function StoryPaper({scene,step}:{scene:Scene;step:number}) {
  if (scene==="collection") return <CollectionPaper step={step}/>;
  if (scene==="coauthor") return <CoauthorPaper step={step}/>;
  return <DraftPaper step={step}/>;
}

function WorkStories() {
  const [trial,tryStep]=useState(0);
  const [index,setIndex]=useState(0);
  const [step,setStep]=useState(0);
  const [paused,setPaused]=useState(false);
  const [visible,setVisible]=useState(!document.hidden);
  const hero=useRef<HTMLElement>(null);
  const story=stories[index];
  const {heading,copy,action,status,notice}=story.steps[step];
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
            <Icon name={scene==="report" && step===2?"refresh":"arrow"} size={20}/>
          </button>
          <a href="#login">시작하기</a>
        </div>
        <div className="trial-link">
          <button onClick={()=>{setPaused(true);tryStep(1)}} aria-haspopup="dialog">로그인 없이 대화 체험</button>
          <small>가입은 기관 승인 사용자 대상</small>
          {trial>0&&<Modal title="보고 문장 다듬기" close={()=>tryStep(0)}>
            <div className="trial-chat">
              <small>가상 자료로 준비된 예시입니다. 입력이나 외부 전송 없이 체험할 수 있습니다.</small>
              <button disabled={trial!==1} onClick={()=>tryStep(2)}>47개 기관 중 45곳이 제출했어. 보고용으로 한 줄 요약해 줘.</button>
              {trial>=2&&<p aria-live="polite">47개 기관 중 45곳 제출 완료{trial===4?"(미제출 2곳)":""}</p>}
              {trial===2&&<button onClick={()=>tryStep(3)}>미제출 기관 수도 덧붙여 줘</button>}
              {trial===3&&<><p>추가할 문구 <mark>(미제출 2곳)</mark></p>
                <button onClick={()=>tryStep(4)}>수정 반영</button> <button onClick={()=>tryStep(2)}>취소</button></>}
              {trial===4&&<button onClick={()=>tryStep(1)}>다시 체험하기</button>}
            </div>
          </Modal>}
        </div>
      </div>
      <div className="story-art">
        <PageFlow paused={!visible || paused}/>
        <div className="story-paper" key={scene}>
          <div className="story-meta">{story.team}<span>{status}</span></div>
          <h2>{story.title}</h2>
          <StoryPaper scene={scene} step={step}/>
        </div>
        <button className="story-notice" onClick={interact} aria-label={notice.join(". ")+" · "+action}>
          <span className="story-icon"><Icon name={step===2?"check":scene==="collection"?"mail":story.icon} size={26}/></span>
          <span key={notice[0]}><b>{notice[0]}</b>{notice[1]}</span>
          {step===0 && <i/>}
        </button>
      </div>
    </div>
    <div className="story-controls intro-wrap">
      <span>가상 업무 체험</span>
      <div className="intro-features" role="group" aria-label="가상 업무 체험">
        {stories.map(({id,label,icon},i)=>
          <button key={id} aria-pressed={i===index} onClick={()=>{select(i); setPaused(true);}}>
            <Icon name={icon} size={19}/>{label}
            <span className="story-track" aria-hidden="true">
              {index===i && <i key={step} onAnimationEnd={advance}/>}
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

// Screens from one synthetic training survey, with no live mailbox or workspace access.
const collectionSteps = [
  {
    title:"제출 현황", image:board,
    detail:"47곳 중 30곳이 제출했습니다. 미제출 15곳과 작성 중인 2곳을 한눈에 확인하세요.",
    alt:"문서 취합 현황판에서 30/47 기관 반영과 미반영·보완 17곳을 표시한 화면",
  },
  {
    title:"중간보고", image:interim,
    detail:"30곳에서 1,035명이 교육을 받았습니다. 한 쪽 보고서에는 대체 인력을 요청한 14곳의 사정도 담겼습니다.",
    alt:"온편집(웹 한글 편집기)에서 연 한 쪽 중간보고서. 지원 수요에 응답한 29곳 중 14곳이 대체 인력을 요청했습니다.",
  },
  {
    title:"정정 반영", image:updated,
    detail:"17곳이 더 제출하고 2곳이 정정해 총 2,031명이 됐습니다. 직전 확정본보다 996명 늘어난 이유도 보고서에 담겼습니다.",
    alt:"온편집(웹 한글 편집기)에서 연 47곳의 종합보고서. 추가 제출로 986명, 정정으로 10명 증가했습니다.",
  },
];

function CollectionExample() {
  const [index,select]=useState(0);
  const [practice,showPractice]=useState(false);
  useEffect(()=>{
    const abort=new AbortController();
    fetch("/work/guest/forms/trial/available",{method:"POST",body:"{}",signal:abort.signal,redirect:"error"})
      .then(r=>r.ok?r.json():null).then(v=>showPractice(v?.enabled===true)).catch(()=>{});
    return ()=>abort.abort();
  },[]);
  const [view,setView]=useState<"preview"|"fit"|"zoom">("preview");
  const {title,image,detail,alt}=collectionSteps[index];
  const [preview,setPreview]=useState({image:"",failed:false});
  const loaded=preview.image===image;
  return <section className="intro-collection" id="collection-example" aria-labelledby="collection-heading" tabIndex={-1}>
    <div className="intro-wrap">
      <div>
        <strong>문서 취합</strong>
        <h2 id="collection-heading">부서별 회신을 모아{" "}<br/>한 쪽 보고서로</h2>
        <p>메일 회신과 공동편집 제출본을 한곳에서 확인하세요. AI 작성을 켜면 새 자료가 들어올 때마다 보고서 초안도 갱신됩니다.</p>
        <div className="example-steps" role="group" aria-label="문서 취합 예시">
          {collectionSteps.map((item,i)=><button key={item.title} aria-pressed={i===index}
            onClick={()=>{if(index!==i)setPreview({image:"",failed:false});select(i);}}>{item.title}</button>)}
        </div>
        <p className="collection-detail" aria-live="polite">{detail}</p>
        {practice&&<a href="/#practice" onClick={e=>{e.preventDefault();location.hash="practice";location.reload();}}>로그인 없이 가상 자료로 체험</a>}
        <a className="collection-start" href="#login">로그인하고 시작하기<Icon name="arrow" size={18}/></a>
      </div>
      <figure>
        <button className="collection-preview" onClick={()=>setView("fit")} aria-label={title+" 화면 크게 보기"}
          aria-haspopup="dialog">
          <span className={image===board?"board-view":"report-view"}>
            {(!loaded||preview.failed)&&<span className="example-loading" role="status">
              {!loaded?"예시 화면을 불러오는 중…":"화면을 불러오지 못했습니다. "+alt}</span>}
            <img key={image} src={image} loading="eager" alt={alt} hidden={!loaded||preview.failed}
              onLoad={()=>setPreview({image,failed:false})} onError={()=>setPreview({image,failed:true})}/>
          </span>
          <span className="intro-enlarge"><Icon name="expand" size={16}/>크게 보기</span>
        </button>
        <figcaption>가상 기관 47곳의 교육 실적 취합 예시</figcaption>
      </figure>
    </div>
    {view!=="preview" && <Modal title={title+" · 문서 취합 예시"} variant="intro-screen" close={()=>setView("preview")}>
      <button className="intro-zoom" onClick={()=>setView(view==="fit"?"zoom":"fit")}>
        <Icon name="expand" size={16}/>{view==="fit"?"화면 확대":"너비에 맞추기"}
      </button>
      <div className="panel-body" data-view={view}><img src={image} alt={alt}/></div>
    </Modal>}
  </section>;
}

export function LandingPage({institution}:{institution?:boolean}) {
  return <div className="intro-page">
    <header className="intro-nav" id="home">
      <div className="intro-wrap">
        <a className="wordmark" href="#home"><Brand size={34}/>{SERVICE_NAME}</a>
        <div className="intro-access">
          <a className="intro-about" href="/about/">서비스 소개</a>
          <a href="#login">{institution?"기관 로그인":"로그인"}</a>
          {!institution && <a className="intro-register" href="#signup">회원가입</a>}
        </div>
      </div>
    </header>
    <main>
      <WorkStories/>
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
  </div>;
}
