"""Offline operator guide and government WORKS tab, served under the dashboard CSP."""
from html import escape

STEPS = [
    ("이관 전에 확인할 것", "기관 최고 관리자가 정부용 Developers Console에서 권한 위임 앱을 등록하고 이용자 범위를 제한합니다. 검증용 알파와 운영 앱을 구분합니다. 메일 조회에는 mail.read, 요청·독촉 발송에는 mail이 필요합니다. 주소록 contact.read는 공급사가 해당 환경에서 지원한다고 확인한 경우에만 추가합니다. 일반 앱의 user·directory는 개인 주소록과 다릅니다."),
    ("망·서버와 계정 준비", "가이드 4~6쪽에서 해당 환경의 인증·API 호스트와 승인된 세 IP를 확인합니다. 모든 노드에서 목적지 세 곳의 TCP 443, TLS 1.2 이상, 인증서 체인과 시각 동기화를 확인합니다. API 방식에는 SMTP나 봇 수신 포트가 필요하지 않습니다. 기관 로그인과 관리자 소속을 확인하고 회원용 DB에 메일 취합·커넥터 스키마를 적용합니다."),
    ("서버에 비밀과 본인 매핑 등록", "설치 관리자가 GALPI_CONNECTORS_MODE=closed 및 GALPI_WORKS_GOV_FILE의 절대 경로를 설정합니다. 설치 문서의 예시에 따라 원점, 암호화 키, 앱별 서버 주소·IP, Client ID, 서비스 계정과 비밀 파일 참조를 등록합니다. 사용자별 workspace와 검증된 메일 주소를 일대일로 매핑합니다. 모든 노드에 동일한 설정을 배치하고 환경변수를 바꾼 뒤 재시작합니다. 개인 키와 Client Secret은 이 화면에 붙여넣지 마세요."),
    ("시험과 활성화", "알파 프로필을 선택하고 표시된 호스트와 기관을 대조합니다. 시험 계정 한 명부터 선택하세요. 연결 시험은 RSA 서명과 두 호스트의 TLS를 세 IP에서 각각 확인합니다. 메일을 읽거나 발송하지 않습니다. 5분 안에 시험한 설정을 적용합니다. 설정 변경은 개인 연결을 해제합니다. 실패하면 기존 적용본이 유지됩니다."),
    ("사용자와 함께 확인", "허용한 사용자가 자료 취합에서 네이버웍스 연결에 동의하면 본인 토큰과 안 읽은 메일 수 응답을 확인합니다. 보낸 요청 메일을 선택하고 합성 회신의 일반 첨부를 확인합니다. 대용량 링크는 원본 파일로 직접 등록하세요. 발송은 별도 동의 후 수신처와 내용을 검토하고 발송 버튼을 눌러야 합니다. 202는 접수 결과이며 수신 완료 여부는 별도로 확인합니다."),
    ("회의 녹취록 준비", "가이드 45쪽의 AI노트 바로가기는 타 제품 전용입니다. 클로바노트 녹취 API 제공 조건은 별도 확인이 필요합니다. 공급사에서 본인 위임과 경로를 확인한 뒤 기관 OIDC, ainote.read, 승인된 API 경로를 별도 등록합니다. 기관 연결에서 클로바노트와 workspaceId, 허용 모델·사용자를 지정하고 시험·적용하세요. 사용자가 직접 연결해 회의를 미리 보고 선택한 녹취록만 첨부합니다. 미지원 시 내려받은 TXT를 첨부하세요."),
    ("운영 전환과 중지", "알파 검증 후 운영 프로필로 다시 시험·적용하고 사용자도 다시 연결합니다. 환경이 바뀌면 기존 취합의 요청 메일을 재선택하세요. 전출·키 교체 전 사용을 중지하고 위임 앱 권한도 공급사에서 회수합니다. 이미 발급된 토큰은 만료 전까지 유효할 수 있습니다. 키 재발행 시 기존 키가 무효가 되므로 모든 노드를 함께 교체하고 재시험합니다."),
    ("장애와 복구", "프로필 누락은 설정 경로·파일 권한·계정 소속, TLS 오류는 방화벽·인증서·시각, 인증 거부는 앱 유형·사용자 범위·권한·키를 확인합니다. 429는 재시도 대기 후 확인하고 발송 결과가 불명확하면 보낸메일함부터 대조하세요. 사용 중지 후 이전 승인 프로필을 다시 시험·적용할 수 있습니다. 감사 기록에서 시각과 적용 판을 확인하세요."),
]

EXAMPLE = """{
  "origin": "https://work.example.test",
  "key": "<서버 전용 Fernet 키>",
  "profiles": [{
    "org": "예시기관", "ref": "mail-alpha", "environment": "alpha",
    "auth_host": "auth.example.test", "api_host": "api.example.test",
    "ips": ["10.77.22.11", "10.77.22.12", "10.77.22.13"],
    "client_id": "<위임 앱 Client ID>",
    "service_account": "service@example.test",
    "secret_file": "client.secret", "private_key_file": "signing.pem",
    "permissions": ["mail.read"],
    "members": {"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa": "staff@example.test"}
  }]
}"""

