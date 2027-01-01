import {host} from "./member";
import {changes,type Preview} from "./browser/pageReview";
import {useEffect,useRef,useState} from "react";
import {LocalForms} from "./browser/client";

export function Topbar({step,back,home,next,writer,switchMode}:{switchMode?:()=>void;writer?:boolean;step:number;back?:()=>void;home?:()=>void;next?:()=>void}){
  const guide=useRef<HTMLDialogElement>(null);
  const title=writer?"서식 채우기":"서식 관리";
  return <header className="lab-top"><div>
    {home?<button type="button" className="lab-brand" onClick={home} title="첫 단계로 돌아가기">{title}</button>
      :<strong className="lab-brand">{title}</strong>}
    <nav aria-label="진행 단계">{(writer?["서식과 자료","작성·저장"]:["서식 올리기","칸 지정","시험·저장"]).map((name,i)=>{
      const go=[home,back,next][i];
      return <button key={name} type="button" disabled={!go||step===i} aria-current={step===i?"step":undefined} onClick={go}>
        <i>{step>i?"✓":i+1}</i>{name}</button>;
    })}</nav>
    <div className="lab-tools">
      {switchMode&&<button type="button" className="lab-help" onClick={switchMode}>{writer?"서식 관리":"서식 채우기"}</button>}
      <button type="button" className="lab-help" onClick={()=>guide.current?.showModal()}>사용 안내</button>
    </div>
    <dialog ref={guide}><h2>한글 서식 채우기</h2>
      <p><a href="/?forms=collect" target="_blank" rel="noopener">문서 취합</a> · <a href="/?forms=fill" target="_blank" rel="noopener">서식 채우기</a> · <a href="/?forms=manage" target="_blank" rel="noopener">서식 관리</a></p>
      <p><b>문서 취합</b><br/>빈 서식 확인 후 ‘문서 취합 요청’을 누르세요. 받은 링크에서 ‘서식 채우기로 작성’을 누르거나 ‘취합 작성 링크로 열기’에 주소를 붙여 넣습니다. 작성 후 ‘이 사본 제출’을 눌러야 담당자에게 전달됩니다.</p>
      <p><b>받은 서식으로 답변하기</b><br/>일반 HWP·HWPX와 근거자료를 함께 넣으세요. 보낼 글자를 확인하고 ‘AI로 초안 작성’을 누르면 새 사본이 만들어집니다. 기존 답변이 있으면 ‘완성 원고 넣기’로 옮기세요. 항목별로 고치세요.{!host.invitation&&" 위치가 어긋난 경우에만 ‘위치 수정’을 여세요."}</p>
      <p>원본 서식의 글자와 문단 모양에 맞춰 입력값을 배치합니다. 새로 입력하는 내용에는 기울임을 쓰지 않습니다. 글머리표가 있는 항목은 둘째 줄부터 내용 시작점에 맞춥니다. 글머리표 뒤의 빨간 예시문을 대신하는 작성값은 검정으로 넣고, 보도시점 등의 강조색은 유지합니다. 미리보기에서 원본을 대조한 뒤 온편집에서 쪽 나눔, 문구와 배치를 다듬고 최종본을 저장하세요.</p>
      <h3>서식 만들기·배포</h3><p><b>1&#12288;서식 올리기</b><br/>HWPX를 선택하거나 예시 서식으로 시작하세요. 내 파일은 PC에서 처리합니다.</p>
      <p><b>2&#12288;칸 지정</b><br/>문서에서 글자나 빈칸을 눌러 제목, 본문 또는 직접 입력한 항목을 연결하세요. ‘비우기’는 사본에서 내용을 지우고 ‘그대로 두기’는 원문을 유지합니다. 보호를 끄면 표 머리글도 바꿀 수 있습니다.</p>
      <p><b>3&#12288;시험·저장</b><br/>연결한 칸에 원고를 넣고 오른쪽 사본을 확인하세요. 입력한 내용은 자동으로 미리보기에 반영됩니다. 저장 전 남은 원문과 그림 속 개인정보를 확인하세요.</p>
      <p><b>빈 서식 배포</b><br/>‘서식 저장·공유’에서 확인한 빈 서식을 계정에 저장한 뒤 동료에게 공유하거나 .galpi 파일로 전달하세요. 이용자는 ‘받은 서식으로 답변하기’에서 서식을 열어 직접 입력하거나 AI 초안을 검토한 뒤 HWPX 사본을 저장합니다. 원고를 이어 쓰려면 ‘초안 저장’을 누르세요. 근거자료와 작성 링크는 저장되지 않습니다.</p>
      <button type="button" className="primary" onClick={()=>guide.current?.close()}>닫기</button>
    </dialog>
  </div></header>;
}

