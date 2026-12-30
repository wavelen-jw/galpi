type Props = {
  installed:boolean; automatic?:boolean; removed?:boolean; updatedEdition?:boolean;
  busy:boolean; available?:boolean;
  register:(enabled:boolean)=>void; setAuto:(enabled:boolean)=>void;
};

export function SkillControls({installed,automatic,removed,updatedEdition,busy,available,register,setAuto}:Props){
  return <div className="market-tools">
    {installed&&<div className="tm-options" role="group" aria-label="스킬 사용 방식">
      <b>사용 방식</b>
      {[true,false].map(enabled=><button key={String(enabled)} type="button" disabled={busy}
        className={enabled===automatic?"primary":"secondary"} aria-pressed={enabled===automatic}
        onClick={()=>enabled!==automatic&&setAuto(enabled)}>
        {enabled?"자동 선택":"직접 선택만"}</button>)}
    </div>}
    <small>{installed?(automatic?"관련 요청에서 자동으로 선택할 수 있습니다.":"직접 고른 요청에만 적용합니다."):
      updatedEdition?"원본이 바뀌었습니다. 지침과 자료를 확인한 뒤 다시 등록하세요.":
      removed?"다시 등록하면 이전 사용 방식이 복원됩니다.":"등록하면 대화에서 빠르게 선택할 수 있습니다."}</small>
    <button type="button" className="secondary" disabled={busy||(!installed&&available===false)}
      onClick={()=>register(!installed)}>
      {installed?"내 스킬에서 제거":updatedEdition?"새 버전으로 다시 등록":"내 스킬에 등록"}</button>
    {installed&&<small>제거해도 원본과 공유 권한은 유지됩니다.</small>}
  </div>;
}
