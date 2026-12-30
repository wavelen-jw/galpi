"""Operator-only closed network panel. Combined with the dashboard's hashed local script."""
CSS = """
#office-panel{align-items:start;max-height:none;overflow:visible}
#office-form{display:block}
#office-panel .block{padding-top:14px;margin-top:14px}
#office-panel article{padding:20px}
#office-panel h2{font-size:18px;margin:0}
#office-panel label{min-width:0}
#office-panel select,#office-panel input:not([type=checkbox]){margin:5px 0 0;width:100%;min-width:0}
#office-panel .options{display:flex;flex-wrap:wrap;gap:0 12px}
#office-panel .options label{display:flex;align-items:center;gap:6px}
#office-panel input[type=checkbox]{margin:0;min-height:20px}
#office-list{margin-top:14px}
#office-help,#office-report{margin:12px 0 0;border-radius:10px;padding:12px 16px;background:var(--bg);font-size:14px}
#office-report:empty{display:none}
#office-report p{margin:4px 0}
#office-report .ok{color:var(--ok)}
#office-report .bad{color:var(--bad)}
#office-audit{margin-top:16px;font-size:13px;max-height:310px;overflow:auto}
#office-audit div{border-top:1px solid var(--line);padding:10px 0}
#office-audit small{display:block}
#office-panel summary{cursor:pointer;font-weight:650;padding-bottom:10px}
#office-panel button:disabled{opacity:.5}
#office-panel .connection[aria-current=true]{border-color:var(--accent)}
"""

HTML = """
<section id="office-panel" class="connector-grid" hidden>
<aside>
<div class="line split"><h2>기관 연결 목록</h2><button id="office-new">＋ 새 연결</button></div>
<p id="office-install"></p>
<div id="office-list"></div>
<details class="block" open><summary>최근 감사 기록</summary><div id="office-audit"></div></details>
</aside>
<article>
<div class="line split"><h2 id="office-title">새 연결</h2>
<div class="line"><span id="office-state" class="badge"></span><button class="delete" id="office-pause">사용 중지</button></div></div>
<p id="office-verified"></p>
<form id="office-form" autocomplete="off">
<div class="fields">
<label>기관<select id="office-org"></select></label>
<label>커넥터 이름<input id="office-name" maxlength="60" placeholder="예시 · 회의 녹취록" required></label>
<label>연결 유형<select id="office-kind"></select></label>
<label>인증 프로필 · 비밀 참조<select id="office-profile"></select></label>
<label class="span">승인된 API 주소<select id="office-address"></select></label>
<label id="office-work-label">공급사 workspaceId<input id="office-work" maxlength="256" placeholder="공급사에서 부여한 기관 ID"></label>
<label id="office-tool-label">읽기 전용 검색 도구<select id="office-tool"></select></label>
<label id="office-param-label">검색 변수<input id="office-param" maxlength="80" placeholder="q"></label>
<label id="office-query-label">시험 검색어<input id="office-query" maxlength="500" placeholder="공개 시험어만 입력"></label>
</div>
<p id="office-help"></p>
<div class="fields block">
<div><label>적용 대상<select id="office-target"><option value="org">이 기관 전체</option><option value="users">기관 내 사용자 지정</option></select></label>
<div id="office-users" class="options" hidden></div></div>
<fieldset><legend>허용 모델</legend><div class="options" id="office-models"></div></fieldset>
</div>
<div class="block"><div class="line split"><h3>연결 시험</h3><button id="office-test" class="secondary" type="submit">연결 시험 실행</button></div>
<div id="office-report" aria-live="polite"></div></div>
<div class="block line split"><small>시험 후 10분 안에 같은 설정을 적용하세요.</small><button type="button" id="office-apply" disabled>저장 및 활성화</button></div>
</form>
</article>
</section>
"""

