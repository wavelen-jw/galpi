const $=id=>document.getElementById(id);
const node=(tag,text)=>{
  const el=document.createElement(tag);
  el.textContent=text;
  return el;
};
const fmt=n=>(typeof n==="bigint"?n:Number(n)).toLocaleString("ko-KR",{maximumFractionDigits:4});
const ratio=(x,y)=>Number(y)>0?fmt(100*x/y)+"%":"산출 제외";
const days=(end,from)=>(Date.parse(end)-Date.parse(from))/86400000;
const distance=d=>d===0?"오늘 기한":d>0?d+"일 남음":-d+"일 경과";
const dateOK=s=>/^[1-9]\d{3}-\d\d-\d\d$/.test(s) && Number.isFinite(Date.parse(s)) &&
  new Date(s).toISOString().slice(0,10)===s;
const localDate=new Date();
const today=new Date(+localDate-localDate.getTimezoneOffset()*60000).toISOString().slice(0,10);
const rules={
  date:dateOK,
  won:s=>/^\d{1,13}$/.test(s),
  amount:s=>/^\d{1,9}(\.\d{1,4})?$/.test(s),
  positive:s=>rules.amount(s)&&Number(s)>0,
  signed:s=>rules.amount(s.replace(/^-/,"")),
  period:s=>/^[1-9]\d{3}(-(0[1-9]|1[0-2]))?$/.test(s)
};
const hints={won:"원 · 정수",amount:"0 이상",positive:"0 초과",signed:"소수 4자리 이내",period:"YYYY 또는 YYYY-MM"};
const cols=app.fields.map((spec,i)=>{
  const [name,kind="text",optional]=Array.isArray(spec)?spec:[spec];
  const label=node("label",name+(optional?" (선택)":""));
  const options=Array.isArray(kind);
  const field=document.createElement(options?"select":kind==="memo"?"textarea":"input");
  field.id="col"+i;
  const limit=kind==="memo"?3000:180;
  if(options)kind.forEach(v=>field.add(new Option(v,v)));
  else {
    if(kind==="date")field.type="date";
    field.placeholder=hints[kind]||"";
    field.maxLength=limit;
    if(kind==="memo")field.rows=4;
  }
  label.append(field);
  $("inputs").append(label);
  return {field,name,kind,optional,limit,initial:field.value};
});
const names=cols.map(c=>c.name);
const get=()=>cols.map(c=>c.field.value);
const blank=cols.map(c=>c.initial);
const put=values=>cols.forEach((c,i)=>c.field.value=values[i]);
function notice(text){
  $("notice").textContent=text;
  if(text)$("notice").scrollIntoView({block:"nearest"});
}
const size=data=>new TextEncoder().encode(JSON.stringify(data)).length;
const privateValue=s=>/(?:^|\D)(?:\d{6}[- ]?[1-8]\d{6}|01[016789][- ]?\d{3,4}[- ]?\d{4})(?!\d)|[^\s@]+@[^\s@]+\.[^\s@]+/.test(s);
function check(row,partial=false) {
  if(!Array.isArray(row)||row.length!==cols.length)return "열 개수를 확인하세요.";
  for(const [i,{name,kind,optional,limit}] of cols.entries()){
    const value=row[i];
    if(typeof value!=="string"||value.length>limit)return name+" 길이를 확인하세요.";
    if(Array.isArray(kind)){
      if(!kind.includes(value))return name+" 선택지 "+kind.join(", ");
    }else if(!value && (optional||partial))continue;
    else if(kind==="text"||kind==="memo"){
      if(privateValue(value))return name+"에 개인정보로 보이는 값이 있습니다. 익명화하세요.";
      if(!partial&&!value.trim())return name+"을 입력하세요.";
    }else if((!partial||kind==="date")&&!rules[kind](value))return name+" 형식 확인 "+(hints[kind]||"YYYY-MM-DD");
  }
}
function validate(rows,day){
  if(!dateOK(day))return "기준일을 확인하세요.";
  if(!Array.isArray(rows)||rows.length>2000||size(rows)>220000)return "목록 한도 초과 (2,000행 또는 220,000바이트). 작업을 나누세요.";
  const keys=new Set();
  for(const [i,row] of rows.entries()){
    const error=check(row)||app.validate?.(row,day);
    if(error)return (i+1)+"행 · "+error;
    const key=JSON.stringify(app.key(row));
    if(keys.has(key))return (i+1)+"행 · 같은 항목이 있습니다. 기존 항목을 수정하세요.";
    keys.add(key);
  }
}
let table=[];
let rows=[], day=today, editing=-1, shown=[], totals="";
function snapshot(){
  const draft=get();
  const error=check(draft,true);
  if(error){notice(error+" 최근 입력은 저장되지 않습니다.");return;}
  const state={v:1,app:app.id,rows,day,editing,draft};
  if(size(state)>260000){notice("작성 중인 내용이 너무 깁니다. 최근 입력은 저장되지 않습니다.");return;}
  window.galpiWork?.save(state);
}
function reset(){
  editing=-1;
  put(blank);
  $("apply").textContent="추가";
  $("importer").hidden=false;
}
function edit(index,values){
  editing=index;
  put(values);
  $("apply").textContent=index<0?"추가":"수정 반영";
  $("importer").hidden=index>=0;
  $("editor").open=true;
}
function action(label,click){
  const button=node("button",label);
  button.className="sub";
  button.onclick=click;
  return button;
}
function busy(){
  if(editing>=0||get().some((v,i)=>v!==blank[i])){
    notice("작성 중인 항목을 반영하거나 작성 취소 후 진행하세요.");
    $("editor").open=true;
    return true;
  }
}
let visible=50;
function render(){
  $("output").hidden=true;
  $("export").textContent="조회 결과 정리";
  $("report").value="";
  $("today").value=day;
  const {metrics,items}=app.analyze(rows,day);
  totals=Object.entries(metrics).map(([key,v])=>key+" "+v).join(" · ");
  $("summary").replaceChildren(...Object.entries(metrics).map(([name,value])=>{
    const box=node("div",name);
    box.append(node("strong",String(value)));
    return box;
  }));
  const list=document.querySelector("main");
  list.replaceChildren();
  const term=$("query").value.trim().toLowerCase();
  shown=[];
  table=[[...names,"판정","검토 결과","목록 번호"]];
  items.map((item,i)=>({...item,i})).sort((a,b)=>a.rank-b.rank).forEach(item=>{
    const {i,title,status,info,issue,bar,highlight}=item;
    const row=rows[i];
    if($("only").checked&&!issue || ![...row,status,info].join(" ").toLowerCase().includes(term))return;
    table.push([...row,status,info,String(i+1)]);
    shown.push("목록 "+(i+1)+" | "+row.map((value,j)=>value?names[j]+" "+value:"").filter(Boolean).join(" / ")+"\n"+status+" · "+info);
    if(shown.length>visible)return;
    const card=document.createElement("article");
    if(issue)card.className="issue";
    const top=document.createElement("div");
    top.append(node("strong","목록 "+(i+1)+" · "+title),node("b",status));
    card.append(top,node("p",info));
    if(bar!==undefined){
      const meter=document.createElement("meter");
      meter.value=bar;
      meter.setAttribute("aria-label",info);
      card.append(meter);
    }

    row.forEach((value,j)=>{
      if(!value)return;

      const parts=highlight?.[j-2];
      const line=node("p",names[j]+" · ");
      if(parts)line.append(parts[0],node("mark",parts[1]),parts[2]);
      else line.append(value);
      card.append(line);
    });

    const controls=document.createElement("div");
    controls.append(action("수정",()=>{
      if(busy())return;
      notice("");edit(i,row);snapshot();cols[0].field.focus();
    }),action("삭제",()=>{
      if(busy())return;
      controls.replaceChildren(action("삭제 확정",()=>{
        if(busy())return;
        rows.splice(i,1);notice("");render();snapshot();
      }),action("유지",render));
    }));
    card.append(controls);
    list.append(card);
  });
  if(shown.length>visible)list.append(action("다음 50건 더 보기",()=>{visible+=50;render();}));
  $("count").textContent="조회 "+shown.length+" / 전체 "+rows.length+"건 · 상단 집계는 전체 기준 · 목록 "+size(rows).toLocaleString("ko-KR")+" / 220,000바이트";
}
function normalize(v,i){
  const kind=cols[i]?.kind;
  if(kind==="date"){
    const m=/^(\d{4})[./-]\s*(\d{1,2})[./-]\s*(\d{1,2})\.?$/.exec(v);
    if(m)return m[1]+"-"+m[2].padStart(2,"0")+"-"+m[3].padStart(2,"0");
  }
  if(["won","amount","positive","signed"].includes(kind)){
    if(kind==="won")v=v.replace(/^₩\s*/,"").replace(/\s*원$/,"");
    if(/^-?\d{1,3}(,\d{3})+(\.\d+)?$/.test(v))v=v.replaceAll(",","");
  }
  return v;
}
function commit(batch){
  batch=batch.map(row=>row.map(normalize));
  const total=batch.findIndex(row=>/^(총계|소계|합계|계)$/.test(row[0]));
  if(editing<0&&total>=0)return notice("입력 "+(total+1)+"행 · 합계행은 중복 집계를 막기 위해 제외하세요.");
  const next=rows.slice();
  if(editing>=0)next[editing]=batch[0];else next.push(...batch);
  const error=validate(next,day);
  if(error){
    const index=Number(/^(\d+)행/.exec(error)?.[1])-rows.length-1;
    if(editing<0&&index>=0&&$("bulk").value){
      const field=$("bulk"), lines=field.value.split("\n");
      const begin=lines.slice(0,index).reduce((n,s)=>n+s.length+1,0);
      field.focus();field.setSelectionRange(begin,begin+(lines[index]?.length||0));
    }
    return notice(error);
  }
  rows=next;
  reset();
  $("query").value="";
  $("only").checked=false;
  notice("");render();snapshot();
  return true;
}
document.title=document.querySelector("h1").textContent=app.title;
$("clock").hidden=!app.dated;
$("help").textContent=app.help;
$("order").textContent="머리글 없이 탭으로 구분 · 날짜 YYYY-MM-DD · 세 자리 쉼표 허용 · 선택 열도 빈 칸 유지\n"+names.join(" → ");
$("inputs").oninput=()=>{notice("");snapshot();};
$("apply").onclick=()=>commit([get().map(v=>v.trim())]);
$("reset").onclick=()=>{reset();notice("");snapshot();};
$("import").onclick=()=>{
  if(busy())return;
  const raw=$("bulk").value;
  if(raw.length>220000)return notice("한 번에 220,000자 이하로 나누세요.");
  const batch=raw.replace(/\n+$/,"").split("\n").map(line=>line.split("\t").map(v=>v.trim()));
  if(commit(batch)){$("bulk").value="";$("importer").open=false;}
};
$("today").onchange=()=>{
  const error=validate(rows,$("today").value);
  if(error){$("today").value=day;return notice(error);}
  day=$("today").value;notice("");render();snapshot();
};
$("query").oninput=$("only").onchange=()=>{visible=50;render();};
$("export").onclick=()=>{
  if(!$("output").hidden){render();return;}
  $("output").hidden=false;
  $("export").textContent="결과 닫기";
  const title=app.title+(app.dated?" · 기준일 "+day:"")+" · 조회 "+shown.length+"건";
  const basis=" · 근거 표기 단위는 이 앱의 목록 번호이며 별도 인용 문서는 없음";
  const heading=shown.length===rows.length ? [title+basis,"전체 집계 (아래 목록 기준) · "+totals+" · "+app.help] : [title+basis];
  $("report").value=[...heading,...shown].join("\n\n");
  $("report").focus();
  $("report").select();
};
window.galpiWork?.onRestore(state=>{
  if(state?.v!==1||state.app!==app.id||validate(state.rows,state.day)||check(state.draft,true)||
    !Number.isInteger(state.editing)||state.editing< -1||state.editing>=state.rows.length)return false;
  rows=state.rows;
  day=state.day;
  edit(state.editing,state.draft);
  render();
  return true;
},{versions:[1]});
render();

