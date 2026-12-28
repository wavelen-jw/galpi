import {useState} from "react";
import {Modal} from "./ui";
import type {Board} from "./Collections";
import {stamp} from "./CollectionMail";
import {isCurrentReport,compareConfirmed} from "./collectionReportState";

type Props={board:Board;busy:boolean;initial:boolean;act:(path:string,data?:object)=>Promise<Board>};

export function Closing({board,busy,initial,act}:Props){
  const [opened,open]=useState(initial);
  const [error,fail]=useState("");
  const {report,compilation,mail,closed}=board;
  const missing=board.targets.filter(t=>!t.applied);
  const review=board.targets.filter(t=>t.review);
  const comparison=report&&compareConfirmed(report);
  const problems=[
    mail&&(mail.error||mail.pending||!mail.last||mail.checking)&&"메일 확인을 마쳐 주세요.",
    board.candidates.length>0&&"회신 후보에서 반영할 자료를 선택하세요.",
    review.length>0&&"보완이 필요한 기관을 확인하세요. "+review.map(t=>t.name).join(", "),
    !isCurrentReport(board)&&"최신 한 쪽 보고서가 필요합니다. 갱신·검토 상태를 확인하세요.",
    compilation?.status!=="ready"&&"전체취합본 생성 상태를 확인하세요."
  ].filter(Boolean);
  async function submit(){
    fail("");
    try{
      await act("/closing",closed?{action:"reopen",receipt:closed.id}:
        {action:"close",report:report?.current?.source,book:compilation?.source,missing:missing.map(t=>t.id)});
      open(false);
    }catch{fail("발송 중이거나 반영 자료가 바뀌었습니다. 현황을 다시 확인해 주세요.");}
  }
  return <>
    <button className="secondary" disabled={busy} onClick={()=>{fail("");open(true);}}>{closed?"취합 재개":"마감 점검"}</button>
    {opened&&<Modal title={closed?"취합 재개":"마감 전 확인"} variant="collection" close={()=>{if(!busy)open(false);}}>
      <div className="panel-body closing-check">
        <strong>{board.title} · {board.applied}/{board.total}곳 반영</strong>
        {closed?<p>기존 확정본은 그대로 남습니다. 같은 링크에서 다시 제출할 수 있고 연결된 메일의 마감 이후 회신도 확인합니다.</p>:<>
          {comparison&&!comparison.unavailable&&<p>직전 확정본 이후 추가 {comparison.added.length}곳 · 변경 {comparison.changed.length}곳 · 제외 {comparison.removed.length}곳</p>}
          {mail&&<div>마지막 회신 확인 {mail.last?stamp(mail.last):"전"}
            <button className="secondary" disabled={busy||mail.checking} onClick={()=>void act("/check").catch(()=>fail("회신을 확인하지 못했습니다."))}>지금 확인</button></div>}
          {missing.length>0&&<p role="alert">이번 결과에서 빠지는 {missing.length}곳 · {missing.map(t=>t.name).join(", ")}</p>}
          {problems.map(reason=><p key={String(reason)} role="alert">{reason}</p>)}
          {!problems.length&&<p>현재 한 쪽 보고서를 확정하고 전체취합본과 함께 보관합니다. 추가 제출과 메일 확인은 재개할 때까지 멈춥니다.</p>}
        </>}
        {error&&<p role="alert">{error}</p>}
        <div className="collection-tools">
          <button className="secondary" disabled={busy} onClick={()=>open(false)}>현황으로</button>
          <button className="primary" disabled={busy||(!closed&&!!problems.length)} onClick={()=>void submit()}>
            {closed?"다시 제출받기":missing.length?board.applied+"곳만 확정하고 마감":"확정하고 마감"}</button>
        </div>
      </div>
    </Modal>}
  </>;
}
