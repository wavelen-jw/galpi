import {PositionProperties,RepeatTableOption} from "./PositionProperties";
import type {Position,Rule,Rules} from "./layoutProposal";
import {useEffect, useRef, useState} from "react";
import {createPortal} from "react-dom";
import {hostApi, type HostAccess} from "./onedit";
import {Icon, Modal} from "./ui";
import {keys, positionSummary, previewPositions, type Scan} from "./layoutProposal";
import "./positionCanvas.css";

type Line = {id:string; x:number; y:number; w:number; h:number};
type Sheet = {page:number; count:number; width:number; height:number; svg:string; lines:Line[]; resized:number};
type Values = Record<string,string>;
type Props = {
  auth:HostAccess; scan:Scan; name:string; slots:Values; suggested?:Values;
  covered:Map<string,string>; toggleTable:(item:Position)=>void; locked:boolean;
  rules:Rules; proposed?:Rules; changeRule:(id:string,r:Rule)=>void;
  change:(value:Values)=>void; close:()=>void; confirm:()=>void; disabled:boolean;
};

export function PositionCanvas({auth,scan,name,slots,suggested,covered,toggleTable,locked,rules,proposed,changeRule,change,close,confirm,disabled}:Props) {
  const [page,go] = useState(0);
  const [zoom,scale] = useState(100);
  const [sheet,show] = useState<Sheet>();
  const [error,fail] = useState(false);
  const [selected,select] = useState("");
  const [hidden,hide] = useState(false);
  const paper = useRef<HTMLDivElement>(null);
  const {handle,sha256} = scan;
  useEffect(()=>{
    const ctrl = new AbortController();
    hostApi<Sheet>(auth,"template-preview",{handle,sha256,page},ctrl.signal)
      .then(result=>{if(!ctrl.signal.aborted) show(result);})
      .catch(()=>{if(!ctrl.signal.aborted) fail(true);});
    return ()=>ctrl.abort();
  },[auth,handle,sha256,page]);
  const active = sheet?.page===page ? sheet : undefined;
  const ids = new Set(active?.lines.map(line=>line.id));
  const visible = previewPositions(scan.items,ids);
  const starts = new Set<string>();
  const item = visible.find(x=>x.id===selected) ?? visible.find(x=>slots[x.id]) ?? visible[0];
  const id = item?.id;
  const anchor = visible.find(x=>x.repeatTable?.members.includes(id));
  const value = slots[id]??"";
  const original = suggested?.[id]??"";
  const edited = (k:string)=>suggested && ((slots[k]??"").trim()!==(suggested[k]??"") || JSON.stringify(rules[k]??{})!==JSON.stringify(proposed?.[k]??{}));
  function update(key:string) {
    select(id);
    change({...slots,[id]:key});
  }
  function navigate(n:number) {
    select(""); fail(false); go(n);
  }
  function locate(k:string) {
    hide(false); select(k);
    requestAnimationFrame(()=>paper.current?.querySelector<HTMLElement>('[data-position="'+k+'"]')
      ?.scrollIntoView({block:"center",inline:"nearest"}));
  }
  const index = visible.indexOf(item);
  return createPortal(<Modal title="원본에서 입력 위치 편집" variant="position-canvas" close={close} closeLabel="목록으로 돌아가기"
    navigation={<div className="pc-title"><Icon name="editor"/><strong>입력 위치 편집</strong><span>{name}</span></div>}>
    <div className="pc-layout">
      <div className="pc-view">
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
        <div className="pc-scroll" key={page}>
          {error ? <div role="alert">이 쪽을 열 수 없습니다. 목록에서 위치를 확인하세요.</div> :
            !active ? <div role="status">온편집에서 원본을 여는 중…</div> :
            <div ref={paper} className="pc-paper" style={{width:active.width*zoom/100,aspectRatio:active.width+"/"+active.height}}>
              <img src={"data:image/svg+xml;base64,"+active.svg} alt={name+" 원본 "+(page+1)+"쪽"} draggable={false} onError={()=>fail(true)}/>
              {!hidden && active.lines.map((line,i)=>{
                const k = line.id, label = covered.get(k) || slots[k]?.trim() || "원문 유지";
                const first = !starts.has(k);
                starts.add(k);
                return <button type="button" key={i} data-position={k} aria-pressed={k===id}
                  className={"pc-line "+(edited(k)?"changed":slots[k]?.trim()||covered.has(k)?"linked":"fixed")}
                  aria-label={k+" · "+label} title={label} tabIndex={first?0:-1}
                  style={{left:line.x/active.width*100+"%",top:line.y/active.height*100+"%",
                    width:line.w/active.width*100+"%",height:line.h/active.height*100+"%"}}
                  onClick={()=>select(k)}/>;
              })}
            </div>}
        </div>
        <div className="pc-legend"><span>연결</span><span>선택</span><span>원문 유지</span>
          {suggested && scan.items.some(x=>edited(x.id)) && <span>수정</span>}
          {!!active?.resized && <small>미리보기에서만 큰 이미지 해상도 조정</small>}
        </div>
      </div>
      <div className="pc-side">
        <div className="pc-controls">
          <div className="pc-row"><strong>연결 항목</strong><span>{visible.length>0?index+1:0} / {visible.length}곳</span></div>
          <p>원본에서 바꿀 문단이나 표 안의 글자를 클릭하세요.</p>
          {item && <>
            <div className="pc-sample">
              <div className="pc-row"><span>{item.location}</span>
                <div><button type="button" aria-label="이전 위치" disabled={index<=0} onClick={()=>locate(visible[index-1].id)}>‹</button>
                <button type="button" aria-label="다음 위치" disabled={index===visible.length-1} onClick={()=>locate(visible[index+1].id)}>›</button></div>
              </div>
              <div>{item.sample||"빈칸"}{item.length>item.sample.length?"…":""}</div>
              {!ids.has(id)&&<small>이 쪽에 위치 표시가 없는 칸입니다.</small>}
            </div>
            {anchor&&anchor!==item&&<button type="button" className="pc-repeat-link" onClick={()=>locate(anchor.id)}>2행 1열에서 행 반복 설정</button>}
            <RepeatTableOption item={item} rule={rules[id]} change={r=>changeRule(id,r)}
              disabled={locked} toggle={x=>{select(id);toggleTable(x);}}/>
            {suggested&&!covered.has(id) && <div className="pc-row pc-proposal"><span>AI 제안 <b>{original||"원문 유지"}</b></span>
              {edited(id)&&<button type="button" onClick={()=>{update(original);changeRule(id,proposed?.[id]??{});}}>제안으로 복원</button>}</div>}
            <label className="pc-label">연결할 항목
              <input aria-label="연결할 항목" value={value} maxLength={64} disabled={covered.has(id)} placeholder={covered.get(id)??"원문 유지"} onChange={e=>update(e.target.value)}/>
            </label>
            {covered.has(id)?<p>2행 1열에서 행 반복을 해제하면 각 칸을 따로 연결할 수 있습니다.</p>:<>
              {value.trim()&&value.trim()!=="비우기"&&<PositionProperties rule={rules[id]??{}} change={r=>changeRule(id,r)}/>}
              <details><summary>항목 목록</summary><div className="pc-choices">
                {["",...keys].map(k=><button key={k} type="button" aria-pressed={k===value.trim()} onClick={()=>update(k)}>{k||"원문 유지"}</button>)}
              </div></details>
              <p>목록에 없는 항목은 직접 입력하세요.</p>
            </>}
          </>}
          {!item && active && <p>이 쪽에서 확인할 수 있는 위치가 없습니다. 전체 목록도 확인하세요.</p>}
        </div>
        <div className="pc-footer">
          <div className="pc-row"><b>전체 {scan.items.length}곳</b><span>{positionSummary(slots,rules)}</span></div>
          <div><button className="secondary" type="button" onClick={close}>전체 목록</button>
            <button type="button" className="primary" disabled={disabled} onClick={confirm}>위치 확정</button></div>
        </div>
      </div>
    </div>
  </Modal>,document.body);
}
