import {useEffect,useRef,useState} from "react";
import {samePictureBounds,type LayoutMap,type Scan} from "./layoutProposal";
import {hostApi,explain,type HostAccess} from "./onedit";
import "./formChecks.css";

type Issue={notice?:boolean;kind:string;message:string;id?:string;page?:number};
export type FormReport={
  trials:{name:string;count:number;checked:number;images?:number;pictureBounds?:Record<number,number[][]>;svg:string;more?:string[];issues:Issue[]}[];
  review:{appendedPictures?:boolean;emptyBoxes?:string[];reflowed?:number;kept:string[];sensitive:string[];objects:number;protected:number;images:number;omittedPictures?:number;croppedPictures?:number};
};
export type FormPlan={scan:Scan;labTrim?:boolean;mode:string;review:string[];press:boolean;clearOtherText:boolean}&Pick<Required<LayoutMap>,"slots"|"properties">;

type Actions={locations:Map<string,string>;locked:boolean;locate:(id:string)=>void};
export function FormFields({locations,mapping,mode,locate,locked}:{mapping:LayoutMap;mode:string}&Actions){
  const fields=Object.entries(mapping.slots).filter(([,key])=>key!=="비우기");
  return <section data-testid="form-plan" className="form-plan">
    <strong>{mode}</strong> · {mapping.through?"첫 구역 "+mapping.through+"번째 문단까지":"전체 문서"}
    {mapping.flattenField&&" · 입력란 해제"}
    <p>연결 {fields.length}곳 · 비우기 {Object.keys(mapping.slots).length-fields.length}곳. {mapping.through&&"이후 문단·표·그림은 사본에서 빠집니다. "}항목을 눌러 위치와 속성을 확인하세요.</p>
    <div className="form-links">{fields.map(([id,key])=><button key={id} type="button" disabled={locked} onClick={()=>locate(id)}>{key} <small title={id}>{locations.get(id)}</small></button>)}</div>
  </section>;
}

function Original({auth,mapping,enlarge,large,page,go,bounds,compare}:{
  auth:HostAccess;mapping:LayoutMap;enlarge:()=>void;large:boolean;page:number;go:(n:number)=>void;bounds?:number[][];compare:boolean;
}){
  const [original,set]=useState<{page:number;count:number;svg:string;pictureBounds?:number[][]}>();
  const [error,fail]=useState("");
  const {handle,sha256,through,flattenField}=mapping;
  useEffect(()=>{
    const ctrl=new AbortController();
    hostApi<NonNullable<typeof original>>(auth,"template-preview",{handle,sha256,page,through,flattenField,pictureBounds:compare||undefined},ctrl.signal)
      .then(res=>{if(!ctrl.signal.aborted)set(res);})
      .catch(err=>{if(!ctrl.signal.aborted)fail(explain(err));});
    return ()=>ctrl.abort();
  },[auth,handle,sha256,through,flattenField,page,compare]);
  return <div><b>선택한 원본 범위 · {page+1}쪽</b>
    {error?<p role="alert">{error} {page>0&&<button type="button" onClick={()=>go(0)}>원본 첫 쪽</button>}</p>:original?.page===page?<>
      <button type="button" className="form-image" aria-label={large?"원본 축소":"원본 확대"} onClick={enlarge}><img className="form-original" src={"data:image/svg+xml;base64,"+original.svg} alt={"원본 "+(page+1)+"쪽"}/></button>
      {bounds&&original.pictureBounds&&<p role="status">{samePictureBounds(bounds,original.pictureBounds)
        ?"검사한 그림과 경계는 원본에서도 같은 위치와 크기입니다. 실제 보이는 영역과 잘림은 직접 확인하세요."
        :"경고 위치의 그림 배치가 원본과 일치하는지 확인할 수 없습니다. 양쪽을 대조하세요."}</p>}
      {original.count>1&&<div className="form-links">
        <button type="button" disabled={!page} onClick={()=>go(page-1)}>원본 이전 쪽</button>
        <button type="button" disabled={page+1>=original.count} onClick={()=>go(page+1)}>원본 다음 쪽</button>
      </div>}</>:<p role="status">원본을 확인하고 있습니다…</p>}
  </div>;
}

const adjustments={labTrim:"비운 문단 정리",labArt:"그림과 앞 표 함께 배치",labFlow:"떠 있는 표 겹침 보정"} as const;
type Adjustment=keyof typeof adjustments;
const suggestions:Record<string,Adjustment>={smallPicture:"labArt",blank:"labTrim",overlap:"labFlow"};

