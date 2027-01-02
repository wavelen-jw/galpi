"""Administrator-only connection catalogue and tests, served without remote assets."""
import base64
import hashlib
from html import escape
import json

from .branding import WORDMARK
from . import connector_control_panel as office, works_panel
from .connector_editor import EDITOR_CSS, EDITOR_HTML, EDITOR_SCRIPT
from .connector_guide import GUIDE_CSS, GUIDE_HTML, GUIDE_SCRIPT, registration_guide
from .connector_operations import STATISTICS_KEYS, template_options
from .market_dashboard import MARKET_CSS, market_panel, MARKET_SCRIPT
from .ops_log import STYLE
from .plugin_dashboard import WEB_CSS, WEB_PANEL, WEB_SCRIPT


_CSS = STYLE + """
[hidden]{display:none!important}
.connector-grid{display:grid;grid-template-columns:minmax(230px,29%) minmax(0,1fr);gap:16px;align-items:start}
article,aside,form{margin:0;min-width:0}
aside,article{overflow-wrap:anywhere}
#editor>article{width:100%}#presets{margin-top:12px}#list{margin-top:8px}#list:empty{margin-top:0}
aside h2{margin:12px 0;font-size:15px;color:var(--sub)}
h1{margin:20px 0 4px}h2:focus{outline:none}h3{margin:0;font-size:16px}
b{font-weight:650}small{font-size:13px}
fieldset{border:0;margin:0;padding:0;min-width:0;width:100%}
legend{font-weight:650;font-size:15px;padding:0;margin-bottom:8px}
.fields{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
.span{grid-column:1/-1}.line{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.split{justify-content:space-between}
.block{border-top:1px solid var(--line);padding-top:16px;margin-top:16px}
input,select,button{min-height:40px}
select{font:inherit;color:inherit;background:var(--card);border:1px solid var(--line);padding:8px;border-radius:9px}
input:not([type=checkbox]),select{display:block;width:100%;min-width:0;margin:4px 0}
.fields label{min-width:0}
input[type=checkbox]{margin:0 6px 0 0;accent-color:var(--accent);min-height:auto;width:16px;height:16px;flex:none}
button{font-weight:600}#editor button[type=submit]{min-width:88px}.end{margin-top:10px}button:not(:disabled):hover{filter:brightness(95%)}
.secondary,.delete,.preset,.connection{background:var(--card);color:var(--accent)}
.delete{color:var(--bad)}button:disabled{opacity:.55;cursor:not-allowed}
.connection{padding:14px;text-align:left;width:100%;display:block;margin-bottom:8px;color:var(--text)}
.connection b{min-width:0;flex:1}.connection small{font-weight:400;margin-top:4px}
[aria-pressed=true],[aria-current=true]{background:color-mix(in srgb,var(--accent) 7%,var(--card));border-color:var(--accent);color:var(--accent)}
.badge{border-radius:8px;background:color-mix(in srgb,currentColor 8%,transparent);padding:3px 8px;font-size:12px;color:var(--sub);font-weight:650}
.badge.ok{color:var(--ok)}.badge.bad{color:var(--bad)}
.preset{padding:7px 10px}
#notice{position:sticky;top:6px;z-index:2;border-radius:10px;padding:10px 14px;background:var(--card);border:1px solid currentColor;margin-bottom:10px;color:var(--ok)}
#notice.bad{color:var(--bad)}#notice:empty{display:none}
.choices label{display:flex;align-items:center;padding:6px 10px 6px 0}
.options{max-height:168px;overflow:auto;margin-top:6px}
.options label{padding:5px}
.options label:hover{background:var(--bg)}
dl{display:grid;grid-template-columns:6em minmax(0,1fr);gap:10px 8px;margin-bottom:0}
dt{color:var(--sub)}dd{margin:0}
.test label{flex:1;min-width:130px}.test{align-items:end;margin:10px 0}
.test input:not([type=checkbox]){margin-bottom:0}
.results{max-height:380px;overflow:auto}.results details{margin-top:8px;padding:12px;border-radius:10px}
.results p{white-space:pre-wrap;color:var(--text)}.results a,.results small{display:block;overflow-wrap:anywhere}
.error{color:var(--bad);margin-top:8px}.error:empty{display:none}
.end{justify-content:flex-end}.empty{color:var(--sub);padding:14px 0}
@media(max-width:750px){
 .connector-grid,.fields{grid-template-columns:minmax(0,1fr)}
 #list{max-height:170px;overflow:auto}.connection{padding:10px}
 .line button:not(#new){flex-grow:1}.preset{font-size:13px}
 h1{margin:14px 0 0;font-size:22px}input,select{font-size:16px}
 aside h2{margin:0 0 6px}dl{grid-template-columns:5em minmax(0,1fr)}
}
""" + EDITOR_CSS + GUIDE_CSS + WEB_CSS + MARKET_CSS + office.CSS + works_panel.CSS

