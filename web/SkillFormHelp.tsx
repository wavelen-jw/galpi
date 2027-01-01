import {useState} from "react";
import Markdown from "react-markdown";
import gfm from "remark-gfm";
import {Modal} from "./ui";
import guide from "../docs/SKILL-HWPX-GUIDE.md?raw";
import "./skillFormHelp.css";
const chapters=guide.split(/<a id="step\d+"><\/a>/).slice(1);
const steps=["파일 등록","위치 연결","직접 표시","원고 시험","저장·재사용","동료 공유"];
export function SkillFormHelp({initial,close}:{initial:number;close:()=>void}){
  const [step,select]=useState(initial);
  return <Modal title="한글 서식 사용법" variant="skill-form-help" closeLabel="사용법 닫기" close={close}>
    <nav aria-label="한글 서식 사용 단계">
      {steps.map((title,i)=><button type="button" key={title} aria-current={step===i?"step":undefined}
        onClick={()=>select(i)}>{i+1} {title}</button>)}
    </nav>
    <section key={step} className="panel-body" tabIndex={0} aria-label={steps[step]}>
      <Markdown remarkPlugins={[gfm]} components={{h2:({children})=><h3 aria-live="polite">{children}</h3>
      }}>{chapters[step]}</Markdown>
    </section>
    <footer>
      <button type="button" className="secondary" onClick={close}>작성 화면으로 돌아가기</button>
      {step<steps.length-1&&<button type="button" className="primary" onClick={()=>select(step+1)}>다음 · {steps[step+1]}</button>}
    </footer>
  </Modal>;
}
