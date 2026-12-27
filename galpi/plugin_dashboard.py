"""Intranet web apps share the connector dashboard's same-origin transport and UI helpers."""

WEB_CSS = """
#manager-heading{margin-bottom:12px}
#web-editor>article,#web-tester{width:100%}
#web-panel textarea{display:block;width:100%;resize:vertical;min-height:86px;background:var(--card);
  color:inherit;border-radius:9px;padding:8px 12px;border:1px solid var(--line);font:inherit;margin:4px 0}
#web-panel input,#web-panel textarea{word-break:normal}
#web-panel .web-api{display:grid;gap:8px;align-items:end;margin-top:10px;background:var(--bg);
  padding:10px;border-radius:12px;grid-template-columns:90px minmax(0,1fr) minmax(0,1.3fr) minmax(0,1fr) auto}
.web-api button{margin:4px 0}
#web-apis:empty+small{margin-top:6px}
#web-summary dd{white-space:pre-line}
#web-tester{display:block;margin-top:12px}
#web-tester .fields:empty{display:none}
#web-panel .fields label,#web-panel .web-api label{min-width:0}
@media(max-width:960px){#web-panel .web-api{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media(max-width:750px){
 #web-list{max-height:170px;overflow:auto}
 #web-panel textarea{font-size:16px}
 #web-panel .web-api{grid-template-columns:1fr}
}
"""