CSS = """
#works-panel{max-height:none;overflow:visible}
#works-panel article,#works-panel aside{padding:20px}
#works-panel h2{margin:0 0 10px;font-size:18px}
#works-panel label{display:flex;align-items:center;padding:5px 0}
#works-panel details{line-height:1.7;margin-top:10px}
#works-panel summary{cursor:pointer;font-weight:650}
#works-panel button:disabled{opacity:.5}
#works-users,#works-audit{max-height:240px;overflow:auto}
#works-report:not(:empty){padding:12px;background:var(--bg);border-radius:10px;margin:12px 0}
#works-panel pre{white-space:pre-wrap;overflow-wrap:anywhere;padding:14px;background:var(--bg);font-size:13px}
#works-panel .bad{color:var(--bad)}
#works-panel .ok{color:var(--ok)}
#works-panel small{display:block;overflow-wrap:anywhere}
"""

HTML = """
<section id="works-panel" hidden class="connector-grid">
<aside><h2>기관별 적용 현황</h2><b id="works-org"></b><p id="works-status"></p>
<button class="delete" id="works-pause" disabled>메일 사용 중지</button>
<h3 class="block">클로바노트</h3><p id="works-notes"></p>
<button class="secondary" id="works-office" hidden>기관 연결로 이동</button>
<h3 class="block">최근 기관 감사 기록</h3><div id="works-audit"></div></aside>
<article><div class="line split"><h2>자료 취합 · 정부용 메일</h2>
<button class="secondary" id="works-refresh">새로 조회</button></div>
<details id="works-guide"><summary>폐쇄망 이관 후 관리자 안내서</summary>
""" + "".join(f"<h3 class='block'>{n}. {escape(t)}</h3><p>{escape(body)}</p>"
              for n,(t,body) in enumerate(STEPS,1)) + """
<h3 class="block">설치 관리자용 설정 예시</h3>
<p>아래 주소와 계정은 가상 값입니다. 서버의 전용 디렉터리에 설정과 비밀 파일을 권한 0600으로 저장하세요. key는 설치 시 한 번 생성한 Fernet 키를 모든 노드에서 동일하게 유지합니다. 서버 파일명은 경로 없이 지정합니다. 사설 CA는 ca_file에 PEM 파일명을 추가합니다.</p>
<pre>""" + escape(EXAMPLE) + """</pre>
<p>알파 검증 후 profiles에 별도 운영 앱을 추가하고 ref를 구별하세요. environment는 production으로 지정합니다. permissions에 필요한 경우에만 mail 또는 contact.read를 추가합니다. 회원 계정의 workspace는 클로바노트의 workspaceId와 다릅니다.</p>
<p>서비스와 같은 환경에서 다음 명령으로 비밀값을 표시하지 않고 파일과 서명을 검사합니다. 실제 서비스 원점으로 바꿔 실행하세요.</p>
<pre>python -m galpi.connector_install --origin https://work.example.test</pre>
<p>worksProfiles와 worksAccounts 수가 계획과 일치하고 unmappedProfiles가 0인지 확인합니다. 기관 통합 로그인에는 가입용 SMTP 설정이 필요하지 않습니다.</p>
<small>근거 자료 · 정부 네이버웍스 API 연계 가이드 4~19쪽, 38~39쪽, 45쪽, 66~73쪽, 76쪽</small></details>
<p id="works-warning" class="bad"></p>
<fieldset class="block" id="works-fields" disabled><legend>1. 승인된 앱과 접속 환경</legend>
<select aria-label="정부용 앱 프로필" id="works-profile"></select><small id="works-hosts"></small>
<h3 class="block">2. 사용 범위</h3><div id="works-permissions"></div>
<small>발송과 주소록은 사용자 동의를 각각 받습니다. 권한이 없는 항목은 선택할 수 없습니다.</small>
<h3 class="block">3. 본인 메일을 연결할 사용자</h3><div id="works-users"></div>
<div class="line block"><button id="works-test" class="secondary">연결 시험</button>
<button id="works-apply" disabled>저장 및 활성화</button></div></fieldset>
<div role="status" id="works-report"></div>
<small>연결 시험은 서명과 TLS를 확인합니다. 앱 인증과 본인 메일 조회는 사용자 연결 시 확인합니다.</small>
</article></section>
"""

