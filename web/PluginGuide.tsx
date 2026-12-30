import {useEffect,useRef,useState} from "react";
import {Icon} from "./ui";
import {pluginRequest} from "./PluginService";
import {pluginPermissions} from "./pluginPermissions";
import "./pluginGuide.css";

function office(title:string,help:string){
  return {label:"업무 앱 · "+title,title,help,task:help+" 목록과 작업 중인 입력을 함께 복원해 주세요."};
}

const examples={
  "office-fund":office("예산 집행 검토","세부 사업별 배정·지출·미지급 약정액을 비교하고 초과 항목을 찾습니다."),
  "office-deadline":office("민원 처리기한 관리","익명 관리번호와 확정 기한으로 지연·임박·기한 내 처리 여부를 점검합니다."),
  "office-progress":office("사업 추진실적","지표별 목표와 실적을 비교하고 가중 달성률과 지연 과제를 확인합니다."),
  "office-minutes":office("회의 후속조치","안건별 결정과 조치, 담당 부서, 기한 및 미결 사항을 정리합니다."),
  "office-clauses":office("신구조문 대조","조문별 변경 구간을 표시하고 신설·삭제·개정 영향과 검토 상태를 관리합니다."),
  "office-series":office("통계 지표 비교","동일 지표·단위별 시계열 증감과 출처를 확인합니다."),

  html:{
    label:"준비물 체크리스트 · HTML",title:"준비물 체크리스트",
    help:"준비물을 추가·삭제하고, 항목을 체크하면 진행률이 바뀝니다. 내려받은 HTML을 그대로 미리 보세요.",
    task:"사용자가 준비물을 추가하거나 삭제하고 완료를 표시하면 전체 진행률을 보여 주세요.",
  },
  zip:{
    label:"회의 안건 정리 · ZIP",title:"회의 안건 정리",
    help:"안건과 담당자를 입력하고 순서를 바꿔 보세요. 내려받은 ZIP을 풀지 않고 등록할 수 있습니다.",
    task:"회의 안건과 담당자를 추가하고, 순서 변경·삭제 후 결과를 복사할 수 있는 일반 텍스트로 보여 주세요.",
  },
  travel:{
    label:"출장 일정·경비 정리 · HTML",title:"출장 일정·경비 정리",
    help:"출장 일정을 작성하고 직접 입력한 경비를 합산합니다.",
    task:"출장지와 일정, 항목별 금액을 입력·수정하고 합계를 확인할 수 있게 해 주세요. 지급 기준은 가정하지 마세요.",
  },
  budget:{
    label:"예산 집행 관리 · HTML",title:"예산 집행 관리",
    help:"집행 내역을 표로 정리하고 예산 잔액과 집행률을 확인합니다.",
    task:"예산과 집행 내역을 입력하고 집행액·잔액·집행률을 계산해 주세요. 항목을 수정하거나 삭제하면 결과를 갱신하세요.",
  },
  project:{
    label:"사업 일정 관리 · HTML",title:"사업 일정 관리",
    help:"사업 단계별 일정과 진행 상태를 관리합니다.",
    task:"사업 단계별 일정과 진행 상태를 기록하고 완료한 단계와 남은 업무를 한눈에 볼 수 있게 해 주세요.",
  },
  requests:{
    label:"민원 처리 현황 · HTML",title:"민원 처리 현황",
    help:"민원 처리 단계를 바꾸고 상태별 건수를 확인합니다. 가상 자료로 시험하세요.",
    task:"가상 접수번호로 민원을 등록하고 처리 단계를 변경하거나 상태별로 필터링할 수 있게 해 주세요. 개인정보는 수집하지 마세요.",
  },
  bridge:{
    label:"모두의 행정AI 연계 HTML",title:"업무 인계",
    help:"HTML을 등록한 뒤 대화에서 실행하세요. 업무 인계 예제의 일곱 기능 중 허용한 기능만 쓸 수 있습니다.",
    task:"메모를 편집하고 인계문을 작성·검토할 수 있게 해 주세요. 모두의 행정AI 연계가 없어도 직접 작성할 수 있어야 합니다. 허용된 기능을 해당 업무 단계에 연결하세요.",
  },
  url:{
    label:"내부 서비스 URL",title:"내부 업무대장 연결 설정",
    help:"관리자용 JSON 설정 예제입니다. 별도의 내부 웹앱이 필요합니다. 주소·IP·인증·권한을 실제 환경에 맞춘 뒤 연결을 시험하세요.",
    task:"본인 업무를 조회하고 수정안을 검토한 뒤 저장하는 내부 웹앱을 만들어 주세요. 예시 주소만 사용하세요.",
  },
};
type Kind=keyof typeof examples;
type Props={account:string;remote:boolean;permissions:string[]};
type Sample={filename:string;base64:string};