WEB_PANEL = """
<div id="web-panel" class="connector-grid" hidden>
<aside>
<div class="line split"><h2>내부 웹앱 <span id="web-count"></span></h2>
<button id="web-new">＋ 새 웹앱</button></div>
<div id="web-list"></div>
<button class="secondary" id="web-refresh">목록 새로고침</button>
</aside>
<div>
<article id="web-detail" hidden>
<div class="line split"><h2 id="web-title" tabindex="-1"></h2><span id="web-status"></span></div>
<p id="web-entry"></p>
<p id="web-managed" hidden>서버 설정 파일로 관리하는 웹앱입니다. 이 화면에서는 등록 정보만 확인할 수 있습니다.</p>
<div id="web-actions">
<div class="line">
<button id="web-enable">활성화</button><button id="web-pause">중지</button>
<button id="web-modify" class="secondary">수정</button><button id="web-delete" class="delete">삭제</button>
</div>
<div class="block"><h3>연결 시험</h3>
<small>앱과 정적 파일을 확인합니다. 필요하면 등록한 GET 요청을 함께 시험하세요. 업무용 POST 요청은 실행하지 않습니다. 시험 중에도 활성 앱은 계속 사용할 수 있습니다.</small>
<form id="web-tester" autocomplete="off">
<fieldset id="web-credentials" class="fields">
<label>시험 계정 아이디<input id="web-username" autocomplete="off" maxlength="2048" required></label>
<label>시험 계정 비밀번호<input id="web-password" type="password" maxlength="2048" autocomplete="new-password" required></label>
<small class="span">시험용 계정으로 로그인합니다. 입력한 인증정보는 이 시험에만 사용합니다.</small>
</fieldset>
<label id="web-probe-box">시험할 GET 요청 (선택)<select id="web-probe"></select></label>
<div id="web-query" class="fields"></div>
<div class="line end"><button type="submit" id="web-test">연결 시험</button></div>
</form></div></div>
<div id="web-error" class="error"></div>
<div class="block"><h3>등록 정보</h3><dl id="web-summary"></dl></div>
</article>

<form id="web-editor" autocomplete="off" hidden><article>
<h2 id="web-heading" tabindex="-1"></h2>
<div class="fields">
<label class="span">웹앱 이름<input id="web-name" required maxlength="128"></label>
<label class="span">시작 주소<input id="web-url" type="url" pattern="https://.+" required maxlength="2048" placeholder="https://office.internal:8443/desk">
<small>사용자가 플러그인을 등록할 때 입력할 주소입니다. 인증정보와 조회 조건은 제외하세요.</small></label>
<label>내부 IP 주소<input id="web-ip" required maxlength="64" placeholder="내부 서버의 고정 IP"></label>
<label>서버 인증서 확인<select id="web-trust">
<option value="system">시스템 신뢰 인증서</option><option value="server">갈피 서버에 등록한 인증서</option>
<option value="pem">기관 CA 인증서 직접 입력</option></select></label>
<small id="web-hosts" class="span" hidden></small>
<label id="web-ca-box" class="span" hidden>기관 CA 인증서 (PEM)
<textarea id="web-ca" rows="4" spellcheck="false" placeholder="-----BEGIN CERTIFICATE-----"></textarea>
<small>공개 인증서만 붙여 넣으세요. 개인 키는 입력하지 마세요.</small></label>
</div>

<div class="block">
<label>로그인 방식<select id="web-login"><option value="none">로그인 없음</option>
<option value="bearer">Bearer 토큰</option><option value="cookie">세션 쿠키</option></select></label>
<fieldset id="web-login-fields" hidden disabled>
<legend>사용자별 로그인</legend>
<small>실제 계정 정보 대신 서비스가 사용하는 요청 필드 이름과 응답 형식을 지정하세요.</small>
<div class="fields">
<label>로그인 경로<input id="web-login-path" required maxlength="2048" placeholder="/login"></label>
<label>로그인 요청 형식<select id="web-encoding"><option value="json">JSON</option><option value="form">폼 데이터</option></select></label>
<label>아이디 필드 이름<input id="web-username-field" required maxlength="128"></label>
<label>비밀번호 필드 이름<input id="web-password-field" required maxlength="128"></label>
<label id="web-token-box" class="span">응답 토큰 경로<input id="web-token-field" maxlength="128" placeholder="session.access"></label>
<label id="web-cookie-box" class="span">쿠키 이름<input id="web-cookie-name" maxlength="128" placeholder="session_id"></label>
</div>
</fieldset></div>

<div class="block"><h3>허용 경로</h3>
<small>시작 주소와 같은 서버·포트의 경로만 입력합니다. 별도 파일이나 API가 없는 앱은 비워 두세요.</small>
<label>정적 파일 경로 (한 줄에 하나)<textarea id="web-assets" rows="3" spellcheck="false" placeholder="/client.js&#10;/style.css"></textarea></label>
<div class="line split"><b>허용할 API</b><button type="button" id="web-add-api" class="secondary">＋ API 추가</button></div>
<div id="web-apis"></div>
<small>조회 조건은 허용할 변수 이름만 쉼표로 구분하세요. POST 요청을 보낼 때는 사용자가 내용을 확인하고 승인합니다.</small></div>

<div class="block"><label>이용 대상<select id="web-audience">
<option value="selected">사용자·기관 선택</option><option value="all">전체 사용자</option></select></label>
<div id="web-targets"><p>선택한 사용자 또는 기관에 소속된 사용자가 이용할 수 있습니다.</p>
<div class="fields"><fieldset><legend>기관</legend><div class="options choices" id="web-orgs"></div></fieldset>
<fieldset><legend>사용자</legend><input type="search" id="web-filter" placeholder="사용자 찾기" aria-label="웹앱 사용자 찾기">
<div class="options choices" id="web-users"></div></fieldset></div></div></div>
<div class="block"><small>저장하면 중지 상태가 됩니다. 연결 시험을 마친 뒤 활성화하세요.</small>
<div class="line end"><button type="button" class="secondary" id="web-cancel">취소</button>
<button type="submit" id="web-save">저장</button></div></div>
</article></form></div></div>
"""

