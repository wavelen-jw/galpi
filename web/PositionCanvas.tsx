import {PositionProperties,RepeatTableOption} from "./PositionProperties";
import type {Position,Rule,Rules} from "./layoutProposal";
import {useEffect, useRef, useState, type ReactNode} from "react";
import {createPortal} from "react-dom";
import {hostApi, type HostAccess} from "./onedit";
import {Icon, Modal} from "./ui";
import {keys, positionSummary, previewPositions, type Scan} from "./layoutProposal";
import "./positionCanvas.css";

type Line = {blank?:boolean;id:string; x:number; y:number; w:number; h:number};
type Sheet = {page:number; count:number; width:number; height:number; svg:string; lines:Line[]; resized:number};
type Values = Record<string,string>;
type Props = {
  inline?:{finishLabel?:string;tools:ReactNode;panel:ReactNode;protectedIds:Set<string>};
  cut?:(id:string)=>void;assign:(id:string,key:string)=>void;auth:HostAccess; scan:Scan; name:string; slots:Values; suggested?:Values;
  covered:Map<string,string>; toggleTable:(item:Position)=>void; locked:boolean; leadOption?:ReactNode;
  rules:Rules; proposed?:Rules; changeRule:(id:string,r:Rule)=>void;
  change:(value:Values)=>void; close:()=>void; confirm:()=>void; disabled:boolean;
};

// The scan belongs to one open document. Drop its pages when the review closes.
const previews=new WeakMap<Scan,Map<number,Sheet>>();
function remember(scan:Scan,sheet:Sheet){
  const pages=previews.get(scan)??new Map<number,Sheet>();
  pages.set(sheet.page,sheet);
  let size=0;
  for(const page of [...pages.values()].reverse()){
    size+=page.svg.length;
    if(size>12000000)pages.delete(page.page);
  }
  previews.set(scan,pages);
}