// Only built-in text and recognized permission names enter the clipboard.
const calls:Record<string,string>={
  "sheet.read":"await window.galpi.call('sheet.read',{columns:['사업','금액']}) → {rows:string[][]}. 1~40개 열 이름을 제시하면 사용자가 시트·행·열을 확인합니다. 오류 시 입력을 보존하세요.",
  "sheet.write":"await window.galpi.call('sheet.write',{rows,types}) → true. 머리글 포함 문자열 배열과 선택 항목 types(열 순서에 맞는 text·number·date 배열)를 보내고 XLSX·CSV는 사용자가 선택합니다. 2,001행·40열, 요청 512 KiB 이내입니다.",
  ai:"await window.galpi.call('ai', {text}) → {answer,model}. 현재 모델에 전달할 요청만 미리 보여 주세요. 최대 32,000자입니다.",
  "chat.read":"await window.galpi.call('chat.read', {}) → {messages:[{role,text}]}. 사용자가 선택한 질문과 답변만 받습니다.",
  "files.read":"await window.galpi.call('files.read', {}) → {files:[{name,version,text}]}. 선택한 첨부에서 추출한 텍스트는 합계 100,000자까지 받습니다.",
  "chat.write":"await window.galpi.call('chat.write', {text}) → true. 최대 60,000자를 대화 입력창에 넣습니다. 실제 전송은 사용자가 결정합니다.",
  "sources.read":"await window.galpi.call('sources.read', {}) → {source,title,body,version,url}. 사용자가 선택한 API·MCP 자료 한 건의 출처와 버전을 보존하세요.",
  "document.propose":'await window.galpi.call("document.propose", {action,title,markdown}) → true. "create"는 새 문서 Markdown 최대 60,000자, "edit"은 선택 영역을 바꿀 일반 텍스트 최대 4,000자로 문단 수를 유지합니다. 온편집에서 사용자 승인을 거칩니다.',
  storage:"await window.galpi.call('storage.get', {key}) → JSON 값 또는 null. await window.galpi.call('storage.set', {key,value}) → true. await window.galpi.call('storage.delete', {key}) → 삭제 여부. 사용자별로 키 1~128자, 값당 64 KiB, 전체 512 KiB입니다. 덮어쓰기와 삭제 전에 사용자에게 확인하세요.",
};
const serviceSpec=`내부 서비스 연결
- 시작 페이지, 로그인, 정적 리소스, API를 같은 HTTPS 호스트와 포트에서 제공하세요. 관리자가 각 경로와 허용한 질의 변수, 고정 사설 IP, 인증서, 이용 조직을 설정합니다.
- 로그인은 생략하거나 서버가 JSON 또는 URL 인코딩 폼 POST로 처리합니다. Bearer 토큰 또는 세션 쿠키 하나를 서버가 관리합니다. 앱에서 로그인 정보나 인증 헤더를 받거나 저장하지 마세요.
- fetch 또는 비동기 XMLHttpRequest를 사용하세요. GET은 조회 전용, POST는 사용자 확인 후 JSON 본문 64 KiB까지 가능합니다. 미리보기에서는 업무 POST가 차단됩니다. 응답은 UTF-8 JSON 또는 일반 텍스트 1 MiB 이내입니다.
- 서비스에서 계정별 권한을 확인하고 인증이 만료되면 401을 반환하세요. 리디렉션, 팝업 로그인, WebSocket, 스트리밍, 파일 전송은 지원하지 않습니다.`;