_SCRIPT = r"""
'use strict';
const el = id => document.getElementById(id);
const root = el('manager'), form = el('editor'), detail = el('detail');
let data = JSON.parse(root.dataset.initial), current, dirty = false, busy = false;
root.removeAttribute('data-initial');
if(data.metrics===null){
  el('connector-metrics').hidden=false;
  el('connector-metrics').append('커넥터 DB 갱신과 웹 역할의 집계 테이블 권한을 확인하세요.');
}
if(data.metrics){
  el('connector-metrics').hidden=false;
  for(const m of data.metrics){
    const row=document.createElement('tr');
    const errors=Object.entries(m.errors).map(([k,v])=>k+' '+v+'건').join(', ');
    for(const value of [m.name,m.calls+'건',(100*m.success/m.calls).toFixed(1)+'%',m.ms+' ms',errors||'없음']){
      const cell=document.createElement('td');cell.textContent=value;row.append(cell);
    }
    el('metric-rows').append(row);
  }
  if(!data.metrics.length)el('connector-metrics').append('집계된 요청이 없습니다.');
}
const labels = {openapi:'OpenAPI 명세', worldbank:'세계은행 지표 API', learn:'Microsoft Learn MCP', get:'GET API', json:'표준 JSON API', mcp:'일반 MCP'};
const templates=data.templates||{};
const guideOnly=!!data.internet_defaults && !data.allow_public;
const guidance=item=>!!templates[item.template]?.guidance;
const methods = {none:'인증 없음', bearer:'Bearer 토큰', header:'API 키 헤더'};
const fields = ['name','description','endpoint','auth','header','search_tool','read_tool','search_param','read_param','audience'];
const known = key => Object.hasOwn(labels, key);
const node = (name, text='', cls='') => {
  const n = document.createElement(name);
  n.textContent = text;
  n.className = cls;
  return n;
};
""" + EDITOR_SCRIPT + GUIDE_SCRIPT + r"""
function notice(message='', failed=false) {
  const area = el('notice');
  area.className = failed ? 'bad' : '';
  area.textContent = message;
  if (message && area.getBoundingClientRect().top > innerHeight) area.scrollIntoView();
}
function status(item) {
  if (item.blocked) return node('span','연결 차단','badge bad');
  if (item.offline) return node('span','연결 복구 대기','badge bad');
  if (item.error) return node('span', item.enabled ? '활성 · 오류' : '중지 · 오류', 'badge bad');
  if (item.enabled) return node('span', '활성', 'badge ok');
  return node('span', item.builtin || item.tested ? '중지' : '시험 대기', 'badge');
}
function connectionType(item) {
  if (item.template==='public-data' && item.kind==='openapi') return '공개 목록 · HTTPS';
  return labels[item.kind];
}
function features(item) {
  const read=item.operations ? item.operations.read :
    (item.kind!=='mcp' || item.read_tool) && (item.kind!=='get' || item.read_param);
  const aggregate=item.operations ? item.operations.search?.statistics : item.supports_statistics;
  return '검색'+(read?(guidance(item)?' · 이용 안내':' · 원문 조회'):'')+(aggregate?' · 전체 집계':'');
}
function list() {
  const target = el('list');
  target.replaceChildren();
  el('count').textContent = data.items.length;
  if (!data.items.length) target.append(node('div','등록한 커넥터가 없습니다.','empty'));
  for (const item of data.items) {
    const button = node('button','','connection');
    button.type = 'button';
    const row = node('div','','line split');
    row.append(node('b',item.name), status(item));
    if(item.expiringLogins)row.append(node('small','개인 연결 만료 예정 '+item.expiringLogins+'건'));
    const origin=item.builtin?'기본 제공 · ':item.managed?'서버 설정 · ':'';
    button.append(row, node('small',origin+connectionType(item)+' · '+features(item)));
    if (item.id === current?.id) button.setAttribute('aria-current','true');
    button.onclick = () => change(() => show(item));
    target.append(button);
  }
}
function change(callback) {
  if (busy || (dirty && !confirm('저장하지 않은 변경 사항을 버릴까요?'))) return;
  notice();
  callback();
}
function focusPanel() {
  const h = el(form.hidden ? 'title' : 'heading');
  h.focus({preventScroll:true});
  if (h.getBoundingClientRect().top < el('notice').offsetHeight + 12 || h.getBoundingClientRect().bottom > innerHeight)
    h.scrollIntoView({block:'center'});
}
function names(ids, names) {
  return ids.map(id => names[id] || id).join(', ');
}
// Keep just the former routing and schema in this page. Never replay grants or login state.
let priorMapping;
const technical=['endpoint','operations','search_tool','read_tool','search_param','read_param','read_only'];
function show(item, trial={}) {
  if (!item) return edit();
  catalog=[];
  el('specFile').value='';
  for (const id of ['catalog','editor-search','editor-read']) el(id).replaceChildren();
  if (lastTest?.id!==item.id || lastTest?.revision!==item.revision) lastTest=undefined;
  if (reviewedSchema?.id!==item.id || reviewedSchema?.revision!==item.revision) reviewedSchema=undefined;
  current = item;
  dirty = false;
  el('secret').value = '';
  form.hidden = true;
  detail.hidden = false;
  list();
  el('title').textContent = item.name;
  el('status').replaceChildren(status(item));
  el('descriptionText').textContent = item.description;
  const summary = el('summary');
  summary.replaceChildren();
  function line(title, value) {
    if (value) summary.append(node('dt',title), node('dd',value));
  }
  line('연결 방식', connectionType(item));
  line('행정자료 서식', templates[item.template]?.name);
  line('제공 기능', features(item));
  if(item.expiringLogins)line('개인 연결 만료 예정','15분 이내 '+item.expiringLogins+'건 · 사용자에게 재인증이 필요할 수 있습니다.');
  if(item.error)line('확인 순서',item.builtin?'인터넷 연결과 조회 조건을 확인하고 다시 시험하세요.':
    '연결 상태와 사용자 인증, 입력 조건, 명세·응답 경로 순으로 확인하고 다시 시험하세요.');
  if (!item.blocked) line('연결 대상',item.internal ? '내부망' : '공개망');
  if (item.offline) line('연결 상태','외부 연결이 끊겨 조회를 일시 중단했습니다. 연결되면 자동으로 재개합니다. 화면을 새로고침해 상태를 확인하세요.');
  line('연결 주소', item.endpoint);
  if (item.operations) {
    for (const [role,op] of Object.entries(item.operations)) {
      const label=guidance(item)&&role==='read'?'이용 안내':roles[role];
      line(label+' 기능',op.method==='MCP'?op.tool:op.method+' '+op.endpoint);
      line(label+' 항목',op.inputs.map(p=>(p.label || p.name)+(p.required?' (필수)':'')).join(', '));
      if (op.attributes?.length) line(label+' 본문',op.attributes.map(a=>a.label).join(' · '));
    }
  }
  exportSettings(item);
  if (item.kind === 'mcp' || item.kind === 'learn') {
    line('검색 도구', item.search_tool);
    line('조회 도구', item.read_tool);
  }
  if (item.kind === 'get' || item.kind === 'mcp') {
    line('검색 변수', item.search_param);
    line('조회 변수', item.read_param);
  }
  el('revokeLogins').hidden = el('memberAuth').hidden = !item.personal;
  const member=el('memberAccount');
  member.replaceChildren(new Option('회수할 계정 선택',''));
  if(item.personal) for(const [id,name] of Object.entries(data.accounts)) member.append(new Option(name,id));
  line('인증', (item.oauth ? '기관 OAuth · '+(data.oauthProfiles?.[item.oauth]||'설정 확인 필요')+' · ' : item.personal ? '사용자별 · ' : item.auth!=='none' ? '기관 공통 · ' : '') + methods[item.auth] + (item.auth==='header' ? ' · '+item.header : ''));
  line('이용 대상', item.audience === 'all' ? '전체 사용자' :
    [item.orgs.join(', '), names(item.users,data.accounts)].filter(Boolean).join(' · '));
  line('허용 모델', names(item.models, data.models));
  el('builtin').hidden = !item.builtin;
  el('managed').hidden = !!item.builtin || !item.managed;
  el('undoMapping').hidden=guideOnly||!!item.managed||priorMapping?.id!==item.id||priorMapping?.kind!==item.kind;
  const withdrawn=item.template && !Object.hasOwn(templates,item.template);
  el('modify').hidden = guideOnly || !!withdrawn || Boolean(item.managed);
  el('delete').hidden = Boolean(item.managed);
  el('blocked').textContent = withdrawn ? '지원이 종료된 행정자료 서식입니다. 새 커넥터를 등록하세요.' :
    '현재 서버 설정에서 허용한 주소가 아닙니다. 연결 주소와 내부망 허용 목록을 확인하세요.';
  el('fillExample').hidden = !guide?.examples[item.template];
  el('fillExample').disabled = Boolean(item.blocked);
  el('blocked').hidden = !item.blocked;
  el('pause').hidden = !item.enabled;
  el('enable').hidden = item.enabled;
  el('enable').disabled = item.blocked || (!item.builtin && !item.tested) || Boolean(item.error);
  el('tester').querySelector('button').disabled = Boolean(item.blocked);
  el('lastError').textContent = item.error || '';
  el('checked').textContent = item.checked_at ? '최근 확인 · '+new Date(item.checked_at*1000).toLocaleString(
    'ko-KR', {timeZone:'Asia/Seoul'})+' (한국 시간)' : item.blocked ? '' :
    item.builtin ? '아직 연결 시험을 하지 않았습니다.' : '연결 시험에 성공하면 활성화할 수 있습니다.';
  el('query').value = trial.query || (item.kind === 'worldbank' ? '2023' : item.kind === 'learn' ? 'Azure Functions' : '');
  const fixed = item.kind === 'get' && !item.search_param;
  el('query').disabled = item.blocked || fixed || !!item.operations;
  el('query').placeholder = fixed ? '등록한 주소를 그대로 호출합니다' :
    item.kind === 'worldbank' ? '예시 연도 2023' : '공개 검색어를 입력하세요';
  el('records').replaceChildren();
  testInputs(item,trial);
  renderSamples(lastTest || {});
  focusPanel();
}
function choices(id, options, selected) {
  const target = el(id);
  target.replaceChildren();
  for (const [value,text] of options) {
    const label = node('label'), input = node('input');
    input.type = 'checkbox';
    input.value = value;
    input.checked = selected.includes(value);
    label.append(input,document.createTextNode(text));
    target.append(label);
  }
  if (!options.length) target.append(node('small','선택 가능한 항목이 없습니다.'));
}
const checked = id => [...el(id).querySelectorAll(':checked')].map(input=>input.value);
function permissions() {
  el('targets').hidden = el('audience').value === 'all';
}
function auth() {
  const kind = el('auth').value;
  el('headerBox').hidden = kind !== 'header';
  el('header').required = kind === 'header';
  el('secretBox').hidden = el('personalBox').hidden = kind === 'none';
  const linked=kind==='bearer' && el('personal').checked;
  el('oauthBox').hidden=!linked || !Object.keys(data.oauthProfiles||{}).length;
  const profile=linked && el('oauth').value || '';
  el('secretHint').textContent=profile ? '관리자 인증값은 연결 시험용입니다. 이용자는 기관 로그인과 동의를 거쳐 연결합니다.' : el('personal').checked ?
    '관리자 값은 연결 시험에만 사용합니다. 사용자는 본인의 인증값으로 조회합니다.' :
    '이 인증값으로 모든 허용 사용자가 조회합니다. 공통 권한 자료에만 사용하세요.';
  const keep = (current.oauth||"")===profile && current.has_secret && !!current.personal === el('personal').checked && !current.blocked && kind === current.auth && current.endpoint === effectiveAddress()
    && (current.operations?.read?.endpoint || '') === (current.template && current.operations?.read ?
      effectiveAddress() : el('read-endpoint')?.value.trim() ||
      (el('read-tool') ? effectiveAddress() : ''))
    && (kind !== 'header' || current.header === el('header').value.trim());
  el('secret').required = kind !== 'none' && !keep;
  el('secret').placeholder = keep ? '비워 두면 기존 인증정보 유지' : '인증값을 입력하세요';
}
function routeSelection() {
  const address = el('endpoint').value.trim();
  const allowed = data.routes?.includes(address);
  el('route').value = allowed ? address : '';
  const baseOnly = current.kind==='openapi' && el('specFile').files[0];
  el('endpoint').setCustomValidity(data.allow_public===false && address && !baseOnly && !allowed ?
    '서버 설정에 등록한 내부 주소를 경로까지 정확히 입력하세요.' : '');
}
function edit(item=null, kind='', template='') {
  if (!item && !kind && templates.law) template='law';
  kind = kind || templates[template]?.kind || (data.presets.get?'get':Object.keys(data.presets)[0]);
  const source = item || (template ? {...templates[template],template,models:[],audience:'selected'} : data.presets[kind]);
  current = item || {...source, kind, id:'', revision:0, has_secret:false};
  form.hidden = false;
  detail.hidden = true;
  dirty = false;
  list();
  el('heading').textContent = item ? '커넥터 수정' : '새 커넥터 등록';
  el('cancel').hidden = !item && !data.items.length;
  el('presets').hidden = Boolean(item || source.template);
  el('templateBox').hidden=!!item || !Object.keys(templates).length;
  el('template').value=current.template||'';
  if (guideOnly) {
    el('heading').textContent='새 커넥터 등록 안내';
    el('registrationGuide').open=true;
    showGuide(current.template);
    return focusPanel();
  }
  el('typeText').textContent = item ? labels[item.kind] : '';
  for (const b of el('presets').querySelectorAll('button'))
    b.setAttribute('aria-pressed',String(!current.template && b.dataset.kind === current.kind));
  for (const key of fields) el(key).value = source[key] || '';
  el('auth').value = source.auth || 'none';
  el('personal').checked=!!source.personal;
  const provider=el('oauth');
  provider.replaceChildren(new Option('본인 인증값 직접 입력',''));
  for(const [key,label] of Object.entries(data.oauthProfiles||{})) provider.append(new Option('기관 OAuth · '+label,key));
  provider.value=source.oauth||'';
  el('audience').value = source.audience || 'all';
  el('secret').value = '';
  el('accountFilter').value = '';
  const mcp=current.kind==='mcp';
  if (!item) lastTest=reviewedSchema=undefined;
  prepareDiscovery(source);
  el('templateReview').hidden=!source.template;
  el('templateConsent').required=!!source.template;
  el('templateConsent').checked=!!source.template && !!source.read_only;
  updateTemplate();
  el('methodHint').hidden=!!source.template;
  el('methodHint').textContent = source.template ? '' : {
    openapi:'명세 파일 또는 주소를 불러오고 검색·원문 조회에 사용할 작업을 고르세요.',
    worldbank:'지표 주소에 format=json을 포함하세요. 공개 기본 주소를 인증 없이 등록하면 여러 국가와 연도를 함께 집계할 수 있습니다.',
    learn:'Microsoft Learn 문서를 검색하고 검색 결과에서 원문을 조회합니다.',
    get:'검색 변수 이름을 생략하면 등록한 주소를 그대로 조회합니다. 조회 변수를 지정하면 결과의 key 또는 id로 원문도 요청합니다.',
    json:'검색은 operation=search와 query, 원문 조회는 operation=read와 key를 JSON으로 전송합니다. 응답의 records에 key, title, body, version, updated가 필요합니다.',
    mcp:'서버 주소에서 도구 목록을 불러오거나 읽기 전용 도구 이름을 직접 입력하세요.'
  }[current.kind];
  el('search_param').placeholder = mcp ? '기본값 query' : '선택 사항';
  el('read_param').placeholder = mcp ? '기본값 key' : '선택 사항';
  choices('models', Object.entries(data.models), source.models || Object.keys(data.models));
  choices('orgs', data.orgs.map(org=>[org,org]), source.orgs || []);
  choices('users', Object.entries(data.accounts), source.users || []);
  routeSelection();
  permissions();
  auth();
  focusPanel();
}
function config() {
  const c = {id:current.id, revision:current.revision, kind:current.kind, models:checked('models')};
  for (const key of fields) c[key] = el(key).value.trim();
  if (c.auth !== 'header') c.header = '';
  if (c.auth !== 'none' && el('personal').checked) c.personal=true;
  if (c.personal && c.auth==='bearer' && el('oauth').value) c.oauth=el('oauth').value;
  c.users = c.audience === 'all' ? [] : checked('users');
  c.orgs = c.audience === 'all' ? [] : checked('orgs');
  if(current.template){
    c.template=current.template;
    c.kind=isPublic(c.template,c.endpoint)?templates[c.template].kind:'mcp';
    c.read_only=el('templateConsent').checked;
  } else collectOperations(c);
  return c;
}
function previews(records) {
  for (const record of records) {
    const block = node('details');
    block.open = record===records[0];
    block.append(node('summary', record.title), node('p',record.body));
    if (record.version) block.append(node('small','버전 · '+record.version));
    if (record.updated) block.append(node('small','자료 갱신 · '+new Date(record.updated*1000)
      .toLocaleString('ko-KR',{timeZone:'Asia/Seoul'})+' (한국 시간)'));
    if (record.url) {
      try {
        const url = new URL(record.url);
        if (url.protocol === 'https:' && !url.username && !url.password) {
          const link = node('a','출처 열기 ↗　'+record.url);
          link.href = url.href;
          link.target = '_blank';
          link.rel = 'noopener noreferrer';
          block.append(link);
        }
      } catch { /* A text-only record needs no link. */ }
    }
    el('records').append(block);
  }
}
async function post(payload) {
  const response = await fetch('/work/ops/connectors', {
      method:'POST', mode:'same-origin', credentials:'same-origin', redirect:'error', cache:'no-store',
      headers:{'Content-Type':'application/json','X-Galpi-Workspace':root.dataset.uid},
      body:JSON.stringify(payload)
    });
  return {response, updated:await response.json()};
}
async function send(action, extra={}) {
  if (busy) return;
  const payload = ['save','discover'].includes(action) ? {action,...extra} :
    {action, id:current.id, revision:current.revision, ...extra};
  busy = root.inert = true;
  root.setAttribute('aria-busy','true');
  notice(action==='test' ? '등록한 주소로 연결을 시험하고 있습니다…' :
    action==='discover' ? '작업과 반환 구조를 확인하고 있습니다…' : '처리하고 있습니다…');
  try {
    const {response, updated} = await post(payload);
    if (!response.ok) {
      notice(updated.error || '요청을 완료할 수 없습니다. 설정과 권한을 확인하세요.', true);
      return;
    }
    if (action==='discover') {
      root.inert=false;
      discovered(updated.operations);
      return;
    }
    const result = updated.result || {};
    const selected = result.id || current.id;
    const item = updated.items.find(item=>item.id===selected) ||
      updated.items.find(item=>!data.items.some(old=>old.id===item.id));
    if(action==='save' && current.id && item?.id===current.id){
      const old=data.items.find(i=>i.id===current.id);
      if(old && !old.template)priorMapping={id:old.id,kind:old.kind,values:Object.fromEntries(technical.map(k=>[k,old[k]]))};
    }
    if(action==='delete' && priorMapping?.id===current.id)priorMapping=undefined;
    delete updated.result;
    data = updated;
    root.inert = false;
    if (action==='save' && item?.operations && !item.template) {
      reviewedSchema={id:item.id, revision:item.revision, paths:{}};
      for (const [role,op] of Object.entries(item.operations)) {
        const selected=selectedOp(role);
        if (selected?.endpoint===op.endpoint && selected?.tool===op.tool && selected?.method===op.method)
          reviewedSchema.paths[role]=selected.paths;
      }
    }
    // Reuse trial inputs only for response edits on the same connection.
    // No samples, trial values or credentials are persisted by the editor.
    const inputs = c => JSON.stringify(['search','read'].map(role=>{
      const op=c.operations?.[role];
      return op&&[op.method,op.endpoint,op.tool,op.id_input,op.inputs];
    }),(_,v)=>v&&typeof v==='object'&&!Array.isArray(v)?
      Object.fromEntries(Object.keys(v).sort().map(key=>[key,v[key]])):v);
    const keepInputs = action==='save' && lastTest && item?.operations && item.id===lastTest.id &&
      !extra.secret && item.auth===current.auth && (item.header||'')===(current.header||'') &&
      inputs(item)===inputs(current);
    const trial=keepInputs ? lastTest : extra;
    lastTest = action==='test' && item?.operations ? {
      values:extra.values, read_values:extra.read_values,
      id:item.id, revision:item.revision, sample:result.sample, read_sample:result.read_sample
    } : undefined;
    show(item || data.items[0], trial);
    if (action === 'test') {
      if (result.records?.length) {
        el('records').append(node('h4','사용자와 모델에 보일 검색 결과 미리보기'),
          node('small','자료원 · '+item.name+'　사용자가 고른 자료의 제목·본문·출처·버전이 전달됩니다.'));
      }
      previews(result.records || []);
      if (result.read_record) {
        el('records').append(node('h4',guidance(item)?'이용 안내 미리보기':'원문 미리보기'));
        previews([result.read_record]);
      }
    }
    notice(result.message || '변경 사항을 반영했습니다.', action==='test' && Boolean(item?.error));
  } catch {
    notice('처리 결과를 확인할 수 없습니다. 네트워크와 로그인 상태를 확인하고 목록을 새로고침하세요.',true);
  } finally {
    busy = root.inert = false;
    root.removeAttribute('aria-busy');
  }
}
for (const kind of Object.keys(data.presets).filter(known)) {
  const button = node('button',labels[kind],'preset');
  button.type = 'button';
  button.dataset.kind = kind;
  button.onclick = () => change(() => edit(null, kind));
  el('presets').append(button);
}
const groups=new Map();
for (const [key,spec] of Object.entries(templates)) {
  const name=guide?.examples[key]?.group;
  if(name && !groups.has(name)){
    const group=node('optgroup');
    group.label=name;
    el('template').append(group);
    groups.set(name,group);
  }
  (groups.get(name)||el('template')).append(new Option(spec.name,key));
}
el('template').oninput=event=>event.stopPropagation();
el('template').onchange=()=>{
  const key=el('template').value;
  el('template').value=current.template||'';
  change(()=>edit(null,key?templates[key].kind:'get',key));
};
const routes = data.routes || [];
if (guideOnly) {
  el('new').textContent='새 커넥터 안내';
  el('template').querySelector('option[value=""]').remove();
  el('registrationFields').hidden=el('registrationFields').disabled=true;
  el('guideOptions').hidden=false;
  el('guideMode').onchange=()=>showGuide(current.template);
  el('cancel').textContent='목록으로';
  el('save').hidden=el('save').disabled=true;
}
const defaultInfo = '인터넷망 · 국가법령정보, 공공데이터, 국가통계를 인증키 없이 기본 제공합니다. ';
el('network').textContent = guideOnly ? defaultInfo+'기본 자료원에만 연결합니다. 새 커넥터 안내에서 설정 예시를 볼 수 있습니다.' :
  data.allow_public===false ?
  (routes.length ? '폐쇄망 · 서버 설정에서 허용한 내부 HTTPS 주소로만 연결합니다.' :
    '폐쇄망 · 서버 설정에 허용할 내부 HTTPS 주소를 먼저 등록하세요.') :
  (data.internet_defaults ? defaultInfo : '') +
  (routes.length ? '공개 HTTPS 주소와 서버 설정에서 허용한 내부 주소에 연결합니다.' : '공개 HTTPS 주소에 연결합니다.') +
  ' 외부 연결이 끊기면 해당 자료원만 일시 중단하고 복구되면 자동으로 재개합니다.';
el('routeBox').hidden = !routes.length;
for (const address of routes) {
  el('route').append(new Option(address, address));
  el('routeHints').append(new Option(address, address));
}
function updateTemplate() {
  const address=el('endpoint').value.trim(), key=current.template;
  const online=isPublic(key,address);
  el('restorePublic').hidden=!key || !internetGuide || online || data.routes?.includes(templates[key].endpoint);
  el('auth').disabled=online;
  el('addressHint').textContent=online?'공개 주소는 인증 없이 연결합니다. 기관 MCP를 사용하려면 주소를 바꾸세요.':
    'HTTPS 주소를 사용하세요. 인증정보는 주소에 넣지 말고 아래 인증 항목에 입력하세요.';
  if (online) {
    el('auth').value='none';
    el('personal').checked=false;
    el('secret').value='';
  }
  if(key) {
    const spec=(online?templates:data.internalTemplates||templates)[key];
    if (el('description').value===templates[key].description ||
        el('description').value===data.internalTemplates?.[key]?.description)
      el('description').value=spec.description;
    el('typeText').textContent=online?(spec.kind==='mcp'?'인터넷 · MCP':'인터넷 · 공개 목록'):'기관 MCP';
  }
  showGuide(key);
}
el('restorePublic').onclick=()=>{
  el('endpoint').value=templates[current.template].endpoint;
  el('endpoint').dispatchEvent(new Event('input',{bubbles:true}));
  dirty=true;
};
function sourceChanged() {
  el('secret').value='';
  el('readOnly').checked=false;
  el('templateConsent').checked=false;
  updateTemplate();
  if (current.kind==='openapi' && catalog.length) {
    selectOperations([]);
    notice('명세가 바뀌어 작업 선택과 인증값을 초기화했습니다. 명세를 다시 불러오세요.');
  }
  el('clearSpec').hidden=!el('specFile').files.length;
  routeSelection();
  auth();
}
el('specFile').onchange=sourceChanged;
el('clearSpec').onclick=()=>{
  el('specFile').value='';
  sourceChanged();
  el('endpoint').focus();
};
el('discover').onclick=discover;
el('route').onchange = () => {
  el('endpoint').value = el('route').value;
  el('endpoint').dispatchEvent(new Event('input',{bubbles:true}));
  if (!el('endpoint').value) el('endpoint').focus();
};
el('new').onclick = () => change(() => edit());
el('cancel').onclick = () => change(() => show(current.id ? current : data.items[0]));
el('personal').onchange = el('oauth').onchange = () => {el('secret').value='';auth();};
el('revokeMember').onclick = () => {
  const select=el('memberAccount');
  if(!select.value) return notice('회수할 계정을 선택하세요.',true);
  if(confirm(select.selectedOptions[0].text+' 계정의 이 자료원 인증을 해제할까요?')) send('revokeMember',{account:select.value});
};
el('revokeLogins').onclick = () => {
  if (confirm('이 자료원의 모든 개인 인증과 기존 조회 권한을 회수할까요? 사용자는 다시 인증해야 합니다.')) send('revokeLogins');
};
el('undoMapping').onclick=()=>change(()=>{
  if(priorMapping?.id!==current.id||current.managed)return;
  lastTest=reviewedSchema=undefined;
  const saved=current;
  edit({...saved,...priorMapping.values});
  current=saved;
  dirty=true;
  notice('직전 주소와 작업 설정을 불러왔습니다. 인증·이용 대상은 현재 설정입니다. 확인 후 저장하고 다시 시험하세요.');
});
el('modify').onclick = () => change(() => edit(current));
el('audience').onchange = permissions;
el('endpoint').oninput = sourceChanged;
for (const key of ['auth','header']) el(key).oninput = () => {
  el('secret').value = '';
  auth();
};
el('accountFilter').oninput = event => {
  const query = event.target.value.toLocaleLowerCase().trim();
  for (const label of el('users').querySelectorAll('label'))
    label.hidden = !label.textContent.toLocaleLowerCase().includes(query);
};
form.oninput = event => { if (!guideOnly && event.target.id !== 'accountFilter') dirty = true; };
form.onsubmit = event => {
  event.preventDefault();
  if (guideOnly) return;
  let c;
  try { c=config(); } catch (error) { return notice(error.message,true); }
  if (c.operations?.read && !sameOrigin(c.endpoint,c.operations.read.endpoint))
    return notice('검색과 원문 조회는 같은 HTTPS 서버와 포트를 지정하세요.',true);
  if (!c.models.length) return notice('허용 모델을 하나 이상 선택하세요.',true);
  if (c.audience !== 'all' && !c.users.length && !c.orgs.length)
    return notice('이용할 사용자 또는 기관을 선택하세요.',true);
  if(current.id){
    const diff=[['연결 주소',['endpoint']],['작업·입력·반환 항목',technical.slice(1)],
      ['인증',['personal','oauth','auth','header']],['사용 대상',['audience','users','orgs','models']],
      ['이름·설명',['name','description']]].filter(([,keys])=>keys.some(k=>JSON.stringify(current[k]||null)!==JSON.stringify(c[k]||null))).map(([label])=>label);
    if(el('secret').value)diff.push('인증값 교체');
    const summary=diff.length?'변경 항목 · '+diff.join(', '):'연결 설정 다시 저장';
    if(current.enabled&&!confirm(summary+' · 저장 후 다시 시험하고 활성화할 때까지 사용이 중지됩니다. 저장할까요?'))return;
  }
  send('save',{config:c,secret:c.auth==='none' ? '' : el('secret').value});
};
el('tester').onsubmit = event => {
  event.preventDefault();
  if (current.blocked) return;
  send('test',current.operations ? {values:testValues('search'),read_values:testValues('read')} :
    {query:el('query').value.trim()});
};
el('enable').onclick = () => send('enable');
el('pause').onclick = () => send('pause');
el('delete').onclick = () => {
  if (confirm('이 커넥터를 삭제할까요? 삭제한 설정은 복구할 수 없습니다.')) send('delete');
};
addEventListener('beforeunload',event=>{
  if (dirty || busy) { event.preventDefault(); event.returnValue = true; }
});
// Share tab changes and discard protection across all three administration views.
let panel = 'source';
const panels = new Map();
function registerPanel(key, label, enter, leave) {
  const tab = el(key+'-tab'), area = el(key+'-panel');
  const info = el(key==='source' ? 'network' : key+'-network');
  panels.set(key,{tab,area,info,leave});
  tab.onclick = () => {
    if (panel === key) return;
    change(() => {
      panels.get(panel).leave();
      dirty = false;
      panel = key;
      el('manager-heading').textContent = label;
      for (const [id, item] of panels) {
        item.tab.setAttribute('aria-pressed',String(id===panel));
        item.area.hidden = item.info.hidden = id!==panel;
      }
      enter();
    });
  };
}
registerPanel('source','API·MCP 커넥터',focusPanel,() => {
  if (!form.hidden) show(current.id ? current : data.items[0]);
});
if (data.marketOnly) {
  for (const id of ['source-tab','web-tab','source-panel','network']) el(id).hidden=true;
  document.querySelector('header a').hidden=true;
  form.hidden=true;
} else show(data.items[0]);
""" + WEB_SCRIPT + MARKET_SCRIPT + office.SCRIPT + works_panel.SCRIPT