WEB_SCRIPT = r"""
(function webApps() {
  const get = id => el('web-'+id);
  const value = id => get(id).value.trim();
  const editor = get('editor'), tester = get('tester'), probe = get('probe');
  const loginTypes = {none:'로그인 없음', bearer:'Bearer 토큰', cookie:'세션 쿠키'};
  const trustTypes = {system:'시스템', server:'갈피 서버 설정', pem:'기관 CA 인증서'};
  let items = [], options, active;

  function panel(web) {
    const title = web ? '내부 웹앱' : 'API·MCP 커넥터';
    el('manager-heading').textContent = title;
    el('source-tab').setAttribute('aria-pressed', String(!web));
    get('tab').setAttribute('aria-pressed', String(web));
    el('source-panel').hidden = el('network').hidden = web;
    get('panel').hidden = get('network').hidden = !web;
  }
  el('source-tab').onclick = () => {
    if (!get('panel').hidden) change(() => {
      tester.reset();
      editor.reset();
      dirty = false;
      panel(false);
      focusPanel();
    });
  };
  get('tab').onclick = () => {
    if (get('panel').hidden) change(() => {
      if (!form.hidden) show(current.id ? current : data.items[0]);
      panel(true);
      get('detail').hidden = editor.hidden = true;
      get('new').disabled = true;
      get('list').replaceChildren();
      sendWeb('list');
    });
  };

  function appStatus(item) {
    return item.enabled && item.error ? node('span','활성 · 최근 시험 실패','badge bad') : status(item);
  }

  function renderList() {
    const list = get('list');
    list.replaceChildren();
    get('count').textContent = items.length;
    if (!items.length) list.append(node('div','등록한 내부 웹앱이 없습니다.','empty'));
    for (const item of items) {
      const c = item.config;
      const button = actionButton('', () => change(() => view(item)), 'connection');
      const row = node('div','','line split');
      row.append(node('b',c.name), appStatus(item));
      button.append(row, node('small',loginTypes[c.login?.type || 'none']+' · API '+(c.apis?.length || 0)+'개'+
        (item.managed?' · 서버 설정':'')));
      if (item.id === active?.id) button.setAttribute('aria-current','true');
      list.append(button);
    }
  }

  function display(item, editing) {
    tester.reset();
    get('query').replaceChildren();
    active = item;
    dirty = false;
    renderList();
    editor.hidden = !editing;
    get('detail').hidden = editing;
    const title = get(editing ? 'heading' : 'title');
    title.textContent = editing ? (item ? '웹앱 수정' : '새 웹앱 등록') : item.config.name;
    title.focus({preventScroll:true});
    if (title.getBoundingClientRect().top < 30 || title.getBoundingClientRect().bottom > innerHeight)
      title.scrollIntoView({block:'center'});
  }
  const path = address => address ? new URL(address).pathname : '';
  function view(item) {
    if (!item) return editApp();
    display(item, false);
    const c = item.config, login = c.login, apis = c.apis || [];
    get('entry').textContent = c.url;
    get('status').replaceChildren(appStatus(item));
    get('managed').hidden = !item.managed;
    get('actions').hidden = !!item.managed;
    get('enable').hidden = !!item.enabled;
    get('enable').disabled = !item.tested || !!item.error;
    get('pause').hidden = !item.enabled;
    get('error').textContent = item.enabled && item.error
      ? '최근 연결 시험에 실패했습니다. 앱은 활성 상태를 유지합니다. '+item.error
      : item.error || '';
    get('credentials').hidden = get('credentials').disabled = !login;
    probe.replaceChildren(new Option('앱과 정적 파일만 확인',''));
    for (const op of apis) if (op.method==='GET')
      probe.add(new Option(op.label+' · '+path(op.endpoint), op.endpoint));
    get('probe-box').hidden = probe.length===1;
    const target = get('summary');
    target.replaceChildren();
    const line = (label,text) => { if (text) target.append(node('dt',label),node('dd',text)); };
    line('내부 IP', c.ip);
    line('인증서', trustTypes[c.trust]);
    line('로그인', login ? loginTypes[login.type]+' · '+login.encoding+' · '+path(login.endpoint) : loginTypes.none);
    if (login) {
      line('요청 항목',login.username_field+' · '+login.password_field);
      line(login.type==='bearer'?'토큰 경로':'쿠키 이름',login.token_field || login.cookie_name);
    }
    line('정적 파일', (c.assets || []).map(path).join('\n'));
    line('허용 API', apis.map(op=>op.method+' '+path(op.endpoint)+' · '+op.label+
      (op.query?.length ? ' ('+op.query.join(', ')+')' : '')).join('\n'));
    line('이용 대상', [(c.orgs || []).join(', '), names(c.users || [],options.accounts)].filter(Boolean).join(' · ') || '전체 사용자');
  }

  function addApi(op={}) {
    const row = node('div','','web-api');
    const controls = {
      method:selectField({GET:'GET',POST:'POST'},op.method),
      label:textField(op.label,128,'업무 목록'),
      endpoint:textField(path(op.endpoint),2048,'/api/tasks'),
      query:textField(op.query?.join(', '),2048,'q, year')
    };
    const labels = {method:'방식',label:'표시 이름',endpoint:'API 경로',query:'조회 변수 (선택)'};
    for (const [key,input] of Object.entries(controls)) {
      input.required = key!=='query';
      input.dataset.key = key;
      row.append(labelled(labels[key],input));
    }
    row.append(actionButton('행 삭제', () => {
      row.remove();
      dirty = true;
      get('add-api').focus();
    },'delete'));
    get('apis').append(row);
    return controls.label;
  }

  function sections() {
    const login = value('login'), trust = value('trust');
    get('login-fields').hidden = get('login-fields').disabled = login==='none';
    get('token-box').hidden = login!=='bearer';
    get('cookie-box').hidden = login!=='cookie';
    get('token-field').required = login==='bearer';
    get('cookie-name').required = login==='cookie';
    get('ca-box').hidden = trust!=='pem';
    get('ca').required = trust==='pem';
    get('hosts').hidden = trust!=='server';
    get('targets').hidden = value('audience')==='all';
  }
  function audience(key, entries, selected=[]) {
    const missing = selected.filter(id=>!entries.some(([option])=>option===id));
    choices('web-'+key,[...entries, ...missing.map(id=>[id,'등록 해제됨 · 선택을 해제하세요 ('+id.slice(0,8)+')'])],selected);
  }
  function editApp(item) {
    display(item,true);
    editor.reset();
    const c = item?.config || {}, login = c.login;
    const defaults = {
      name:c.name, url:c.url, ip:c.ip, trust:c.trust || 'system', ca:c.ca_pem,
      login:login?.type || 'none', 'login-path':path(login?.endpoint), encoding:login?.encoding || 'json',
      'username-field':login?.username_field || 'username', 'password-field':login?.password_field || 'password',
      'token-field':login?.token_field || 'access_token', 'cookie-name':login?.cookie_name,
      assets:(c.assets || []).map(path).join('\n'),
      audience:!item || c.orgs?.length || c.users?.length ? 'selected' : 'all'
    };
    for (const [id,v] of Object.entries(defaults)) get(id).value = v ?? '';
    get('hosts').textContent = options.server_hosts.length ?
      '등록한 서버와 IP가 일치해야 합니다. '+options.server_hosts.join(', ') : '갈피 서버에 등록한 인증서가 없습니다.';
    get('apis').replaceChildren();
    for (const op of c.apis || []) addApi(op);
    audience('orgs',options.orgs.map(org=>[org,org]),c.orgs);
    audience('users',Object.entries(options.accounts),c.users);
    get('cancel').hidden = !item && !items.length;
    sections();
  }

  function appConfig() {
    const entry = value('url');
    let origin;
    function endpoint(raw) {
      let url;
      try { url = new URL(raw, origin); } catch { /* Show a single path-format hint below. */ }
      if (!url || !raw || url.protocol!=='https:' || url.username || url.password ||
          (origin && url.origin!==origin) || /[\\\s?#]/.test(raw) || raw.startsWith('//') ||
          /(^|\/)\.{1,2}(\/|$)/.test(raw))
        throw Error('시작 주소와 같은 HTTPS 서버의 경로를 입력하세요. 인증정보와 조회 조건은 제외하세요.');
      return url.href;
    }
    const c = {name:value('name'), url:endpoint(entry), ip:value('ip'), trust:value('trust')};
    origin = new URL(c.url).origin;
    if (c.trust==='pem') {
      c.ca_pem = value('ca');
      if (!c.ca_pem.includes('-----BEGIN CERTIFICATE-----') || c.ca_pem.includes('PRIVATE KEY'))
        throw Error('기관 CA의 공개 인증서만 PEM 형식으로 입력하세요.');
    }
    const type = value('login');
    if (type!=='none') {
      c.login = {type, endpoint:endpoint(value('login-path')), encoding:value('encoding'),
        username_field:value('username-field'), password_field:value('password-field')};
      if (type==='bearer') c.login.token_field = value('token-field');
      else c.login.cookie_name = value('cookie-name');
    }
    c.assets = value('assets').split('\n').map(v=>v.trim()).filter(Boolean).map(endpoint);
    c.apis = [...get('apis').children].map(row=>{
      const read = key => row.querySelector('[data-key='+key+']').value.trim();
      const query = read('query').split(/[,\s]+/).filter(Boolean);
      return {label:read('label'), method:read('method'), endpoint:endpoint(read('endpoint')), query};
    });
    if (value('audience')!=='all') {
      c.users = checked('web-users');
      c.orgs = checked('web-orgs');
      if (!c.users.length && !c.orgs.length) throw Error('이용할 사용자 또는 기관을 선택하세요.');
      if (c.users.some(uid=>!Object.hasOwn(options.accounts,uid)) || c.orgs.some(org=>!options.orgs.includes(org)))
        throw Error('등록이 해제된 사용자나 기관의 선택을 해제하세요.');
    }
    return c;
  }

  async function sendWeb(action, extra={}) {
    if (busy) return;
    const payload = {action:'web.'+action, ...extra};
    if (active && action!=='list') Object.assign(payload,{id:active.id,revision:active.revision});
    busy = root.inert = true;
    root.setAttribute('aria-busy','true');
    notice(action==='test' ? '내부 앱 연결을 시험하고 있습니다…' : '처리하고 있습니다…');
    try {
      const {response,updated} = await post(payload);
      if (!response.ok) return notice(updated.error || '등록 정보와 권한을 다시 확인하세요.',true);
      items = updated.items;
      options = updated.options;
      const selected = items.find(row=>row.id===(updated.result?.id || active?.id)) || items[0];
      root.inert = get('new').disabled = false;
      view(selected);
      notice(updated.result?.message || '',action==='test' && !!selected?.error);
    } catch {
      notice('웹앱 처리 결과를 확인하지 못했습니다. 로그인 상태를 확인하고 목록을 새로고침하세요.',true);
    } finally {
      busy = root.inert = false;
      root.removeAttribute('aria-busy');
    }
  }

  get('new').onclick = () => change(() => editApp());
  get('modify').onclick = () => change(() => editApp(active));
  get('cancel').onclick = () => change(() => view(active || items[0]));
  get('refresh').onclick = () => change(() => sendWeb('list'));
  get('add-api').onclick = () => {dirty = true; addApi().focus();};
  for (const key of ['login','trust','audience']) get(key).onchange = sections;
  get('filter').oninput = event => {
    const query = event.target.value.toLocaleLowerCase().trim();
    for (const label of get('users').querySelectorAll('label'))
      label.hidden = !label.textContent.toLocaleLowerCase().includes(query);
  };
  editor.oninput = event => { if (event.target!==get('filter')) dirty=true; };
  editor.onsubmit = event => {
    event.preventDefault();
    let config;
    try { config=appConfig(); } catch (error) { return notice(error.message,true); }
    if (active?.enabled && !confirm('저장하면 다시 시험하고 활성화할 때까지 웹앱 이용이 중지됩니다. 저장할까요?')) return;
    sendWeb('save',{config});
  };
  probe.onchange = () => {
    get('query').replaceChildren();
    const op = active.config.apis.find(api=>api.method==='GET' && api.endpoint===probe.value);
    for (const key of op?.query || []) {
      const input = textField('',2048,'선택 사항');
      input.dataset.key = key;
      get('query').append(labelled(key,input));
    }
  };
  tester.onsubmit = event => {
    event.preventDefault();
    const trial = {};
    if (active.config.login)
      trial.credentials = {username:get('username').value,password:get('password').value};
    if (probe.value) {
      const url = new URL(probe.value);
      for (const input of get('query').querySelectorAll('input'))
        if (input.value) url.searchParams.append(input.dataset.key,input.value);
      trial.probe_url = url.href;
    }
    tester.reset();
    get('query').replaceChildren();
    sendWeb('test',trial);
  };
  get('enable').onclick = () => sendWeb('enable');
  get('pause').onclick = () => sendWeb('pause');
  get('delete').onclick = () => {
    if (confirm('내부 웹앱 설정을 삭제할까요? 이 주소를 사용하는 플러그인에 영향을 줍니다.')) sendWeb('delete');
  };
})();
"""