SCRIPT = r"""
if(data.worksAdmin&&!data.marketOnly){
  const w=id=>el('works-'+id);
  let state,proof='',timer;
  const invalidate=()=>{clearTimeout(timer);proof='';w('apply').disabled=true;w('report').textContent='';};
  function report(text,failed=false){
    w('report').className=failed?'bad':'ok';w('report').textContent=text;
  }
  async function run(task){
    if(busy)return;
    busy=root.inert=true;notice();
    try{await task();}catch(e){invalidate();report(e.message,true);}
    finally{busy=root.inert=false;}
  }
  async function request(action,body={}){
    const {response,updated}=await post({action:'works.'+action,...body});
    if(!response.ok)throw Error(updated.error||'관리자 권한과 연결 상태를 확인하세요.');
    return updated;
  }
  function audit(rows){
    w('audit').replaceChildren(...rows.map(r=>node('p',new Date(r.at*1000).toLocaleString('ko-KR')+' · '+r.action+' · '+r.name+' · '+r.revision+'판 · '+r.detail)));
  }
  function box(id,key,label,checked,disabled){
    const row=node('label'), input=node('input');
    input.type='checkbox';input.value=key;input.checked=checked;input.disabled=disabled;
    row.append(input,node('span',label));w(id).append(row);
  }
  function draw(){
    invalidate();w('users').replaceChildren();w('permissions').replaceChildren();w('hosts').textContent='';
    const p=state.profiles.find(p=>p.ref===w('profile').value);if(!p)return;
    const same=p.ref===state.ref;
    w('hosts').textContent=p.token+' · '+p.api+' · '+(p.ca?'기관 인증서':'시스템 인증서');
    for(const [key,label] of [['mail.read','메일 조회·회신 취합'],['mail','요청·독촉 메일 발송'],['contact.read','주소록 읽기']]){
      const ok=p.allowed.includes(key);
      box('permissions',key,label+(ok?'':' · 별도 승인 필요'),key==='mail.read'||(ok&&same&&state.permissions.includes(key)),!ok||key==='mail.read');
    }
    for(const [id,label] of Object.entries(p.users))box('users',id,label,same&&state.users.includes(id),false);
    if(!Object.keys(p.users).length)w('users').textContent='매핑한 계정의 첫 로그인을 확인하세요.';
  }
  async function load(){
    invalidate();w('fields').disabled=w('pause').disabled=true;
    state=await request('list');dirty=false;
    w('org').textContent=state.org;
    w('status').textContent=(state.blocked?'설정 변경 · 재시험 필요':state.enabled?'사용 중':state.revision?'중지':'미등록')+
      (state.ref?' · '+state.ref+' · '+state.revision+'판':'');
    if(state.enabled&&!state.blocked)w('status').textContent+=' · 대상 '+state.users.length+'명 중 개인 연결 '+state.linked+'명';
    w('notes').textContent=state.clova.map(c=>c.name+' · '+(!c.enabled?'중지':c.verified?'사용자 조회 확인':'개인 위임 대기')).join(', ')||'기관 연결에서 별도 설정하세요.';
    w('office').hidden=!data.office;
    w('pause').disabled=!state.enabled;audit(state.audit);
    const missing=!state.profiles.length;
    w('warning').textContent=state.error||(missing?'설치 관리자가 정부용 앱과 본인 계정 매핑을 먼저 등록해야 합니다.':'');
    if(missing)w('guide').open=true;
    w('profile').replaceChildren(...state.profiles.map(p=>new Option((p.environment==='alpha'?'알파':'운영')+' · '+p.ref,p.ref,false,p.ref===state.ref)));
    w('fields').disabled=missing;draw();
  }
  const selected=id=>Array.from(w(id).querySelectorAll(':checked'),x=>x.value);
  const body=()=>({ref:w('profile').value,revision:state.revision,permissions:selected('permissions'),users:selected('users')});
  w('fields').onchange=e=>{dirty=true;invalidate();if(e.target===w('profile'))draw();};
  w('test').onclick=()=>run(async()=>{
    invalidate();if(!selected('users').length)throw Error('대상 사용자를 선택하세요.');
    report('세 경로의 인증서와 서버 연결을 확인하고 있습니다…');
    const r=await request('test',body());audit(r.audit);
    report(r.message+(r.ok?' · 5분 안에 적용하세요.':' 기존 적용본은 유지됩니다.'),!r.ok);
    if(r.ok){proof=r.proof;w('apply').disabled=false;timer=setTimeout(()=>{invalidate();report('시험이 만료되었습니다.',true);},300000);}
  });
  w('apply').onclick=()=>run(async()=>{
    if(!proof||!confirm(w('profile').selectedOptions[0].text+' 설정을 적용할까요? 기존 개인 연결이 해제됩니다.'))return;
    await request('apply',{...body(),proof});await load();report('활성화했습니다. 사용자가 자료 취합에서 본인 메일을 연결해야 합니다.');
  });
  w('pause').onclick=()=>run(async()=>{
    if(!confirm('기관 메일 사용을 중지하고 개인 연결을 해제할까요?'))return;
    await request('pause',{revision:state.revision});await load();report('기관 메일 연결을 중지했습니다.');
  });
  w('office').onclick=()=>el('office-tab').click();
  w('refresh').onclick=()=>change(()=>run(load));
  w('tab').hidden=false;
  registerPanel('works','정부 네이버웍스',()=>run(load),invalidate);
  if(location.hash==='#works')w('tab').click();
}
"""