export function CopyView({local,file,pending,original,compare}:{compare?:File;original?:boolean;local?:LocalForms;file?:File;pending:boolean}){
  const [viewer]=useState(()=>local??new LocalForms(()=>{}));
  const [comparing,toggle]=useState(false);
  const viewingOriginal=original||!!compare&&comparing;
  const shown=compare&&comparing?compare:file;
  useEffect(()=>{if(!compare&&!pending)toggle(false);},[compare,pending]);
  const [page,go]=useState(0);
  const [zoom,setZoom]=useState(100);
  type Rendered=Preview&{file:File;page:number};
  const [rendered,show]=useState<Rendered>();
  const [reference,remember]=useState<Rendered>();
  const [mark,highlight]=useState(true);
  const image=rendered&&rendered.file===shown&&rendered.page===page?rendered:undefined;
  const scroll=useRef<HTMLDivElement>(null);
  useEffect(()=>()=>{if(!local)viewer.close();},[viewer,local]);
  useEffect(()=>{
    if(!shown){if(!pending)show(undefined);return;}
    const abort=new AbortController();
    viewer.preview(shown,page,abort.signal).then(data=>{
      if(abort.signal.aborted)return;
      if(!data.svg&&page){go(0);return;}
      const current={...data,file:shown,page};
      show(current);
      if(viewingOriginal)remember(current);
    }).catch(()=>{if(!abort.signal.aborted){show({svg:"",count:0,file:shown,page});}});
    return ()=>abort.abort();
  },[viewer,shown,page,pending,viewingOriginal]);
  const base=compare===reference?.file?reference:undefined;
  useEffect(()=>{
    if(!compare||!image?.svg||pending||viewingOriginal||base?.page===page)return;
    const abort=new AbortController();
    const target=base&&page>=base.count?0:page;
    viewer.preview(compare,target,abort.signal).then(data=>{
      if(!abort.signal.aborted&&data.count)remember({...data,file:compare,page:target});
    }).catch(()=>{ /* Comparison is optional. */ });
    return ()=>abort.abort();
  },[viewer,compare,image,pending,viewingOriginal,page,base?.count,base?.page]);
  const after=image?.review;
  const extra=!!base?.count&&page>=base.count;
  const different=!pending&&!viewingOriginal&&after&&base?.review?
    extra?after.lines:base.page===page?changes(base.review,after):undefined:undefined;
  const growth=base?.count&&image?image.count-base.count:0;
  function move(next:number){go(next);scroll.current?.scrollTo(0,0);}
  const working=pending||!!shown&&!image;
  return <section className="copy-view" aria-label="사본 미리보기">
    <div className="pc-bar"><b role="status">{working?"미리보기 갱신 중…":shown&&image?.svg?(viewingOriginal?"받은 원본 · 작성 전":"사본 미리보기"):"미리보기"}</b>
      {compare&&<button className="secondary" type="button" disabled={working}
        onClick={()=>toggle(!comparing)}>{comparing?"작성본 보기":"원본 대조"}</button>}
      <div><button type="button" aria-label="이전 쪽" disabled={!page||working} onClick={()=>move(page-1)}>‹</button>
        {image?.count?page+1+" / "+image.count+"쪽":"–"}
        <button type="button" aria-label="다음 쪽" disabled={!image?.count||page+1>=image.count||working} onClick={()=>move(page+1)}>›</button></div>
      <div><button type="button" aria-label="축소" disabled={zoom<=60} onClick={()=>setZoom(zoom-20)}>−</button>{zoom}%
        <button type="button" aria-label="확대" disabled={zoom>=180} onClick={()=>setZoom(zoom+20)}>+</button></div>
    </div>
    {!pending&&image?.svg&&<div className="copy-checks">
      {different&&<label><input type="checkbox" checked={mark} onChange={e=>highlight(e.target.checked)}/>
        이 쪽에 새로 보이는 글자 강조{(after?.partial||base?.review?.partial)?" (일부)":""}</label>}
      {!!growth&&<b>원본 {base?.count}쪽 → 작성본 {image.count}쪽</b>}
      {after?.overflow&&<span role="status">표나 글자가 칸 또는 용지 경계를 벗어날 수 있습니다. 이 쪽의 끝부분을 확인하세요.</span>}
      {different&&mark&&<small>줄바꿈과 쪽 이동도 표시될 수 있습니다. 강조는 저장되지 않습니다.</small>}
    </div>}
    <div ref={scroll} className="copy-scroll" aria-busy={working}>
      {image?.svg&&(shown||pending)?<div className="copy-sheet" style={{width:zoom+"%",maxWidth:640*zoom/100}}>
          <img alt={(viewingOriginal?"원본 ":"사본 ")+(page+1)+"쪽"} src={"data:image/svg+xml;base64,"+image.svg}/>
          {mark&&different?.map((b,i)=><i aria-hidden="true" key={i}
            style={{left:b.x+"%",top:b.y+"%",width:b.w+"%",height:b.h+"%"}}/>)}
        </div>:
        <div className="empty-copy">{working?"원고를 배치하고 있습니다.":file?"미리보기를 열지 못했습니다. 온편집에서 확인하세요.":local?"왼쪽에 원고를 입력하면 사본이 여기에 표시됩니다.":"원고를 입력하고 사본 만들기를 누르세요."}</div>}
    </div>
  </section>;
}
