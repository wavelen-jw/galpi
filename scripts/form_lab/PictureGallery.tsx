import {useEffect,useRef,useState} from "react";
import type {LocalForms,Opened} from "./browser/client";

type Props={
  local:LocalForms;pictures:NonNullable<Opened["pictures"]>;picked:number[];
  pick:(items:number[]|undefined)=>void;apply:()=>void;busy:boolean;status:string;
};
const size=6;

export function PictureGallery({local,pictures,picked,pick,apply,busy,status}:Props){
  const dialog=useRef<HTMLDialogElement>(null);
  const [page,setPage]=useState(0);
  const [zoom,show]=useState<number>();
  const [wide,fitWidth]=useState(false);
  const [images,update]=useState<Record<string,string>>({});
  const full=zoom!==undefined;
  const start=zoom??page*size;
  const end=Math.min(pictures.length,start+(full?1:size));
  const pages=Math.ceil(pictures.length/size);
  const defaults=pictures.flatMap((p,i)=>p.recommended?[i]:[]);
  useEffect(()=>{
    const node=dialog.current!;
    node.showModal();
    return ()=>node.close();
  },[]);
  useEffect(()=>{
    let active=true;
    async function load(){
      for(let i=start;i<end&&active;i++){
        const key=(full?"large":"small")+i;
        if(images[key]!==undefined)continue;
        const url=await local.previewPicture(i,full).catch(()=>"");
        if(active)update(old=>({...old,[key]:url}));
      }
    }
    if(!busy)void load();
    return ()=>{active=false;};
  },[start,end,full,busy,local]);
  function navigate(i:number){
    setPage(Math.floor(i/size));
    if(full)enlarge(i);
  }
  function enlarge(i:number){
    fitWidth(false);
    update(old=>Object.fromEntries(Object.entries(old).filter(([key])=>key.startsWith("small"))));
    show(i);
  }
  function back(){if(full)show(undefined);else pick(undefined);}
  return <dialog className="picture-plan" ref={dialog} aria-label="그림 선택"
    onCancel={e=>{e.preventDefault();if(!busy)back();}}>
    <fieldset disabled={busy}>
      <div className="bar">
        <h2>서식에 남길 그림 <small>{picked.length} / {pictures.length}개 선택</small></h2>
        <div className="actions">
          {full&&<>
            <button className="secondary" onClick={back}>목록으로</button>
            <button className="secondary" disabled={!images["large"+start]} onClick={()=>fitWidth(!wide)}>
              {wide?"전체 보기":"너비 맞춤"}
            </button>
          </>}
          {(full||pages>1)&&<>
            <button className="secondary" disabled={!start} onClick={()=>navigate(start-1)}>이전</button>
            <span>{full?start+1:page+1} / {full?pictures.length:pages}</span>
            <button className="secondary" disabled={end===pictures.length} onClick={()=>navigate(end)}>다음</button>
          </>}
        </div>
      </div>
      <p>{full?"작은 글씨는 너비 맞춤으로 확대해 스크롤하며 확인하세요.":"문서 앞쪽의 작은 로고·제호는 유지하고 그 밖의 그림은 제외하도록 추천합니다. 체크한 그림만 남깁니다."} 같은 그림은 한꺼번에 적용됩니다.</p>
      <div className={"picture-list"+(full?" enlarged":"")}>
        {pictures.slice(start,end).map((p,j)=>{
          const i=start+j,checked=picked.includes(i),title="그림 "+(i+1);
          const url=images[(full?"large":"small")+i];
          const image=url?<img src={url} alt={title}/>:<span>{!p.safe?"보이는 범위를 안전하게 분리할 수 없어 제외했습니다.":url===undefined?"그림을 불러오는 중…":"미리보기 제한 · 원본에서 확인하세요"}</span>;
          return <div className="picture-card" key={i}>
            {full?<div className={"picture-image"+(wide?" fit-width":"")} tabIndex={wide?0:undefined}>{image}</div>:
              <button className="picture-image" aria-label={title+" 크게 보기"} onClick={()=>enlarge(i)}>{image}</button>}
            <label>
              <input type="checkbox" disabled={!p.safe} checked={checked} onChange={()=>pick(checked?picked.filter(n=>n!==i):[...picked,i])}/>
              <strong>{title}</strong><span className="picture-choice">{!p.safe?"보호 제외":p.recommended?"유지 추천":"제외 추천"}</span>{p.count>1&&<span>{p.count}곳</span>}<small>{p.label}</small>
            </label>
          </div>;
        })}
      </div>
      <p>선택 적용 시 위치 연결이 초기화됩니다. 범위 밖의 그림은 그림만 사본 끝에 추가합니다. 그림 속 이름·연락처를 확인하세요.</p>
      <div className="bar">
        <div className="actions">
          <button className="secondary" onClick={()=>pick(defaults)}>추천으로 되돌리기</button>
          <button className="secondary" onClick={()=>pick(pictures.flatMap((p,i)=>p.safe?[i]:[]))}>전체 선택</button>
          <button className="secondary" onClick={()=>pick([])}>전체 해제</button>
        </div>
        <div className="actions">
          <span role="status">{status}</span>
          <button className="secondary" onClick={()=>pick(undefined)}>취소</button>
          <button className="primary" onClick={apply}>선택 적용</button>
        </div>
      </div>
    </fieldset>
  </dialog>;
}