SCRIPT = r"""
if (data.office && !data.marketOnly) {
  const o = id => el('office-'+id);
  const types = {clovanote:'클로바노트',get:'GET API',mcp:'MCP'};
  let state, editing, proof='', expiry;
  const value = key => o(key).value;
  const opts = (key,entries,selected) => {
    o(key).replaceChildren(...entries.map(([v,label]) => new Option(label,v)));
    if (selected && entries.some(([v])=>v===selected)) o(key).value=selected;
  };
  const checks = (key,entries,selected) => {
    o(key).replaceChildren();
    for (const [id,text] of Object.entries(entries)) {
      const label=node('label'), box=node('input');
      box.type='checkbox'; box.value=id; box.checked=selected.includes(id);
      label.append(box,node('span',text));o(key).append(label);
    }
  };
  const selected = key => Array.from(o(key).querySelectorAll(':checked'),x=>x.value);
  function clearProof() {
    clearTimeout(expiry); proof=''; o('apply').disabled=true;o('report').replaceChildren();
  }
  function fields(item) {
    const kind=value('kind'), notes=kind==='clovanote';
    const profiles=state.profiles.filter(p=>p.kind===kind);
    opts('address',[...new Set(profiles.map(p=>p.endpoint))].map(url=>[url,url]),item?.endpoint||value('address'));
    const refs=profiles.filter(p=>p.endpoint===value('address'));
    opts('profile',refs.map(p=>[p.ref,p.ref+' · '+(p.oauth?'사용자 위임 / '+p.oauth:p.auth==='none'?'인증 없음':p.header||'Bearer')]),item?.profile||value('profile'));
    const p=refs.find(p=>p.ref===value('profile'));
    opts('tool',(p?.tools||[]).map(v=>[v,v]),item?.search_tool);
    o('work-label').hidden=!notes; o('work').required=notes;
    o('tool-label').hidden=kind!=='mcp';
    o('param-label').hidden=o('query-label').hidden=notes;
    o('work').value=notes?(item?.workspaceId||''):'';
    o('param').value=notes?'':(item?.search_param??(kind==='get'?'q':'query'));
    o('query').value=notes?'':'시험';
    o('help').textContent=notes?'관리자는 기관 인증과 API 응답만 확인합니다. 활성화 후 사용자가 직접 내 노트 읽기에 동의하고 조회해야 합니다.':'설치 시 승인한 주소와 인증 참조만 사용합니다. 시험 검색어는 해당 API로 전송하며 결과 본문은 표시하지 않습니다.';
  }
  function editor(item) {
    editing=item; clearProof();dirty=false;
    o('title').textContent=item?item.name+' · '+item.revision+'판':'새 연결';
    o('name').value=item?.name||'';
    o('state').textContent=item?(item.blocked?'설정 확인':item.enabled?'활성':'중지'):'미등록';
    o('pause').hidden=!item?.enabled;
    o('test').textContent=item?'다시 시험':'연결 시험 실행';
    const profile=state.profiles.find(p=>p.ref===item?.profile);
    o('verified').textContent=item?.enabled && profile?.kind==='clovanote'?
      (item.verified?'본인 동의 후 조회 성공 · '+new Date(item.verified*1000).toLocaleString('ko-KR'):'관리자 진단 통과 · 사용자 동의 후 조회 대기'):'';
    opts('org',[[state.org,state.org]]);
    opts('kind',[...new Set(state.profiles.map(p=>p.kind))].map(k=>[k,types[k]]),profile?.kind);
    fields(item);
    o('target').value=item?.users.length?'users':'org';
    o('users').hidden=value('target')==='org';
    checks('users',state.accounts,item?.users||[]);
    checks('models',state.models,item?.models||[]);
    o('list').replaceChildren();
    if(!state.items.length) o('list').append(node('small','아직 등록한 연결이 없습니다.'));
    for(const row of state.items) {
      const b=node('button','','connection'),line=node('div','','line split');
      line.append(node('b',row.name),node('span',row.blocked?'차단':row.enabled?'활성':'중지','badge '+(row.enabled&&!row.blocked?'ok':'')));
      b.append(line,node('small',row.profile+' · '+row.revision+'판'));
      if(row===item)b.setAttribute('aria-current','true');
      b.onclick=()=>change(()=>editor(row));o('list').append(b);
    }
    showAudit();
  }
  function showAudit(){
    o('audit').replaceChildren();
    for(const r of state.audit) {
      const entry=node('div',r.name+' · '+r.action+(Number(r.revision)?' ('+r.revision+'판)':''));
      entry.append(node('small',new Date(r.at*1000).toLocaleString('ko-KR')+' · '+r.detail));o('audit').append(entry);
    }
    if(!state.audit.length)o('audit').textContent='시험과 변경 이력이 여기에 표시됩니다.';
  }
  async function request(action,extra={}) {
    const {response,updated}=await post({action:'office.'+action,...extra});
    if(!response.ok) throw new Error(updated.error||'기관 권한을 확인하고 다시 시도하세요.');
    return updated;
  }
  async function run(fn) {
    if(busy)return;
    busy=root.inert=true;notice();
    try { await fn(); }
    catch(e){clearProof();notice(e.message||'요청을 완료하지 못했습니다.',true);}
    finally {busy=root.inert=false;}
  }
  async function reload(id) {
    state=await request('list');
    const setup=state.installation;
    if (setup) {
      const login={OIDC:'기관 OIDC',SSO:'기관 통합 인증',local:'갈피 계정'}[setup.authentication];
      o('install').textContent=login+' · 소속 계정 '+setup.mappedAccounts+'명 · 승인 주소 '+setup.routes+
        '개 (기관 인증서 '+setup.privateCA+'개) · 비밀 참조 '+setup.secretReferences+'개 · 개인 위임 '+setup.delegated+'개';
    }
    editor(state.items.find(i=>i.id===id)||state.items[0]);
  }
  const base=()=>editing?{id:editing.id,revision:editing.revision}:{};
  function payload(){
    const users=value('target')==='users'?selected('users'):[];
    if(value('target')==='users'&&!users.length)throw new Error('적용할 사용자를 선택하세요.');
    if(!selected('models').length)throw new Error('허용 모델을 선택하세요.');
    return {name:value('name'),profile:value('profile'),org:value('org'),endpoint:value('address'),
      models:selected('models'),users,workspaceId:value('work'),search_param:value('param'),search_tool:value('tool')};
  }
  o('form').oninput=()=>{dirty=true;clearProof();};
  o('form').onchange=e=>{
    dirty=true;clearProof();
    if(['kind','profile','address'].some(k=>e.target===o(k)))fields();
    o('users').hidden=value('target')!=='users';
  };
  o('new').onclick=()=>change(()=>editor());
  o('form').onsubmit=e=>{
    e.preventDefault();
    run(async()=>{
      clearProof();const config=payload();notice('승인 경로와 응답을 확인하고 있습니다…');
      const r=await request('test',{...base(),config,query:value('query')});
      notice();
      state.audit=r.audit;showAudit();
      for(const s of r.stages)o('report').append(node('p','✓  '+s,'ok'));
      if(!r.ok){o('report').append(node('p','실패 · '+r.message+' 기존 설정은 유지됩니다.','bad'));return;}
      proof=r.proof;o('apply').disabled=false;
      expiry=setTimeout(()=>{clearProof();notice('시험 기한이 지났습니다. 다시 시험하세요.',true);},600000);
    });
  };
  o('apply').onclick=()=>run(async()=>{
    if(!proof)return;
    if(editing?.enabled&&!confirm('설정을 교체하면 기존 개인 위임과 선택이 해제됩니다. 계속할까요?'))return;
    const r=await request('apply',{...base(),config:payload(),proof});
    await reload(r.id);notice('시험한 설정을 저장하고 활성화했습니다.');
  });
  o('pause').onclick=()=>{if(confirm('사용을 중지하고 기존 개인 위임을 해제할까요?'))run(async()=>{
    const r=await request('pause',base());await reload(r.id);notice('연결을 중지했습니다. 다시 시험한 후 활성화하세요.');
  });};
  o('tab').hidden=false;
  registerPanel('office','기관 커넥터 설정',()=>run(()=>reload()),clearProof);
  if(location.hash!=='#market')o('tab').click();
}
"""