const workSpec=`작업 결과 이어가기
- 모두의 행정AI는 사용자가 직접 편집한 일반 입력란을 현재 탭에 임시저장합니다. 앱이 관리하는 목록·순서·작업 단계·계산의 원본 값은 별도로 저장하세요. window.galpiWork는 별도 권한 없이 등록 후 실행할 때만 제공되므로 미리보기와 일반 브라우저에서도 앱이 동작하도록 선택적 호출을 사용하세요.
- 앱을 시작할 때 복원 함수를 한 번 등록하세요. 형식과 버전, 각 값의 자료형·범위를 모두 확인한 뒤 상태를 적용하고 화면과 합계를 다시 그리세요. 동기 함수에서 성공 시 true, 적용할 수 없으면 변경 없이 false를 반환하세요.
  window.galpiWork?.onRestore(state => {
    if (state?.v !== 1 || !validRows(state.rows)) return false;
    rows = state.rows;
    render();
    return true;
  }, {versions: [1]});
- v는 작업 형식 번호입니다. 앱을 업데이트해도 같은 형식이면 유지하고 versions에는 실제로 복원 가능한 형식 번호만 적으세요. 이전 작업을 읽을 때 먼저 형식과 값을 검증하세요. 미완성 입력란에는 버전 간 의미와 종류가 같은 고유 id 또는 name을 유지하세요.
- 사용자가 추가·삭제·정렬·상태 변경을 마칠 때마다 화면과 입력란 초기화까지 마치고 window.galpiWork?.save({v:1, rows})를 호출하세요. rows, validRows, render는 앱에 맞게 구현하세요. 첫 실행이나 복원 중에는 저장하지 마세요.
- 임시저장은 일반 입력값과 작업 상태를 합쳐 메타데이터 포함 256 KiB 이내의 JSON 객체로 구성하세요. v는 1 이상의 정수이며 일반 입력란은 최대 128개입니다. 로그인 정보·비밀번호·토큰·개인정보·파일·원문 문서·대화·HTML·전송 대기 요청은 담지 마세요. 앱 상태에서 직접 관리하는 동적 입력과 민감한 입력은 data-galpi-private 속성으로 자동 입력 저장에서 제외하세요.
- 복원 중에는 조회·전송·제출·AI 호출·문서 생성·이벤트 재실행을 하지 마세요. 모델·대화 전환 후 앱을 다시 열어 목록과 순서, 계산 결과를 확인하고 복원한 내용에 이어서 작업할 수 있어야 합니다.
- 사용자가 모두의 행정AI 카드의 저장에서 여러 작업에 이름을 붙여 보관하고 이어서 작업에서 하나씩 엽니다. 작업이 바뀌면 새 앱 화면에서 목록과 미완성 입력이 독립적으로 복원되어야 합니다. 이를 위해 개인 저장소 권한을 요청하지 마세요. 앱 자체의 별도 저장·불러오기가 필요한 경우에만 개인 저장소 권한을 사용하세요.`;

function materials(kind:Kind,selected:string[]){
  const example=examples[kind];
  const format=kind==="url"?"내부 HTTPS 웹앱과 관리자용 경로·인증 설정 예제":
    kind==="zip"?"index.html과 모든 JS·CSS·리소스를 포함한 빌드 완료 ZIP":"CSS와 JavaScript를 포함한 UTF-8 단일 HTML";
  const scope=selected.length?selected.map(key=>pluginPermissions[key]+" ("+key+")").join(", "):"없음";
  const rules=`모두의 행정AI 앱 개발 규격 · ${example.label}
- 결과물은 ${format}입니다.
- 앱은 스크립트만 허용한 격리 화면에서 실행됩니다. 외부 CDN, 상위 화면 접근, 브라우저 저장소, 새 창을 사용하지 마세요.
- 폼 제출은 차단됩니다. type="button"과 클릭 이벤트로 처리하고 submit 이벤트에 의존하지 마세요.
- 입력란에 고유한 id와 label을 붙이세요. 민감한 입력에는 autocomplete="off"를 지정하세요. 불러온 값은 textContent 또는 value로 표시하세요.
${kind==="url"?serviceSpec:`- 외부 통신과 서버 실행 없이 동작해야 합니다. 업로드는 최대 8 MiB입니다.${kind==="zip"?" ZIP 안에서 리소스는 상대 경로로 참조하고, 압축 해제 후 24 MiB·폴더 포함 512개 이내로 구성하세요.":""}`}
모두의 행정AI 연계 권한 · ${scope}`;
  const integration=selected.length?
    `- 선택된 권한 범위에서만 사용자가 버튼을 누를 때 한 번에 하나씩 실행하세요. 화살표 오른쪽은 성공한 경우의 반환값입니다.
${selected.map(key=>"- "+calls[key]).join("\n")}
- 일반 브라우저와 미리보기에는 연계 객체가 없습니다. typeof window.galpi?.call === "function"을 확인하세요. 개인 저장소 외의 호출은 사용자 확인이 필요합니다. 취소·권한 거절·만료 시 입력을 유지하고 오류를 표시하세요. 자동으로 재시도하지 마세요.`:
    "- 모두의 행정AI 연계가 선택되지 않았습니다. window.galpi 호출 없이 동작하도록 만드세요.";
  const spec=rules+"\n"+integration+"\n\n"+workSpec;
  const prompt=`모두의 행정AI에서 사용할 ‘${example.title}’ 앱을 만들어 주세요.
${example.task}
좁은 대화 카드에서는 입력을 세로로 배치하고 전체화면에서도 쓸 수 있게 하세요. 가상 데이터만 사용하고 계정·인증키·실제 업무 자료를 넣지 마세요.
완성 파일과 함께 등록 방법, 필요한 권한, 미리보기와 실제 실행에서 각각 확인할 사항을 알려 주세요.

${spec}`;
  return {prompt,spec};
}

export function PluginGuide(props:Props){
  return <details className="pl-guide">
    <summary>외부 AI로 앱 만들기</summary>
    <GuideContent key={String(props.remote)} {...props}/>
  </details>;
}