export function FormChecks({option,trialIndex,range,locations,assign,auth,mapping,report,fields,locate,locked,clear,fix}:{option?:(key:Adjustment,on:boolean)=>void;trialIndex?:{current:number};auth:HostAccess;mapping:LayoutMap;report:FormReport;fields:LayoutMap["slots"];clear?:()=>void;range?:()=>void;assign:(id:string,name:string)=>void;fix?:()=>void}&Actions){
  const [compare,toggle]=useState(false);
  const [sourcePage,sourceGo]=useState(0);
  const [selected,pick]=useState(trialIndex?.current??0);
  const [page,go]=useState(0);
  const panel=useRef<HTMLElement>(null);
  useEffect(()=>{panel.current?.scrollIntoView({block:"start"});},[]);
  const [large,zoom]=useState(false);
  const {trials,review}=report;
  const trial=trials[selected];
  const previews=[trial.svg,...(trial.more??[])];
  const lab=auth.headers["X-Form-Lab"]==="1";
  const summary=(issues:Issue[])=>{
    const notes=lab?issues.filter(item=>item.notice).length:0;
    const alerts=issues.length-notes;
    return [alerts&&"확인 "+alerts,notes&&"안내 "+notes].filter(Boolean).join(" · ")||"이상 미감지";
  };
  const groups=new Map<string,Issue[]>();
  for(const issue of trial.issues){
    const key=issue.kind+issue.message;
    if(!groups.has(key))groups.set(key,[]);
    groups.get(key)!.push(issue);
  }
  const active=(Object.keys(adjustments) as Adjustment[]).filter(k=>mapping[k]);
  const suggested=[...new Set(trial.issues.map(issue=>suggestions[issue.kind]).filter(k=>k&&!mapping[k]))];
  const complete=trials.every(t=>t.svg&&t.count&&t.count===t.checked);
  const ids=[...new Set([...review.sensitive,...review.kept])];
  return <section ref={panel} data-testid="form-check" className="form-check">
    <strong>{complete?"시험 원고 3종 검사 완료":"일부 쪽을 확인하지 못했습니다"}</strong>
    <p>가상 문구로 만든 사본입니다. 미리보기를 눌러 확대하고 줄바꿈·그림·고정 문구를 확인하세요. 자동 검사는 모든 잘림이나 겹침을 찾지는 못합니다.</p>
    <div className="form-links">{trials.map(({name,issues,svg},i)=>
      <button key={i} data-testid="form-trial" type="button" aria-pressed={selected===i} onClick={()=>{if(trialIndex)trialIndex.current=i;pick(i);go(0);sourceGo(0);zoom(false);}}>
        {name} · {!svg?"미리보기 제한":summary(issues)}
      </button>)}</div>
    {trial.svg&&<div className="form-links"><button type="button" aria-pressed={compare} onClick={()=>{toggle(!compare);zoom(false);}}>
      {compare?"원본 닫기":"원본과 나란히 보기"}</button></div>}
    <div className={"form-result"+(compare?" comparing":"")+(large?" enlarged":"")}>
      {compare&&trial.svg&&<Original key={sourcePage} compare={trials.some(t=>!!t.pictureBounds?.[sourcePage]?.length)} auth={auth} mapping={mapping} page={sourcePage} go={sourceGo}
        bounds={page===sourcePage?trial.pictureBounds?.[page]:undefined} large={large} enlarge={()=>zoom(!large)}/>}
      {trial.svg&&<div>{compare&&<b>시험 결과 · {page+1}쪽</b>}<button className="form-image" type="button" onClick={()=>zoom(!large)} aria-label={large?"미리보기 축소":"미리보기 확대"}>
        <img src={"data:image/svg+xml;base64,"+previews[page]} alt={trial.name+" "+(page+1)+"쪽"}/></button>
        {trial.count>1&&<div className="form-links">
          {previews.map((_,n)=><button key={n} type="button" aria-pressed={page===n} onClick={()=>go(n)}>{n+1}쪽</button>)}
          {trial.count>previews.length&&<small>이후 쪽은 온편집에서 확인하세요.</small>}
        </div>}</div>}
      <div className="form-findings">
        {(review.images>0||!!review.omittedPictures)&&<p>원본 그림 {review.images}개 · 검사한 쪽의 그림 위치 {trial.images??0}곳 · 잘림 처리 {review.croppedPictures??0}개 · 제외 {review.omittedPictures??0}개</p>}
        <b>{trial.count?trial.count+"쪽 중 "+trial.checked+"쪽 검사":"쪽 확인 불가"}</b>
        {option&&(active.length>0||suggested.length>0)&&<div className="form-links">
          {active.map(k=><button key={k} type="button" aria-pressed="true" disabled={locked} onClick={()=>option(k,false)}>{adjustments[k]} 해제·재검사</button>)}
          {suggested.map(k=><button key={k} type="button" disabled={locked} onClick={()=>option(k,true)}>{adjustments[k]} 적용·재검사</button>)}
          <small>선택한 옵션은 사본에도 적용됩니다. 쪽 수와 배치가 달라질 수 있으니 원본과 대조하세요.</small>
        </div>}
        {review.reflowed!==undefined&&<p role="status">{review.reflowed?"표 "+review.reflowed+"개를 글자처럼 배치했습니다. 원본과 대조하세요.":"배치를 바꿀 수 있는 표가 없습니다."}</p>}
        {[...groups].map(([key,list])=><div className={lab&&list[0].notice?"form-notice":"doc-warning"} key={key}>
          {lab&&<strong>{list[0].notice?"안내":list[0].kind==="picture"?"원본 대조 필요":"확인 필요"} · </strong>}
          <b>{list[0].kind==="blank"?"빈 쪽 ":""}{list.length}곳 · {list[0].message}</b>
          {range&&list[0].kind==="blank"&&<button type="button" disabled={locked} onClick={range}>뒤쪽 빈 쪽 제외 범위 선택</button>}
          {(lab&&list[0].kind==="review"&&list[0].notice&&list[0].id&&review.emptyBoxes?.includes(list[0].id)
            ?review.emptyBoxes.map(id=>({...list[0],id})):list).map(({page,id,kind},i)=><div className="form-links" key={i}>
            {page&&page<=previews.length?<button type="button" onClick={()=>{go(page-1);if(compare)sourceGo(page-1);}}>{page}쪽 보기</button>:page&&<span>{page}쪽</span>}
            {(kind==="picture"||lab&&!!page)&&trial.svg&&(!page||page<=previews.length)&&<button type="button" onClick={()=>{const n=(page||1)-1;toggle(true);go(n);sourceGo(n);}}>원본 대조</button>}
            {lab&&id&&selected!==0&&["overflow","overlap"].includes(kind)&&trials[0].checked===trials[0].count&&trials[0].count>0
              &&!trials[0].issues.some(x=>x.id===id||x.kind==="missing")&&<small>짧은 예시에서는 이 위치에 경고가 없었습니다. 실제 입력 길이로 다시 확인하세요.</small>}
            {id&&locations.has(id)&&<><button type="button" disabled={locked} onClick={()=>locate(id)}>{locations.get(id)} · {fields[id]} 수정</button>
              {fields[id]==="비우기"&&<><button type="button" disabled={locked} onClick={()=>assign(id,"")}>이 칸 그대로 두기</button>
                <button type="button" disabled={locked} onClick={()=>assign(id,"부제")}>부제로 연결</button></>}</>}
          </div>)}
        </div>)}
        {fix&&<button className="secondary" type="button" disabled={locked} onClick={fix}>보정안 확인·재검사</button>}
        <p><b>원문 확인</b> · 고정 표지 외 문구 {ids.length}곳, 연락처 등 의심 {review.sensitive.length}곳</p>
        {ids.length>0&&<div className="form-links">
          {ids.map(id=><button key={id} type="button" disabled={locked} onClick={()=>locate(id)}>{review.sensitive.includes(id)?"우선 확인 ":""}{locations.get(id)??"위치 확인"}</button>)}
        </div>}
        <p>개체 안 문구 {review.objects}곳 · 보호 문구 {review.protected}곳 · 그림 {review.images}개</p>
        {clear&&(ids.length>0||review.objects>0)&&<button type="button" className="secondary" disabled={locked} onClick={clear}>남은 문구 비우기·재검사</button>}
        <small>그림 속 글자와 개인정보는 직접 확인하세요. 보호 문구는 원본의 별도 사본에서 삭제해야 합니다.</small>
      </div>
    </div>
  </section>;
}