export function PositionCanvas({inline,cut,assign,auth,scan,name,slots,suggested,covered,toggleTable,locked,leadOption,rules,proposed,changeRule,change,close,confirm,disabled}:Props) {
  const [pop,open]=useState<{x:number;y:number;height:number}>();
  const [custom,nameField]=useState("");
  const [page,go] = useState(0);
  const [zoom,scale] = useState(100);
  const [sheet,show] = useState<Sheet>();
  const [looking,find]=useState("");
  const [missed,miss]=useState("");
  const [jump,scroll]=useState("");
  const search=useRef<AbortController|null>(null);
  useEffect(()=>()=>search.current?.abort(),[scan]);
  const [error,fail] = useState(false);
  const [selected,select] = useState("");
  const [hidden,hide] = useState(false);
  const paper = useRef<HTMLDivElement>(null);
  const {handle,sha256,through,flattenField} = scan;
  useEffect(()=>{
    const cached=inline&&previews.get(scan)?.get(page);
    if(cached){show(cached);return;}
    const ctrl = new AbortController();
    hostApi<Sheet>(auth,"template-preview",{handle,sha256,page,through,flattenField},ctrl.signal)
      .then(result=>{if(!ctrl.signal.aborted){if(inline)remember(scan,result);show(result);}})
      .catch(()=>{if(!ctrl.signal.aborted) fail(true);});
    return ()=>ctrl.abort();
  },[auth,handle,sha256,page,through,flattenField,scan,!!inline]);
  const active = (inline&&previews.get(scan)?.get(page))??(sheet?.page===page ? sheet : undefined);
  const ids = new Set(active?.lines.map(line=>line.id));
  const visible = previewPositions(scan.items,ids);
  const starts = new Set<string>();
  const item = (inline?scan.items:visible).find(x=>x.id===selected) ?? visible.find(x=>slots[x.id]) ?? visible[0];
  const id = item?.id;
  const anchor = visible.find(x=>x.repeatTable?.members.includes(id));
  const value = slots[id]??"";
  const original = suggested?.[id]??"";
  const edited = (k:string)=>suggested && ((slots[k]??"").trim()!==(suggested[k]??"") || JSON.stringify(rules[k]??{})!==JSON.stringify(proposed?.[k]??{}));
  function update(key:string) {
    open(undefined);select(id);
    change({...slots,[id]:key});
  }
  function cancelSearch(){
    search.current?.abort();find("");miss("");scroll("");
  }
  function navigate(n:number) {
    cancelSearch();open(undefined);select("");fail(false);go(n);
  }
  useEffect(()=>{
    if(!jump||!active||hidden)return;
    const line=paper.current?.querySelector<HTMLElement>('[data-position="'+CSS.escape(jump)+'"]');
    if(line){line.scrollIntoView({block:"center",inline:"nearest"});scroll("");}
  },[jump,active,hidden]);
  async function locate(k:string) {
    cancelSearch();open(undefined);hide(false);select(k);
    if(ids.has(k)||!inline){scroll(k);return;}
    const ctrl=new AbortController();
    search.current=ctrl;find(k);
    try{
      const count=active?.count??sheet?.count??0;
      const pages=Array.from({length:count},(_,i)=>i);
      const cache=previews.get(scan);
      pages.sort((a,b)=>Number(!!cache?.has(b))-Number(!!cache?.has(a)));
      for(const n of pages){
        const target=cache?.get(n)??await hostApi<Sheet>(auth,"template-preview",
          {handle,sha256,page:n,through,flattenField},ctrl.signal);
        if(ctrl.signal.aborted)return;
        if(target.lines.some(l=>l.id===k)){
          remember(scan,target);fail(false);show(target);go(n);scroll(k);return;
        }
      }
      miss("문서에 표시할 좌표가 없습니다. 선택한 칸의 세부 설정에서 확인하세요.");
    }catch{if(!ctrl.signal.aborted)miss("위치를 찾지 못했습니다. 다시 선택해 주세요.");}
    finally{if(!ctrl.signal.aborted)find("");}
  }
  const index = visible.indexOf(item);
  useEffect(()=>{
    if(!inline||!pop)return;
    const dismiss=(e:MouseEvent)=>{if(!(e.target as Element).closest(".quick-map,.pc-line"))open(undefined);};
    const escape=(e:KeyboardEvent)=>{if(e.key==="Escape")open(undefined);};
    document.addEventListener("pointerdown",dismiss);
    document.addEventListener("keydown",escape);
    return ()=>{document.removeEventListener("pointerdown",dismiss);document.removeEventListener("keydown",escape);};
  },[!!inline,pop]);
  const protectedIds=inline?.protectedIds;
  const linked=scan.items.filter(x=>slots[x.id]&&slots[x.id]!=="비우기");
  const controls=<>
          <div className="pc-row"><strong>연결 항목</strong><span>{visible.length>0?index+1:0} / {visible.length}곳</span></div>
          <p>원본에서 바꿀 문단이나 표 안의 글자를 클릭하세요.</p>
          {item && <>
            <div className="pc-sample">
              <div className="pc-row"><span>{item.location}</span>
                <div><button type="button" aria-label="이전 위치" disabled={index<=0} onClick={()=>locate(visible[index-1].id)}>‹</button>
                <button type="button" aria-label="다음 위치" disabled={index<0||index===visible.length-1} onClick={()=>locate(visible[index+1].id)}>›</button></div>
              </div>
              <div>{item.sample||"빈칸"}{item.length>item.sample.length?"…":""}</div>
              {!ids.has(id)&&<small>이 쪽에 위치 표시가 없는 칸입니다.</small>}
            </div>
            {anchor&&anchor!==item&&<button type="button" className="pc-repeat-link" onClick={()=>locate(anchor.id)}>2행 1열에서 행 반복 설정</button>}
            <RepeatTableOption item={item} rule={rules[id]} change={r=>changeRule(id,r)}
              disabled={locked} toggle={x=>{select(id);toggleTable(x);}}/>
            {suggested&&!covered.has(id) && <div className="pc-row pc-proposal"><span>처음 제안 <b>{original||"원문 유지"}</b></span>
              {edited(id)&&<button type="button" onClick={()=>{update(original);changeRule(id,proposed?.[id]??{});}}>제안으로 복원</button>}</div>}
            <label className="pc-label">연결할 항목
              <input aria-label="연결할 항목" value={value} maxLength={64} disabled={covered.has(id)} placeholder={covered.get(id)??"원문 유지"} onChange={e=>update(e.target.value)}/>
            </label>
            {covered.has(id)?<p>2행 1열에서 행 반복을 해제하면 각 칸을 따로 연결할 수 있습니다.</p>:<>
              <div className="pc-choices">{["제목","부제","본문","비우기",""].map(k=>
                <button key={k} type="button" aria-pressed={k===value.trim()} onClick={()=>update(k)}>{k||"원문 유지"}</button>)}</div>
              {value.trim()==="본문" && leadOption}
              {value.trim()&&value.trim()!=="비우기"&&<PositionProperties field={value.trim()} canFlow={item?.canFlow&&value.trim()==="본문"} styles={scan.textStyles} rule={rules[id]??{}} change={r=>changeRule(id,r)}/>}
              <details><summary>항목 목록</summary><div className="pc-choices">
                {["",...keys].map(k=><button key={k} type="button" aria-pressed={k===value.trim()} onClick={()=>update(k)}>{k||"원문 유지"}</button>)}
              </div></details>
              <p>목록에 없는 항목은 직접 입력하세요.</p>
            </>}
          </>}
          {!item && active && <p>이 쪽에서 확인할 수 있는 위치가 없습니다. 전체 목록도 확인하세요.</p>}
  </>;
  const content=<>
    {pop&&item&&!protectedIds?.has(id)&&<div className="quick-map" style={{left:pop.x,top:pop.y,maxHeight:pop.height}} role="dialog" aria-label="칸 연결">
      <b>{item.location}</b><button type="button" onClick={()=>open(undefined)}>닫기</button>
      {[...new Set([value.trim(),item.suggestedName,"제목","부제","보도시점","본문","비우기","그대로 두기"])].map(key=>key&&
        <button type="button" key={key} aria-pressed={key===(value.trim()||"그대로 두기")} disabled={locked} onClick={()=>{assign(id,key==="그대로 두기"?"":key);open(undefined);}}>{key===item.suggestedName?"추천 · ":""}{key}</button>)}
      <input onKeyDown={e=>{if(e.key==="Enter"&&!e.nativeEvent.isComposing&&custom.trim()&&!locked){assign(id,custom.trim());open(undefined);}}} aria-label="새 항목명" placeholder="새 항목명" maxLength={64} value={custom} onChange={e=>nameField(e.target.value)}/>
      <button type="button" disabled={!custom.trim()||locked} onClick={()=>{assign(id,custom.trim());open(undefined);}}>연결</button>
      {cut&&id.startsWith("P0_")&&<button type="button" disabled={locked} onClick={()=>cut(id)}>여기까지 서식으로 사용</button>}
    </div>}
    <div className="pc-layout">
      <div className="pc-view">
        {inline?.tools}
        <div className="pc-bar">
          <div>
            <button type="button" aria-label="이전 쪽" disabled={page===0} onClick={()=>navigate(page-1)}>‹</button>
            <b>{page+1} / {sheet?.count??"–"} 쪽</b>
            <button type="button" aria-label="다음 쪽" disabled={!sheet||page>=sheet.count-1} onClick={()=>navigate(page+1)}>›</button>
          </div>
          <div>
            <button type="button" aria-label="축소" disabled={zoom<=60} onClick={()=>scale(zoom-20)}>−</button>
            <button type="button" aria-label="배율 초기화" onClick={()=>scale(100)}>{zoom}%</button>
            <button type="button" aria-label="확대" disabled={zoom>=200} onClick={()=>scale(zoom+20)}>+</button>
          </div>
          <button type="button" aria-pressed={hidden} onClick={()=>hide(!hidden)}>{hidden?"위치 표시":"원본만 보기"}</button>
        </div>
        <div className="pc-scroll" onScroll={()=>{if(inline&&pop)open(undefined);}} key={page}>
          {error ? <div role="alert">이 쪽을 열 수 없습니다. 목록에서 위치를 확인하세요.</div> :
            !active ? <div role="status">온편집에서 원본을 여는 중…</div> :
            <div ref={paper} className="pc-paper" style={{width:inline?zoom+"%":active.width*zoom/100,maxWidth:inline?640*zoom/100:undefined,aspectRatio:active.width+"/"+active.height}}>
              <img src={"data:image/svg+xml;base64,"+active.svg} alt={name+" 원본 "+(page+1)+"쪽"} draggable={false} onError={()=>fail(true)}/>
              {pop&&active.lines.some(l=>l.id===id)&&<div style={{position:"absolute",left:0,right:0,pointerEvents:"none",borderTop:"2px dashed #145aca",top:Math.max(...active.lines.filter(l=>l.id===id).map(l=>l.y+l.h))*100/active.height+"%"}}/>}
              {!hidden && active.lines.map((line,i)=>{
                const k = line.id, label = covered.get(k) || slots[k]?.trim() || "원문 유지";
                const first = !starts.has(k);
                starts.add(k);
                // Keep badges in the paper margin. Interior cells expose the
                // role on focus or hover instead of covering the adjacent cell.
                const interior=inline&&line.x>active.width*.24&&line.x+line.w<active.width*.76;
                // Short centred labels may start inside the compact zone even in the first column.
                const leading=interior&&first&&protectedIds?.has(k)&&line.x<active.width*.5&&
                  !active.lines.some(other=>other.x<line.x&&other.y<line.y+line.h&&other.y+other.h>line.y);
                const margin=interior&&!leading;
                return <button type="button" key={i} data-position={k} aria-pressed={k===id}
                  data-role={inline&&first?(protectedIds?.has(k)?"보호":slots[k]||undefined):undefined}
                  data-side={inline?(line.x+line.w/2<active.width/2?"left":"right"):line.x>active.width*.28?"left":"right"} className={"pc-line "+(margin?"compact-badge ":"")+(protectedIds?.has(k)?"protected ":"")+(line.blank?"pc-empty ":"")+(edited(k)?"changed":slots[k]?.trim()||covered.has(k)?"linked":"fixed")}
                  aria-label={k+" · "+label} title={(line.blank?"빈칸 · ":"")+label} tabIndex={first?0:-1}
                  style={{left:line.x/active.width*100+"%",top:line.y/active.height*100+"%",
                    width:line.w/active.width*100+"%",height:line.h/active.height*100+"%"}}
                  onClick={e=>{if(inline&&locked)return;cancelSearch();select(k);if(protectedIds?.has(k)||covered.has(k)){open(undefined);return;}if(cut){
                    const rect=e.currentTarget.getBoundingClientRect();
                    const x=e.detail?e.clientX:rect.left;
                    const above=rect.top-16,below=innerHeight-rect.bottom-16;
                    const height=Math.max(84,Math.min(290,Math.max(above,below)));
                    const y=below>=height?rect.bottom+10:rect.top-10-height;
                    nameField("");open({x:Math.max(6,Math.min(innerWidth-288,x)),y:Math.max(6,y),height});
                  }}}/>;
              })}
            </div>}
        </div>
        <div className="pc-legend"><span>연결</span><span>선택</span>{inline&&<><span>보호</span><span>비우기</span></>}<span>원문 유지</span>
          {active?.lines.some(l=>l.blank)&&<small>초록색 ＋ 빈칸을 눌러 연결하세요.</small>}
          {suggested && scan.items.some(x=>edited(x.id)) && <span>수정</span>}
          {!!active?.resized && <small>미리보기에서만 큰 이미지 해상도 조정</small>}
        </div>
      </div>
      <div className="pc-side">
        <div className="pc-controls">
          {inline&&<>
            <small>문서에서 바꿀 칸을 클릭하세요.</small>
            <div className="pc-row"><strong>연결된 칸</strong><span>{linked.length}곳</span></div>
            <div className="map-chips">{linked.map(x=><button key={x.id} type="button" title={x.location}
              aria-pressed={x.id===selected} disabled={!active} onClick={()=>locate(x.id)}>{slots[x.id]}</button>)}
              {!linked.length&&<small>문서에서 채울 칸을 선택하세요.</small>}</div>
            {selected&&<small>{protectedIds?.has(selected)?"보호된 표 머리글입니다. 보호를 끄면 바꿀 수 있습니다.":looking?"연결된 쪽을 찾는 중…":missed?missed:covered.has(selected)?"반복 표에 포함된 칸입니다.":null}</small>}
            {inline.panel}
          </>}
          {inline?<details className="pc-detail"><summary>선택한 칸의 세부 설정</summary>
            <fieldset disabled={locked||!!protectedIds?.has(id)}>{controls}</fieldset></details>:controls}
        </div>
        <div className="pc-footer">
          <div className="pc-row"><b>전체 {scan.items.length}곳</b><span>{inline?"연결 "+linked.length+"곳 · 비우기 "+Object.values(slots).filter(v=>v==="비우기").length+"곳":positionSummary(slots,rules)}</span></div>
          <div><button className="secondary" type="button" onClick={close}>전체 목록</button>
            <button type="button" className="primary" disabled={disabled} onClick={confirm}>{inline?inline.finishLabel??"이 위치로 원고 채우기 →":"위치 확정"}</button></div>
        </div>
      </div>
    </div>
  </>;
  if(inline)return <div className="inline-map">{content}</div>;
  return createPortal(<Modal title="원본에서 입력 위치 편집" variant="position-canvas" close={close} closeLabel="목록으로 돌아가기"
    navigation={<div className="pc-title"><Icon name="editor"/><strong>입력 위치 편집</strong><span>{name}</span></div>}>
    {content}
  </Modal>,document.body);
}