if(window.galpi?.call){
  const granted=window.galpi.permissions;
  for(const [id,method] of Object.entries({sheet:"sheet.read",download:"sheet.write",compose:"chat.write",document:"document.propose"}))
    $(id).hidden=Array.isArray(granted)&&!granted.includes(method);
  $("send").hidden=false;
  function connect(id,task){
    $(id).onclick=async()=>{
      $(id).disabled=true;
      notice("");
      try{await task();}
      catch(e){notice(e.message+" 등록한 권한과 입력을 확인하세요.");}
      finally{$(id).disabled=false;}
    };
  }
  connect("sheet",async()=>{
    if(busy())return;
    if($("bulk").value)return notice("기존 붙여넣기 자료를 먼저 처리하세요.");
    const {rows:batch}=await window.galpi.call("sheet.read",{columns:names});
    if(batch.some(row=>row.some(cell=>/[\t\r\n]/.test(cell))))return notice("셀 내부 줄바꿈과 탭을 제거하세요.");
    $("bulk").value=batch.map(row=>row.join("\t")).join("\n");
    $("importer").open=true;
    notice("선택한 행을 검토하고 일괄 추가하세요. 추가 전에는 저장되지 않습니다.");
  });
  connect("download",()=>window.galpi.call("sheet.write",{rows:table,types:[...cols.map(c=>c.kind==="date"?"date":["won","amount","positive","signed"].includes(c.kind)?"number":"text"),"text","text","number"]}));
  connect("compose",()=>window.galpi.call("chat.write",{text:$("report").value}));
  connect("document",()=>{
    const escape=value=>value.replace(/[\r\n]+/g," ").replace(/[\\`*_{}[\]()<>#!|~]/g,"\\$&");
    const heading=$("report").value.split("\n\n").slice(0,shown.length===rows.length?2:1);
    const lines=["## "+escape(heading[0]),"",...(heading[1]?[escape(heading[1]),""]:[]),
      "| 항목 | 판정 | 검토 결과 |","| --- | --- | --- |"];
    for(const row of table.slice(1)){
      const cells=names.map((name,i)=>row[i]?name+" "+row[i]:"").filter(Boolean);
      lines.push("| "+["목록 "+row.at(-1)+" · "+cells.join(" / "),row.at(-3),row.at(-2)].map(escape).join(" | ")+" |");
    }
    return window.galpi.call("document.propose",{action:"create",title:app.title,markdown:lines.join("\n")});
  });
}