def _hash(text):
    return base64.b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode("ascii")


CSP = ("default-src 'none'; connect-src 'self'; frame-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'; "
       f"style-src 'sha256-{_hash(_CSS)}'; script-src 'sha256-{_hash(_SCRIPT)}'")

_PUBLIC = frozenset("""id revision name description kind endpoint search_tool read_tool search_param read_param
                       auth header personal oauth audience users orgs models enabled has_secret tested error checked_at
                       internal managed builtin blocked offline read_only expiringLogins supports_statistics template""".split())


def dashboard(uid: str, data: dict) -> str:
    """Pass only browser-safe metadata into an escaped data attribute."""
    def config(row):
        shown = {k: row[k] for k in _PUBLIC if k in row}
        if "operations" in row:
            shown["operations"] = {}
            for role, op in row["operations"].items():
                if role not in ("search", "read"):
                    continue
                public = {k: op[k] for k in ("name", "method", "tool", "endpoint", "id_input") if k in op}
                public["fields"] = {k:v for k,v in op.get("fields",{}).items()
                                    if k in ("list","id","title","body","url","version","updated","cursor")}
                if "attributes" in op:
                    public["attributes"] = [{k:a[k] for k in ("label","path") if k in a}
                                            for a in op["attributes"]]
                if role == "search" and "statistics" in op:
                    public["statistics"] = {k:v for k,v in op["statistics"].items() if k in STATISTICS_KEYS}
                public["inputs"] = [{k:v for k,v in i.items()
                                     if k in ("name","label","in","type","choices","required","default","structure")}
                                    for i in op.get("inputs",[])]
                shown["operations"][role] = public
        return shown

    state: dict = dict(items=[config(item) for item in data["items"]],
                       models=data["models"], orgs=data["orgs"], accounts=data["accounts"],
                       presets={kind: config(row) for kind, row in data["presets"].items()})
    if "templates" in data and not data.get("marketOnly"):
        state["templates"] = {name: {k: spec[k] for k in ("kind", "name", "description", "endpoint", "tools", "guidance")}
                              for name, spec in data["templates"].items()}
        if data.get("internet_defaults"):
            state["internet_defaults"] = True
        if data.get("allow_public") or data.get("internet_defaults"):
            state["internalTemplates"] = template_options(False)
            state["internetGuide"] = registration_guide(state["templates"], internet=True)
        state["guide"] = registration_guide(state.get("internalTemplates", state["templates"]))
    if "metrics" in data:
        state["metrics"]=data["metrics"]
    if data.get("worksAdmin"):
        state["worksAdmin"] = True
    if data.get("office"):
        state["office"] = True
    if data.get("oauthProfiles"):
        state["oauthProfiles"] = data["oauthProfiles"]
    if data.get("marketOnly"):
        state["marketOnly"] = True
    if "allow_public" in data:
        state["allow_public"] = data["allow_public"]
        state["routes"] = [value for value in data.get("routes", []) if isinstance(value, str)]
    initial = escape(json.dumps(state, ensure_ascii=False, separators=(",", ":")))
    return f"""<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>API·MCP 커넥터 · 온AI 베타</title>
<style>{_CSS}</style></head><body>
<header><b>{WORDMARK}　/　관리자</b><a href="/work/ops">← 서비스 운영 현황</a></header>
<h1 id="manager-heading">API·MCP 커넥터</h1>
<div class="line" role="group" aria-label="연결 유형">
<button class="secondary" id="office-tab" aria-pressed="false" aria-controls="office-panel" hidden>기관 연결</button>
<button class="secondary" id="works-tab" aria-pressed="false" aria-controls="works-panel" hidden>네이버웍스</button>
<button class="secondary" id="source-tab" aria-pressed="true" aria-controls="source-panel">API·MCP</button>
<button class="secondary" id="web-tab" aria-pressed="false" aria-controls="web-panel">내부 웹앱</button>
<button class="secondary" id="market-tab" aria-pressed="false" aria-controls="market-panel">업무도구 마켓</button>
</div>
<p id="works-network" hidden>기관별 승인 프로필로 메일 취합을 설정하고 회의 녹취록 연결 상태를 확인합니다.</p>
<p id="office-network" hidden>승인된 내부망에서 연결을 시험합니다. 시험에 실패해도 사용 중인 설정은 유지됩니다.</p>
<p id="web-network" hidden>내부 HTTPS 서버의 주소와 IP를 지정하세요. 연결 시험 후 활성화하면 허용된 사용자가 해당 주소로 플러그인을 등록할 수 있습니다.</p>
<p id="network"></p>
<p id="market-network" hidden>마켓에 게시해도 커넥터와 내부 서비스의 이용 권한은 그대로입니다. 게시를 중지해도 직접 공유는 유지됩니다.</p>
<noscript>커넥터를 관리하려면 자바스크립트를 켜세요.</noscript>
<div role="status" id="notice" aria-live="polite"></div>
<main id="manager" data-uid="{escape(uid)}" data-initial="{initial}">
<details id="connector-metrics" hidden><summary>커넥터 이용 현황 · 최근 24개 시간대</summary>
<p>현 소속에서 실행한 조회·분석·실행 요청 기준입니다. 성공률은 요청 처리 기준이며 답변의 정확도나 수신 완료를 뜻하지 않습니다. 새로고침하면 갱신됩니다.</p>
<div style="overflow:auto"><table><thead><tr><th>커넥터</th><th>요청</th><th>성공률</th><th>평균 응답</th><th>실패 원인별 건수</th></tr></thead>
<tbody id="metric-rows"></tbody></table></div></details>
<div id="source-panel" class="connector-grid">
<aside>
<div class="line split"><h2>등록한 커넥터 <span id="count"></span></h2><button id="new">＋ 새 커넥터</button></div>
<div id="list"></div>
</aside>
<div>
<article id="detail" hidden>
<div class="line split"><h2 id="title" tabindex="-1"></h2><span id="status"></span></div>
<p id="descriptionText"></p>
<p id="builtin" hidden>온AI 기본 제공 커넥터입니다. 회원이 조회하거나 관리자가 연결을 시험할 때만 조회 조건을 전송합니다.
수정·삭제는 할 수 없으며 사용을 중지하거나 다시 활성화할 수 있습니다. 시험 오류가 있으면 다시 시험한 뒤 활성화하세요.</p>
<p id="managed" hidden>서버 설정 파일에서 등록한 커넥터입니다. 수정과 삭제는 설정 파일에서 진행하세요.</p>
<p id="blocked" class="error" hidden>현재 서버 설정에서 허용한 주소가 아닙니다. 연결 주소와 내부망 허용 목록을 확인하세요.</p>
<div class="line">
<button id="enable">활성화</button><button id="pause" hidden>중지</button>
<button id="market-open" class="secondary">마켓 게시 관리</button>
<button id="revokeLogins" class="secondary" hidden>개인 인증 일괄 회수</button><button id="modify" class="secondary">수정</button><button id="undoMapping" class="secondary" hidden>직전 연결 설정 불러오기</button><button id="delete" class="delete">삭제</button>
</div>
<div class="block" id="memberAuth" hidden>
<label>사용자별 인증 관리<select id="memberAccount"></select></label>
<button id="revokeMember" class="secondary">선택 계정 인증 회수</button>
<small>다시 연결할 수 없게 하려면 이용 대상 또는 기관 권한도 변경하세요.</small></div>
<div class="block"><div class="line split"><h3>연결 시험</h3>
<button type="button" class="secondary" id="fillExample" hidden>시험 예시 채우기</button></div>
<form class="test" id="tester" autocomplete="off"><div id="conditions" class="conditions" hidden></div><label>시험 검색어<input id="query" maxlength="500" autocomplete="off"></label>
<button type="submit">연결 시험</button></form>
<small id="testHint"></small>
<p id="checked"></p><div id="lastError" class="error"></div>
<div id="samples"></div><div class="results" id="records"></div></div>
<div class="block"><h3>등록 정보</h3><dl id="summary"></dl><div id="exportSettings"></div></div>
</article>
<form id="editor" autocomplete="off" hidden><article>
<div class="line split"><h2 id="heading" tabindex="-1">새 커넥터 등록</h2><b id="typeText"></b></div>
<label id="templateBox" hidden>행정자료 서식<select id="template">
<option value="">직접 설정</option></select></label>
{GUIDE_HTML}
<fieldset id="registrationFields">
<div class="line" id="presets"></div><p id="methodHint"></p>
<div id="templateReview" class="inspector" hidden>
<b id="templateSummary"></b>
<label class="line"><input type="checkbox" id="templateConsent">이 서버에서 해당 작업이 읽기 전용임을 확인했습니다.</label>
</div>
<div class="fields">
<label class="span">커넥터 이름<input id="name" required maxlength="60"></label>
<label class="span">설명 (선택)<input id="description" maxlength="180"></label>
<label class="span" id="routeBox" hidden>허용된 내부 주소<select id="route">
<option value="">직접 입력</option></select></label>
<div class="span" id="specFileBox" hidden><label>OpenAPI 파일 (JSON·YAML)
<input type="file" id="specFile" accept=".json,.yaml,.yml"></label>
<div class="line split"><small>2MB 이하의 파일을 고르거나 아래에 명세 주소를 입력하세요.</small>
<button type="button" class="secondary" id="clearSpec" hidden>파일 해제</button></div></div>
<datalist id="routeHints"></datalist>
<label class="span"><span id="endpointLabel">연결 주소</span><input id="endpoint" type="url" required pattern="https://.+" maxlength="2048" placeholder="https://">
<small id="addressHint"></small></label>
<button type="button" id="restorePublic" hidden class="secondary">인터넷 공개 주소로 복원</button>
<div class="span fields" id="tools">
<label>검색 도구<input id="search_tool" maxlength="80"></label><label>원문 조회 도구 (선택)<input id="read_tool" maxlength="80"></label>
</div>
<div class="span fields" id="parameters">
<label>검색 변수 이름<input id="search_param" maxlength="80"></label><label>조회 변수 이름<input id="read_param" maxlength="80"></label>
</div>
</div>
<div class="fields block">
<label>인증 방식<select id="auth"><option value="none">인증 없음</option><option value="bearer">Bearer 토큰</option><option value="header">API 키 헤더</option></select></label>
<label id="headerBox">헤더 이름<input id="header" maxlength="80" placeholder="X-API-Key"></label>
<label class="span line" id="personalBox" hidden><input type="checkbox" id="personal">사용자별 인증 필요</label>
<label id="oauthBox" class="span" hidden>사용자별 연결 방식<select id="oauth"></select></label>
<label class="span" id="secretBox">인증값<input id="secret" type="password" maxlength="4096" autocomplete="new-password">
<small id="secretHint"></small></label>
</div>
{EDITOR_HTML}
<div class="block"><fieldset><legend>허용 모델</legend><div class="line choices" id="models"></div></fieldset></div>
<div class="block"><label>이용 대상<select id="audience"><option value="all">전체 사용자</option><option value="selected">사용자·기관 선택</option></select></label>
<div id="targets" hidden>
<p>선택한 사용자와 기관의 모든 소속 사용자가 이용할 수 있습니다.</p>
<div class="fields">
<fieldset><legend>기관</legend><div class="options choices" id="orgs"></div></fieldset>
<fieldset><legend>사용자</legend><input type="search" id="accountFilter" placeholder="사용자 찾기" aria-label="사용자 찾기">
<div class="options choices" id="users"></div></fieldset>
</div></div></div>
<div class="block"><small>새로 저장하거나 수정하면 중지 상태가 됩니다. 연결 시험 후 활성화하세요.</small></div>
</fieldset>
<div class="line end"><button type="button" class="secondary" id="cancel">취소</button><button id="save" type="submit">저장</button></div>
</article></form>
</div></div>
{office.HTML}
{works_panel.HTML if data.get("worksAdmin") else ""}
{WEB_PANEL}
{market_panel()}
</main>
<script>{_SCRIPT}</script></body></html>"""