function GuideContent({account,remote,permissions}:Props){
  const selected=Object.keys(calls).filter(key=>permissions.includes(key));
  const [choice,choose]=useState<Kind>();
  const kind=choice??(remote?"url":selected.length?"bridge":"html");
  const example=examples[kind];
  const {prompt,spec}=materials(kind,selected);
  const [notice,say]=useState("");
  const [busy,wait]=useState(false);
  const [error,fail]=useState("");
  const pending=useRef<AbortController|null>(null);
  const review=useRef<HTMLDetailsElement>(null);
  const instruction=useRef<HTMLTextAreaElement>(null);
  const contract=useRef<HTMLTextAreaElement>(null);
  useEffect(()=>()=>pending.current?.abort(),[]);
  useEffect(()=>{say("");fail("");},[prompt]);
  async function copy(task:boolean){
    fail("");say("");
    try{
      await navigator.clipboard.writeText(task?prompt:spec);
      say(task?"개발 지시문과 규격을 복사했습니다.":"개발 규격을 복사했습니다.");
    }catch{
      if(review.current)review.current.open=true;
      const field=task?instruction.current:contract.current;
      field?.focus();field?.select();
      say("선택된 내용을 직접 복사하세요.");
    }
  }
  async function download(){
    if(pending.current)return;
    const controller=new AbortController();
    pending.current=controller;
    wait(true);fail("");say("");
    try{
      const file=await pluginRequest<Sample>(account,{action:"example",kind},controller.signal);
      if(controller.signal.aborted)return;
      const bytes=Uint8Array.from(atob(file.base64),c=>c.charCodeAt(0));
      const link=document.createElement("a");
      link.href=URL.createObjectURL(new Blob([bytes],{type:"application/octet-stream"}));
      link.download=file.filename;
      link.click();
      setTimeout(()=>URL.revokeObjectURL(link.href),30000);
      say("예제 내려받기를 시작했습니다.");
    }catch{
      if(!controller.signal.aborted)fail("예제를 내려받지 못했습니다. 다시 시도하세요.");
    }finally{pending.current=null;wait(false);}
  }
  return <div className="pl-guide-body">
    <label className="pl-field">예제 유형
      <select aria-label="예제 유형" disabled={busy} value={kind} onChange={e=>choose(e.target.value as Kind)}>
        {Object.entries(examples).map(([value,entry])=><option key={value} value={value}>{entry.label}</option>)}
      </select>
    </label>
    <div className="pl-guide-example">
      <b>{example.title}</b>
      <p>{example.help}</p>
      <button type="button" className="pl-link" disabled={busy} onClick={()=>void download()}>
        <Icon name="download" size={16}/>예제 내려받기
      </button>
      {kind.startsWith("office-")?<small>기본 기능은 권한 없이 실행됩니다. 파일 입출력·대화 전달·온편집은 해당 권한을 선택하세요. HTML을 등록한 뒤 카드의 저장으로 목록과 작성 중인 항목을 보관하세요. 개인정보는 입력하지 마세요.</small>:kind!=="bridge"&&kind!=="url"&&<small>일반 입력은 자동으로 복원합니다. 목록과 계산 결과도 필요하면 개발 지시문의 galpiWork.save와 onRestore를 적용하고, 두 작업을 번갈아 열어 확인하세요.</small>}
    </div>
    <p>지시문에는 선택한 권한과 작업 결과 복원 규격이 포함됩니다. 외부 AI에 붙여넣고 업무 내용만 바꿔 요청하세요.</p>
    <small>{selected.length?"선택한 권한 · "+selected.map(key=>pluginPermissions[key]).join(", "):
      "선택한 권한 없음 · 연계를 원하면 등록 화면에서 권한을 먼저 고르세요."}</small>
    <div className="pl-guide-buttons">
      <button type="button" className="secondary" onClick={()=>void copy(true)}><Icon name="copy" size={15}/>개발 지시문 복사</button>
      <button type="button" className="secondary" onClick={()=>void copy(false)}><Icon name="copy" size={15}/>개발 규격 복사</button>
    </div>
    {notice&&<small role="status">{notice}</small>}
    {error&&<small role="alert">{error}</small>}
    <details ref={review}>
      <summary>복사할 내용 확인</summary>
      <label className="pl-field">개발 지시문<textarea ref={instruction} aria-label="개발 지시문" readOnly value={prompt} rows={5}/></label>
      <label className="pl-field">개발 규격<textarea ref={contract} aria-label="개발 규격" readOnly value={spec} rows={5}/></label>
    </details>
    <small>실제 업무 자료나 인증정보는 외부 AI에 보내지 마세요.</small>
  </div>;
}
