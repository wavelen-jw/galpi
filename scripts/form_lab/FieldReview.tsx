import {useEffect,useState} from "react";
import {toggleRepeat,type LayoutMap,type Position} from "../../web/layoutProposal";
import {decide} from "./decide";
import type {LocalForms} from "./browser/client";
import type {Inputs} from "./entry";
import {encodeRows,readRows} from "./repeatInput";

type Props={map:LayoutMap;local:LocalForms;values:Inputs;disabled:boolean;
  update:(text:string)=>void;remap?:(map:LayoutMap,tableValues?:Inputs)=>void};

function RowInput({headers,source,update,disabled}:{headers:string[];source:string;update:Props["update"];disabled:boolean}){
  const [warning,warn]=useState("");
  const rows=readRows(headers,source);
  if(!rows)return <p className="field-caution">‘전체’에 입력된 원고의 표를 그대로 사용합니다. 열 제목과 순서를 확인하세요.</p>;
  const missing=rows.some(row=>row.some(value=>!value.trim()));
  const add=(values:string[][])=>{
    if(values.some(row=>row.length!==headers.length||row.some(v=>/[|\\\r\n]|<br\s*\/?>/i.test(v)))){
      warn("열 수와 구분 문자를 확인하세요. 셀에 줄바꿈, 역슬래시, 세로줄을 넣을 때는 아래 ‘전체’ 원고에서 직접 편집하세요.");return;
    }
    const text=values.length?encodeRows(headers,values):"";
    if(values.length>Math.min(300,Math.floor(4096/headers.length)-1)||text.length>60000){
      warn("표가 너무 큽니다. 행 수나 글자 수를 줄여 주세요.");return;
    }
    warn("");update(text);
  };
  return <div className="repeat-entry">
    <div className="bar"><b>표 자동 확장 · {rows.length}행</b>
      <button type="button" className="secondary" disabled={disabled}
        onClick={()=>add([...rows,headers.map(()=>"")])}>+ 행 추가</button></div>
    <small>표의 열 순서에 맞춰 엑셀에서 복사한 여러 행을 붙여넣을 수도 있습니다. 머리글은 제외하세요.</small>
    <textarea aria-label="표 데이터 붙여넣기" value="" readOnly rows={1} disabled={disabled}
      placeholder={headers.join(" · ")} onPaste={e=>{
        e.preventDefault();
        const value=e.clipboardData.getData("text/plain");
        if(!value||value.length>60000){warn("6만 자 이내의 표를 붙여넣으세요.");return;}
        const batch=value.replace(/\r\n?/g,"\n").replace(/\n$/,"").split("\n").map(v=>v.split("\t"));
        if(batch[0].every((v,i)=>v.trim()===headers[i])&&batch[0].length===headers.length)batch.shift();
        if(!batch.length)return;
        add(rows.length===1&&rows[0].every(v=>!v)?batch:[...rows,...batch]);
      }}/>
    {rows.map((row,i)=><fieldset key={i} disabled={disabled}><legend>{i+1}행</legend>
      {headers.map((name,j)=><label key={j}>{name}<input aria-label={(i+1)+"행 "+name} value={row[j]}
        onChange={e=>add(rows.map((r,n)=>i===n?r.map((v,m)=>j===m?e.target.value:v):r))}/></label>)}
      <button type="button" onClick={async()=>{
        if(row.some(Boolean)&&!await decide((i+1)+"행을 삭제할까요?"))return;
        add(rows.filter((_,n)=>n!==i));
      }}>행 삭제</button>
    </fieldset>)}
    {missing&&<small className="field-caution">비어 있는 칸이 있습니다. 0과 미입력을 구분해 주세요.</small>}
    {warning&&<p role="alert" className="warn">{warning}</p>}
  </div>;
}

export function FieldReview({map,local,values,disabled,update,remap}:Props){
  const [scan,show]=useState<{map:LayoutMap;items?:Position[]}>();
  useEffect(()=>{
    let live=true;
    local.fields(map).then(items=>{if(live)show({map,items});},()=>{if(live)show({map});});
    return ()=>{live=false;};
  },[local,map]);
  if(scan?.map!==map)return null;
  if(!scan.items)return <p className="field-caution">위치를 확인하지 못했습니다. 원본과 사본을 대조하세요.</p>;
  const items=scan.items,byId=new Map(items.map(x=>[x.id,x]));
  const rules=map.properties??{};
  const mapped=items.filter(x=>map.slots[x.id]&&map.slots[x.id]!=="비우기");
  const uncertain=(x:Position)=>x.fixedLabel||x.columnHeading||/^항목 ?\d+/.test(map.slots[x.id])||x.sample.length>=90;
  const count=mapped.filter(uncertain).length;
  const tables=items.filter(x=>x.repeatTable);
  const active=tables.filter(x=>rules[x.id]?.tableRows==="repeat");
  const controls=active.length===1&&mapped.filter(x=>map.slots[x.id]==="전체").length===1;
  return <>
    <details className="field-check">
      <summary>입력 위치 {mapped.length}곳{count?" · 확인 권장 "+count+"곳":""}</summary>
      <small>인식한 위치와 원문 앞부분을 확인하세요.{remap&&" 맞지 않으면 ‘위치 수정’에서 바꿀 수 있습니다."}</small>
      {mapped.map(item=><p key={item.id}><b>{map.slots[item.id]}</b> · {item.location}
        {uncertain(item)&&<mark>위치 확인</mark>}<small>{item.sample||"빈칸"}</small></p>)}
    </details>
    {tables.map(x=>{
      const {headers,members,rows}=x.repeatTable!;
      const bound=rules[x.id]?.tableRows==="repeat";
      if(headers.some(k=>/[|\\\r\n]/.test(k)))return null;
      if(bound)return <section key={x.id}>
        <p>행 반복 · {headers.join(" / ")}</p>
        {controls&&<RowInput headers={headers} source={values.전체??""} update={update} disabled={disabled}/>}
      </section>;
      if(!remap||active.length||headers.length<2||Object.values(map.slots).includes("전체")||
         members.length!==headers.length*(rows+1)||members.slice(0,headers.length).some(id=>map.slots[id])||
         members.slice(headers.length).some(id=>byId.get(id)?.length!==0)||
         values.전체)return null;
      const body=members.slice(headers.length);
      const original=Array.from({length:rows},(_,i)=>headers.map((_,j)=>{
        const key=map.slots[body[i*headers.length+j]];
        return key&&key!=="비우기"?(values[key]??""):"";
      }));
      const occupied=original.some(row=>row.some(x=>!!x));
      const table=encodeRows(headers,occupied?original:[headers.map(()=>"")]);
      if(!readRows(headers,table)||table.length>60000)return null;
      return <div className="repeat-invite" key={x.id}><small>{headers.join(" / ")} · 원본 {rows}행</small>
        <button className="secondary" disabled={disabled} type="button" onClick={async()=>{
          if(!await decide("이 표의 행을 자동으로 늘릴까요?",
            "머리글을 유지하고 기존 빈칸 연결을 반복 행 하나로 묶습니다. 작성할 행 수에 맞춰 사본의 표가 바뀝니다.","행 반복 사용"))return;
          const {slots,properties}=toggleRepeat(x,map.slots,rules);
          const next=Object.assign(Object.create(null),values,{전체:table});
          for(const id of body){
            const k=map.slots[id];
            if(k&&!Object.values(slots).includes(k))delete next[k];
          }
          remap({...map,slots,properties},next);
        }}>표 자동 확장 사용</button></div>;
    })}
  </>;
}
