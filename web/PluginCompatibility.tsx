import {useEffect,useState} from "react";
import {pluginRequest,type PluginTicket} from "./PluginService";

type Report=Pick<PluginTicket,"issues"|"restoreScope">;

export function Compatibility({issues=[],restoreScope="unknown"}:Report) {
  const unknown=restoreScope==="unknown",results=restoreScope==="results";
  return <section className="pl-compat" role="status" aria-label="호환성 점검">
    <b>{results?"결과·목록과 입력 복원 예상":unknown?"실행 후 복원 범위 확인":"일반 입력만 복원 예상"}</b>
    <small>{results?"앱에서 저장과 복원 기능을 찾았습니다. 실제 저장하는 결과는 앱에 따라 다릅니다.":
      unknown?"정적 검사만으로 복원 범위를 확인할 수 없습니다. 실행 후 작업을 저장하고 다시 열어 보세요.":
        "결과 복원 기능을 확인하지 못했습니다. 필요하면 제작자에게 개발 지시문의 galpiWork 적용을 요청하세요."}</small>
    <details open={!!issues.length}>
      <summary>{issues.length?"호환성 점검 · 확인할 항목 "+issues.length+"건":unknown?
        "복원 시 확인할 사항":"호환성 점검 · 알려진 문제 없음"}</summary>
      <p>{unknown?"내부 서비스는 설정이나 로그인 계정이 달라지면 이전 작업에 접근할 수 없습니다.":
        "정적 검사 결과입니다. 미리보기로 앱 동작을 확인하고 실행 후 저장한 작업을 다시 열어 복원을 시험하세요."}</p>
      <p>비밀번호와 첨부파일은 복원하지 않습니다. 판본이 호환되지 않으면 이전 저장본은 유지됩니다.</p>
    </details>
    {issues.map((issue,i)=><details key={i} open={i===0}>
      <summary>{issue.reason}</summary>
      <small><bdi>{issue.file}</bdi>{issue.line>0?" · "+issue.line+"행":""}</small>
      <p>{issue.fix}</p>
    </details>)}
  </section>;
}

// Inspect just the selected release. No launch, login, capability grant or
// request to the upstream app is needed to show its static compatibility.
type Props={account:string;id:string;version:number};
export function EditionCompatibility(props:Props){
  return <Check key={JSON.stringify([props.account,props.id,props.version])} {...props}/>;
}
function Check({account,id,version}:Props){
  const [report,show]=useState<Report>();
  const [error,fail]=useState(false);
  const [attempt,retry]=useState(0);
  useEffect(()=>{
    const controller=new AbortController();
    void pluginRequest<Report>(account,{action:"compatibility",id,version},controller.signal)
      .then(value=>{if(!controller.signal.aborted)show(value);})
      .catch(()=>{if(!controller.signal.aborted)fail(true);});
    return ()=>controller.abort();
  },[account,id,version,attempt]);
  if(error)return <div className="pl-compat" role="status">
    <span>판본 호환성 정보를 확인할 수 없습니다. 이용 권한을 다시 확인하세요.</span>
    <button className="secondary" onClick={()=>{fail(false);retry(n=>n+1);}}>다시 확인</button>
  </div>;
  return report?<Compatibility {...report}/>:<small role="status">판본 호환성을 확인하고 있습니다…</small>;
}
