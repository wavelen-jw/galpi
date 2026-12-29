"""No remote scripts or persisted samples. Included in the dashboard CSP hash."""

EDITOR_CSS = """
.inspector{padding:12px;background:var(--bg);margin:8px 0;border-radius:10px}
.inspector summary{overflow-wrap:anywhere}
.inspector details{padding:10px;margin:6px 0;border-radius:10px}
.mapping{border-left:3px solid var(--line);padding-left:14px;margin-top:14px}
.mapping h3,.mapping h4{margin:14px 0 6px}
.mapping .line button{font-size:13px;min-height:34px;padding:4px 12px}
.parameter{margin-top:10px;padding:12px;border-radius:10px;background:var(--bg)}
.parameter .fields{grid-template-columns:repeat(3,minmax(0,1fr));gap:4px 10px}
.parameter .line{margin-top:4px}
.parameter label{min-width:0}
@media(min-width:751px) and (max-width:925px){.parameter .fields{grid-template-columns:repeat(2,minmax(0,1fr))}}
.parameter .choices{display:flex;align-items:center;flex-wrap:wrap}
.mapping label,.test .fields label{display:block;font-size:13px;color:var(--sub)}
.mapping input,.mapping select,.test .fields input,.test .fields select{font-size:14px;color:var(--text)}
.sample pre,.inspector pre{white-space:pre-wrap;overflow-wrap:anywhere;max-height:260px;overflow:auto;margin:10px 0;
  font:13px/1.65 ui-monospace,monospace;background:var(--card);padding:10px;border-radius:8px;user-select:text}
.sample[open]{border:1px solid var(--line)}
.test .conditions{width:100%;min-width:0}
.test .fields{margin:8px 0}.test .fields label{min-width:0}
.operation-fields{margin-top:8px}
#mappingBox{min-width:0}
#mappingBox .inspector[open]{max-height:350px;overflow:auto}
#mappingBox .endpoint{word-break:break-all}
#readOnlyLabel{display:flex;align-items:flex-start;gap:6px;font-weight:600}
#readOnlyLabel input{margin:4px 0 0}
#fieldHint{margin:10px 0}
#discovery h3{margin-bottom:8px}
#catalog:empty{display:none}
.response-editor{min-width:0;scroll-margin-top:76px}
.field-browser,.field-preview{background:var(--bg);border-radius:10px;margin-top:12px;padding:12px}
.field-browser h4{margin:0 0 4px}
.candidates{max-height:232px;overflow:auto;margin-top:4px}
.candidate,.attribute{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr) auto;gap:8px;align-items:center}
.candidate{border-top:1px solid var(--line);font-size:13px;padding:5px 0}
.candidate span{color:var(--sub)}
.candidate button,.attribute .line button{min-height:34px;font-size:13px;padding:5px 10px}
.candidate button{min-width:64px}
.attribute{align-items:end;margin-top:8px}
.attribute .line{margin-bottom:6px;gap:4px}
.field-preview dl{margin:8px 0;font-size:14px;grid-template-columns:minmax(70px,30%) minmax(0,1fr)}
.field-preview dd{white-space:pre-wrap}
.field-preview .error{margin-top:0}
.field-preview small{display:block;margin-top:6px}
@media(max-width:750px){
 .attribute{grid-template-columns:1fr 1fr}
 .attribute .line {grid-column:1/-1}
 .candidate{grid-template-columns:1fr auto;gap:2px 6px}
 .candidate button{grid-row:1/3;grid-column:2}
}
@media(max-width:750px){
 .mapping{padding-left:8px}.parameter{padding:10px}.parameter .fields{grid-template-columns:repeat(2,minmax(0,1fr))}
 .mapping input,.mapping select,.test .fields input,.test .fields select{font-size:16px}
 .mapping .line{align-items:flex-start}
}
"""

EDITOR_HTML = """
<div class="block" id="discovery" hidden>
  <div class="line split"><h3 id="discoveryTitle">작업 불러오기</h3>
  <button id="discover" type="button" class="secondary">작업 불러오기</button></div>
  <small id="discoveryHint"></small>
  <p role="status" id="schemaChanges"></p>
  <div id="catalog"></div>
  <div id="mappingBox" hidden>
    <div class="fields operation-fields">
      <label>검색 기능<select id="operation-search"></select></label>
      <label>원문 조회 기능 (선택)<select id="operation-read"></select></label>
    </div>
    <div id="editor-search" class="mapping" hidden></div>
    <div id="editor-read" class="mapping" hidden></div>
    <div id="fieldHint"><small>반환 구조가 없거나 실제 응답과 다르면 우선 저장한 뒤 연결을 시험하세요.
      시험 결과의 원본 응답을 보며 수정할 수 있습니다.</small></div>
    <label id="readOnlyLabel"><input id="readOnly" type="checkbox">선택한 기능이 자료를 변경하지 않는 읽기 전용 작업임을 확인했습니다.</label>
  </div>
</div>
"""

EDITOR_SCRIPT = r"""
const roles = {search:'검색', read:'원문 조회'};
const fieldLabels = {list:'목록 경로', id:'식별자', title:'제목', body:'본문', url:'출처 URL', version:'판본', updated:'갱신 시각',cursor:'다음 페이지 커서 경로'};
const statLabels = {subject:'대상', period:'시점', value:'값', indicator:'지표', unit:'단위', source:'출처 기관',
  total:'전체 건수', pages:'전체 페이지 수'};
const statMetadata = key=>key==='total' || key==='pages';
const typeLabels = {string:'문자', number:'숫자', integer:'정수', boolean:'참·거짓', date:'날짜',array:'배열 (JSON)',object:'객체 (JSON)'};
const placements = {path:'주소 경로', query:'쿼리', body:'JSON 본문', argument:'도구 인수'};
let catalog = [], lastTest, reviewedSchema;
function selectField(options, value) {
  const select = node('select');
  for (const [key,text] of Object.entries(options)) select.add(new Option(text, key));
  if (value != null) select.value = value;
  return select;
}
function textField(value, limit, placeholder='') {
  const input = node('input');
  input.value = value ?? '';
  input.maxLength = limit;
  input.placeholder = placeholder;
  return input;
}
function labelled(text, control) {
  const label = node('label', text);
  label.append(control);
  return label;
}
function actionButton(text, run, cls='secondary') {
  const button = node('button',text,cls);
  button.type = 'button';
  button.onclick = run;
  return button;
}
function inspect(title, content, open=false) {
  const view = node('details','','inspector sample');
  view.append(node('summary', title),node('pre',typeof content==='string' ? content : JSON.stringify(content,null,2)));
  view.open = open;
  return view;
}
function labelFor(op) {
  return (op.method==='MCP' ? op.tool : op.name.startsWith(op.method+' ')?op.name:op.method+' '+op.name) +
    (op.description ? ' · '+op.description : '');
}
function inputRows(role) {
  return [...el('editor-'+role).querySelectorAll('.parameter')];
}
function updateIdChoices() {
  const picker = el('read-id_input');
  if (!picker) return;
  const chosen = picker.value;
  const names = inputRows('read').map(row=>row.querySelector('[data-key=name]').value.trim()).filter(Boolean);
  picker.replaceChildren(new Option('결과 식별자를 받을 항목 선택',''));
  for (const name of names) picker.add(new Option(name, name));
  picker.value = names.includes(chosen) ? chosen : '';
}
function addParameter(role, fields, param, method) {
  const row = node('div','','parameter');
  const grid = node('div','','fields');
  const location = method==='MCP' ? {argument:placements.argument} :
    method==='GET' ? {query:placements.query,path:placements.path} : {body:placements.body,query:placements.query,path:placements.path};
  if(param.structure){
    row.dataset.structure=JSON.stringify(param.structure);
    row.append(inspect('입력 JSON 구조 · 필수 항목 확인',param.structure,true));
  }
  const originalChoices = param.choices || [];
  const initialChoices = originalChoices.some(v=>String(v).includes(',')) ?
    JSON.stringify(originalChoices) : originalChoices.join(', ');
  const input = {
    name:textField(param.name,80,'서버에 전달할 이름'),
    label:textField(param.label,80,'비우면 변수 이름 표시'),
    type:selectField(typeLabels, param.type),
    in:selectField(location, param.in),
    default:textField(param.default,500,'생략 가능'),
    choices:textField(initialChoices,33000,'쉼표로 구분')
  };
  input.name.pattern = '[A-Za-z0-9_.\\x2d]{1,80}';
  input.name.required = true;
  if (role==='read') input.name.oninput = updateIdChoices;
  const captions = {name:'변수 이름',label:'화면 표시 이름',type:'자료형',in:'전달 위치',default:'기본값',choices:'선택 가능한 값'};
  for (const [key,control] of Object.entries(input)) {
    control.dataset.key = key;
    grid.append(labelled(captions[key],control));
  }
  const required = node('input');
  required.type = 'checkbox';
  required.dataset.key = 'required';
  required.checked = !!param.required;
  const check = node('label');
  check.append(required,document.createTextNode('필수 입력'));
  const actions = node('div','','line split choices');
  actions.append(check,actionButton('항목 삭제',()=>{
    row.remove();
    updateIdChoices();
    dirty = true;
  },'delete'));
  row.append(grid,actions);
  fields.append(row);
  updateIdChoices();
}
function asValue(type, raw) {
  if (type==='boolean' && (raw==='true' || raw==='false')) return raw==='true';
  if ((type==='number' || type==='integer') && Number.isFinite(Number(raw))) return Number(raw);
  return raw;
}
function getParameter(row) {
  const input = Object.fromEntries([...row.querySelectorAll('[data-key]')].map(c=>[c.dataset.key,c]));
  const type = input.type.value, param = {
    name:input.name.value.trim(), label:input.label.value.trim() || input.name.value.trim(),
    in:input.in.value, type, required:input.required.checked
  };
  if(['object','array'].includes(type)){
    if(!row.dataset.structure||JSON.parse(row.dataset.structure).type!==type)
      throw new Error('배열·객체는 명세에서 입력 구조를 다시 불러오세요.');
    param.structure=JSON.parse(row.dataset.structure);
  }
  if (input.default.value.trim()) param.default = asValue(type,input.default.value.trim());
  const choices = input.choices.value.trim();
  if (choices) {
    if (choices.startsWith('[')) {
      try {
        const values=JSON.parse(choices);
        if (!Array.isArray(values)) throw new TypeError();
        param.choices=values.map(v=>asValue(type,String(v)));
      } catch { throw new TypeError('선택 가능한 값은 쉼표로 나누거나 JSON 배열로 입력하세요.'); }
    } else param.choices=choices.split(',').map(v=>v.trim()).filter(Boolean).map(v=>asValue(type,v));
  }
  return param;
}

function responsePaths(sample, schema, listPath) {
  // Expand nested arrays in the schema into concrete paths, just like the trial
  // response. Only the selected list varies across results.
  const selected=listPath.replace(/^[\$@](\.|$)/,'');
  const arrays=new Set(), fields=new Map(), names=new Map();
  const parents=new Set(schema.filter(p=>p.type==='array').map(p=>p.path));
  function collect(path,text,label) {
    let relative=path;
    if (selected && !path.startsWith(selected+'.')) relative='@.'+path;
    else if (selected || arrays.has('$')) {
      const indexed=selected ? path.slice(selected.length+1) : path;
      if (!/^0(\.|$)/.test(indexed)) return;
      relative=indexed.replace(/^0(\.|$)/,'');
    }
    if (relative.length>240) return;
    fields.set(relative||'$',text);
    if (label) names.set(relative||'$',label);
  }
  for (const {path,type,label} of schema) {
    const parts=path.split('.'), expanded=[];
    if (path!=='$' && parents.has('$')) expanded.push('0');
    for (const [i,key] of parts.entries()) {
      if (i && parents.has(parts.slice(0,i).join('.'))) expanded.push('0');
      expanded.push(key);
    }
    const full=expanded.join('.');
    if (type==='array') arrays.add(full);
    else if (type!=='object') collect(full,'명세 · '+(Object.hasOwn(typeLabels,type)?typeLabels[type]:type),label);
  }
  function visit(value,path,depth) {
    if (depth>18 || path.length>240) return;
    if (Array.isArray(value)) arrays.add(path||'$');
    if (value && typeof value==='object') {
      for (const [key,child] of Object.entries(value)) {
        if (!key || key.trim()!==key || /[.\[\]*\x00-\x1f]/.test(key)) continue;
        visit(child,path ? path+'.'+key : key,depth+1);
      }
    } else collect(path,displayValue(value).slice(0,100));
  }
  if (sample!==undefined) visit(sample,'',0);
  return {arrays,fields,names};
}
function displayValue(value) {
  if (value==null || typeof value==='string' && !value.trim()) return '자료에 없음';
  return typeof value==='object' ? JSON.stringify(value) : String(value);
}
function findValue(value, path) {
  if (path==='$') return value;
  for (const key of path.replace(/^\$\./,'').split('.')) {
    if (!value || typeof value!=='object' || !Object.hasOwn(value,key)) return undefined;
    value=value[key];
  }
  return value;
}
function mapping(role) {
  const fields={};
  for (const key of Object.keys(fieldLabels)) {
    if(key==='cursor'&&role!=='search')continue;
    const path=el(role+'-'+key).value.trim();
    if (path) fields[key]=path;
  }
  const attributes=[...el(role+'-attributes').children].map(row=>({
    label:row.querySelector('[data-key=label]').value.trim(),
    path:row.querySelector('[data-key=path]').value.trim()
  }));
  const config={fields,attributes};
  if (role==='search' && el('search-statistics').checked) {
    config.statistics={};
    for (const input of el('stat-fields').querySelectorAll('[data-stat]')) {
      const key=input.dataset.stat, value=input.value.trim();
      if (value) config.statistics[key]=statMetadata(key) ? value.replace(/^[@$]\./,'') : value;
    }
  }
  return config;
}
function previewFields(target, sample, {fields,attributes,statistics}) {
  const list=fields.list ? findValue(sample,fields.list.replace(/^@\./,'')) : sample;
  const record=Array.isArray(list) ? list[0] : list;
  target.replaceChildren(node('b',sample===undefined ? '선택한 표시 항목' : '직전 시험의 첫 항목 미리보기'));
  if (sample!==undefined && fields.list && fields.list!=='$' && !Array.isArray(list)) {
    target.append(node('p','원본 응답 일부에서 이 목록을 찾지 못했습니다. 목록 경로를 확인하세요.','error'));
    return;
  }
  const preview = node('dl');
  function show(label,path) {
    if (!path) return;
    const value=path.startsWith('@.') ? findValue(sample,path.slice(2)) : findValue(record,path);
    const text=sample===undefined ? path : value===undefined ? '응답 일부에 없는 경로' : displayValue(value).slice(0,500);
    preview.append(node('dt',label),node('dd',text,sample!==undefined && value===undefined ? 'error' : ''));
  }
  show('제목',fields.title);
  for (const {label,path} of attributes) show(label || '항목',path);
  if (!attributes.some(a=>a.path===fields.body)) show('본문',fields.body);
  for (const key of ['url','version','updated']) show(fieldLabels[key],fields[key]);
  if (statistics) {
    for (const [key,label] of Object.entries(statLabels)) {
      const path=statistics[key];
      if (path) show('집계 · '+label, statMetadata(key) ? '@.'+path : path);
    }
  }
  if (preview.childElementCount) target.append(preview);
  target.append(node('small','직접 지정한 항목만 보여 줍니다. 자동 인식 항목과 실제 전달 내용은 저장 후 연결 시험에서 확인하세요.'));
}
function statisticFields(area, op, members, list, destination, redraw) {
  const check=node('input'), label=node('label'), group=node('fieldset'), grid=node('div','','fields');
  check.id='search-statistics';
  check.type='checkbox';
  check.checked=!!op.statistics;
  label.append(check,document.createTextNode('전체 집계 허용'));
  group.id='stat-fields';
  const params=node('datalist');
  params.id='stat-params';
  function refreshParams() {
    params.replaceChildren();
    for (const row of inputRows('search')) {
      const name=row.querySelector('[data-key=name]').value.trim();
      if (name && row.querySelector('[data-key=type]').value==='integer') params.append(new Option(name,name));
    }
  }
  const extras={fixed_unit:'단위가 비었을 때 쓸 기본 단위', page:'페이지 번호 입력 이름', page_size:'페이지 크기 입력 이름'};
  for (const [key,title] of Object.entries({...statLabels,...extras})) {
    const path=Object.hasOwn(statLabels,key);
    const input=textField(op.statistics?.[key],path?240:80,statMetadata(key)?'응답 전체 기준':'');
    input.dataset.stat=key;
    input.id='stat-'+key;
    input.required=['subject','period','value','total'].includes(key);
    if (path) input.setAttribute('list',statMetadata(key) ? 'stat-metadata' : members.id);
    else if (key!=='fixed_unit') {
      input.setAttribute('list',params.id);
      input.onfocus=refreshParams;
    }
    grid.append(labelled(title+(input.required?' (필수)':''),input));
  }
  group.append(node('small','목록 경로를 지정하고 아래에서 집계할 필드를 고르세요. 전체 건수와 페이지 수는 응답 전체에서 찾습니다. '+
    '페이지 번호는 1부터 시작하며 페이지 크기는 등록한 정수 기본값을 씁니다. 번호를 생략하면 한 번에 전체 자료가 올 때만 집계합니다.'),grid,params);
  function activate() {
    list.required=check.checked;
    group.hidden=group.disabled=!check.checked;
    for (const option of [...destination.options]) if (option.value.startsWith('stat-')) option.remove();
    if (check.checked) {
      for (const [key,title] of Object.entries(statLabels)) destination.add(new Option('집계 · '+title,'stat-'+key));
    }
  }
  activate();
  check.onchange=()=>{activate();redraw();};
  group.oninput=redraw;
  area.append(label,node('small','일반 문서나 목록만 조회할 때는 전체 집계를 설정할 필요가 없습니다.'),group);
}
function responseEditor(role, target, op, sample) {
  const area=node('div','','response-editor');
  area.id=role+'-response';
  area.append(node('h4','응답 필드'));
  if (sample!==undefined) area.append(inspect('직전 시험의 '+roles[role]+(current.template?' 처리 결과 일부':' 원본 응답 일부'),sample,!!current.error));
  if (op.paths?.length) area.append(inspect('반환 구조 보기',op.paths.map(p=>[p.path,p.label,p.type].filter(Boolean).join(' · ')).join('\n')));
  area.append(node('small','목록은 응답 전체에서 찾고 다른 필드는 각 항목에서 찾습니다. 중첩 경로는 점으로 구분하고 배열은 0부터 셉니다. 목록 밖의 값은 @.로 시작하세요.'));
  const grid=node('div','','fields operation-fields');
  const picker=node('select'), members=node('datalist'), metadata=node('datalist');
  picker.id=role+'-list-picker';
  members.id=role+'-item-options';
  const controls={};
  for (const [key,text] of Object.entries(fieldLabels)) {
    if(key==='cursor'&&role!=='search')continue;
    const control=controls[key]=textField(op.fields?.[key],240,key==='list' ? '전체 응답' : '자동 인식');
    control.id=role+'-'+key;
    if (key!=='list') control.setAttribute('list',members.id);
    grid.append(labelled(text,control));
    if (key==='list') grid.append(labelled('목록 선택',picker));
  }
  area.append(grid,members);
  if (role==='search') {
    metadata.id='stat-metadata';
    area.append(metadata);
  }
  const choices=node('div','','field-browser'), toolbar=node('div','','fields');
  const destination=selectField({attribute:'본문에 항목 추가', ...Object.fromEntries(
    Object.entries(fieldLabels).filter(([key])=>key!=='list'&&key!=='cursor'))});
  destination.id=role+'-destination';
  const filter=textField('',120,'경로나 값으로 찾기');
  filter.type='search';
  filter.onkeydown=event=>{if (event.key==='Enter') event.preventDefault();};
  filter.id=role+'-filter';
  toolbar.append(labelled('선택한 필드의 용도',destination),labelled('필드 찾기',filter));
  const candidates=node('div','','candidates');
  candidates.id=role+'-candidates';
  choices.append(node('h4',sample===undefined?'명세에서 고르기':'시험 응답에서 고르기'),toolbar,candidates);
  const attributes=node('div'), preview=node('div','','field-preview');
  attributes.id=role+'-attributes';
  preview.id=role+'-preview';
  let suggestions;
  function refresh() {
    const config=mapping(role);
    previewFields(preview,sample,config);
    const key=destination.value;
    const active=new Set(key==='attribute' ? config.attributes.map(a=>a.path) :
      [key.startsWith('stat-') ? el(key).value.trim() : config.fields[key]]);
    const meta=statMetadata(key.slice(5));
    for (const row of candidates.children) {
      if (!row.dataset.path) continue;
      const button=row.querySelector('button');
      row.hidden=meta && !row.dataset.path.startsWith('@.');
      button.disabled=active.has(row.dataset.path) || (meta && active.has(row.dataset.path.slice(2)));
      button.textContent=button.disabled ? '선택됨' : destination.value==='attribute' ? '추가' : '지정';
    }
    for (const row of attributes.children) {
      row.querySelector('.up').disabled=!row.previousElementSibling;
      row.querySelector('.down').disabled=!row.nextElementSibling;
    }
  }
  function addAttribute({label,path}={}) {
    if (attributes.childElementCount>=32) {
      notice('함께 표시할 항목은 32개까지 등록할 수 있습니다.',true);
      return;
    }
    const row=node('div','','attribute'), name=textField(label,80,'예시 지표'), field=textField(path,240,'예시 indicator.value');
    name.required=field.required=true;
    name.dataset.key='label';
    field.dataset.key='path';
    field.setAttribute('list',members.id);
    const buttons=node('div','','line');
    const up=actionButton('↑',()=>move(true),'secondary up'), down=actionButton('↓',()=>move(false),'secondary down');
    up.setAttribute('aria-label','항목 위로');
    down.setAttribute('aria-label','항목 아래로');
    function move(before) {
      if (before) row.previousElementSibling.before(row);
      else row.nextElementSibling.after(row);
      dirty=true;
      refresh();
    }
    buttons.append(up,down,actionButton('삭제',()=>{
      row.remove();
      dirty=true;
      refresh();
    },'delete'));
    row.append(labelled('표시 이름',name),labelled('필드 경로',field),buttons);
    attributes.append(row);
    return name;
  }
  function showCandidates() {
    const query=filter.value.trim().toLocaleLowerCase();
    candidates.replaceChildren();
    for (const [path,value] of suggestions.fields) {
      const label=suggestions.names.get(path);
      if (query && ![path,value,label].join(' ').toLocaleLowerCase().includes(query)) continue;
      const row=node('div','','candidate');
      row.dataset.path=path;
      const use=actionButton('',()=>{
        if (destination.value==='attribute') {
          if (!addAttribute({label:label || path.replace(/^@\./,'').slice(0,80),path})) return;
        } else if (destination.value.startsWith('stat-')) el(destination.value).value=path;
        else controls[destination.value].value=path;
        dirty=true;
        refresh();
      });
      row.append(node('b',label ? label+' · '+path : path),node('span',value),use);
      candidates.append(row);
    }
    if (!candidates.childElementCount) candidates.append(node('small','해당하는 항목이 없습니다.'));
    refresh();
  }
  function suggest() {
    const selected=controls.list.value.trim();
    suggestions=responsePaths(sample,op.paths||[],selected);
    picker.replaceChildren(new Option('직접 입력 또는 전체 응답',''),...[...suggestions.arrays].map(path=>new Option(path,path)));
    if (suggestions.arrays.has(selected)) picker.value=selected;
    picker.disabled=!suggestions.arrays.size;
    members.replaceChildren(...[...suggestions.fields.keys()].map(v=>new Option(v,v)));
    if (role==='search') metadata.replaceChildren(...[...suggestions.fields.keys()]
      .filter(v=>v.startsWith('@.')).map(v=>new Option(v,v)));
    choices.hidden=!suggestions.fields.size;
    showCandidates();
  }
  picker.onchange=()=>{
    controls.list.value=picker.value;
    dirty=true;
    suggest();
  };
  controls.list.oninput=suggest;
  destination.onchange=refresh;
  filter.oninput=showCandidates;
  const header=node('div','','line split');
  const add=actionButton('＋ 항목 직접 추가',()=>{
    const name=addAttribute();
    if (name) {
      dirty=true;
      refresh();
      name.focus();
    }
  });
  add.id=role+'-add-attribute';
  header.append(node('h4','본문에 함께 표시할 항목'),add);
  if (role==='read') {
    const copy=actionButton('검색 응답 설정 복사',()=>{
      if (!el('search-attributes')) return notice('먼저 검색 기능을 선택하세요.',true);
      const config=mapping('search');
      for (const [key,control] of Object.entries(controls)) control.value=config.fields[key] || '';
      attributes.replaceChildren();
      config.attributes.forEach(addAttribute);
      dirty=true;
      suggest();
    });
    copy.id='search-copy-to-read';
    header.append(copy);
  }
  if (role==='search') statisticFields(area,op,members,controls.list,destination,refresh);
  area.append(choices,header,node('small','문서의 담당 부서·요약, 표의 기준 시점·단위 등을 골라 표시 이름과 순서를 정하세요. 항목만 고르면 해당 항목만 본문에 들어갑니다.'),attributes,preview);
  target.append(area);
  for (const attribute of op.attributes||[]) addAttribute(attribute);
  grid.addEventListener('input',event=>{if (event.target!==controls.list) refresh();});
  attributes.oninput=refresh;
  suggest();
}
function selectedOp(role) {
  const index = el('operation-'+role).value;
  return index==='' ? null : catalog[Number(index)];
}
function renderOperation(role, sample) {
  const target = el('editor-'+role), op = selectedOp(role);
  target.replaceChildren();
  target.hidden = !op;
  if (!op) return;
  target.append(node('h3',roles[role]+' · '+op.name));
  if (op.description) target.append(node('p',op.description));
  const mcp = op.method==='MCP';
  const address = textField(mcp ? op.tool : op.endpoint,mcp ? 128 : 2048);
  address.id=role+(mcp?'-tool':'-endpoint');
  address.required=true;
  if (!mcp) {
    address.type='url';
    address.pattern='https://.+';
    address.setAttribute('list','routeHints');
  }
  address.oninput = ()=>{
    el('readOnly').checked=false;
    el('secret').value='';
    auth();
  };
  target.append(labelled(mcp?'도구 이름':op.method+' 연결 주소',address));
  const inputs = node('div');
  const heading = node('div','','line split');
  heading.append(node('h4','입력 항목'),actionButton('＋ 항목 추가',()=>{
    if (inputRows(role).length>=32) return notice('입력 항목은 기능별로 32개까지 등록할 수 있습니다.',true);
    addParameter(role,inputs,{},op.method);
    dirty=true;
    inputs.lastElementChild.querySelector('input').focus();
  }));
  target.append(heading,inputs);
  for (const param of op.inputs) addParameter(role,inputs,param,op.method);
  if (role==='read') {
    const picker = node('select');
    picker.id='read-id_input';
    picker.required=true;
    target.append(labelled('검색 결과의 식별자를 받을 입력 항목',picker));
    updateIdChoices();
    const names = op.inputs.map(p=>p.name);
    const candidate = op.id_input || names.find(v=>/^(id|key|url)$/i.test(v)) || (names.length===1 ? names[0] : '');
    picker.value=candidate || '';
  }
  responseEditor(role,target,op,sample);
}

function effectiveAddress() {
  return (el('search-endpoint') || el('endpoint')).value.trim();
}
function sameOrigin(a,b) {
  try { return new URL(a).origin===new URL(b).origin; } catch { return false; }
}
function selectOperations(operations, item=null, result={}) {
  catalog=operations;
  const openapi=current.kind==='openapi' && !item?.template;
  const enabled=openapi || catalog.length>0;
  el('mappingBox').hidden = !enabled;
  el('readOnly').checked = !!item?.read_only;
  el('readOnly').required = enabled;
  el('tools').hidden = !!item?.template || current.kind!=='mcp' || enabled;
  el('parameters').hidden = !!item?.template || !['get','mcp'].includes(current.kind) || enabled;
  el('search_tool').required = !el('tools').hidden;
  for (const role of Object.keys(roles)) {
    const select = el('operation-'+role);
    select.required = enabled && role==='search';
    select.replaceChildren(new Option(role==='search' ? '검색 작업 선택' : '검색 결과만 사용',''));
    catalog.forEach((op,index)=>{
      const option = new Option(labelFor(op)+(op.unavailable?' · '+op.unavailable:''), String(index));
      option.disabled=!!op.unavailable;
      select.add(option);
    });
    if (item?.operations?.[role]) select.value = String(catalog.indexOf(item.operations[role]));
    renderOperation(role,role==='search'?result.sample:result.read_sample);
    select.onchange=()=>{
      const previous = effectiveAddress();
      renderOperation(role);
      el('readOnly').checked=false;
      if (el('secret').value && !sameOrigin(previous,effectiveAddress())) {
        el('secret').value='';
        notice('작업의 접속 대상이 달라 인증값을 지웠습니다. 작업 주소를 확인하고 다시 입력하세요.',true);
      }
      auth();
      dirty=true;
    };
  }
  const catalogBox = el('catalog');
  catalogBox.replaceChildren();
  if (catalog.length) {
    const summary = node('details','','inspector');
    summary.append(node('summary',(item?'저장한 작업':'불러온 작업')+' '+catalog.length+'개 · 전체 구조 보기'));
    for (const op of catalog) {
      const info = node('details');
      info.append(node('summary',labelFor(op)));
      if (op.unavailable) info.append(node('p',op.unavailable,'error'));
      if (op.endpoint) info.append(node('small',op.endpoint,'endpoint'));
      info.ontoggle = ()=>{
        if (!info.open || info.querySelector('pre')) return;
        const rows = op.inputs.map(i=>i.name+' · '+i.type+(i.required?' · 필수':''));
        const paths=(op.paths||[]).map(p=>[p.path,p.label,p.type].filter(Boolean).join(' · '));
        info.append(node('pre',['입력 항목',...rows,'','반환 구조',...paths].join('\n')));
      };
      summary.append(info);
    }
    catalogBox.append(summary);
  }
}
function prepareDiscovery(item) {
  const openapi=!item.template && item.kind==='openapi', mcp=!item.template && item.kind==='mcp';
  el('endpointLabel').textContent = openapi ? '명세 주소 또는 파일의 기준 주소' : '연결 주소';
  el('endpoint').required = !openapi;
  el('schemaChanges').textContent='';
  if (openapi) el('endpoint').value='';
  el('specFileBox').hidden = !openapi;
  el('specFile').value='';
  el('clearSpec').hidden=true;
  el('discovery').hidden = !openapi && !mcp;
  el('discoveryTitle').textContent = openapi?'API 작업 선택':'MCP 도구 선택';
  el('discover').textContent = openapi?'명세 불러오기':'도구 불러오기';
  el('discoveryHint').textContent = openapi ?
    '파일을 선택하면 주소는 상대 경로의 기준으로만 사용합니다. 주소만 입력하면 해당 서버로 명세를 요청하며 입력한 인증값이 전달됩니다.' :
    '입력한 주소와 인증정보로 도구 목록을 요청합니다. 직접 입력한 검색·조회 설정 대신 목록에서 작업을 선택할 수 있습니다.';
  const result = lastTest?.id===item.id && lastTest?.revision===item.revision ? lastTest : null;
  // Keep field suggestions for this review only, apart from the saved configuration.
  if(item.template) return selectOperations([], {...item,operations:{}});
  const operations={};
  for (const [role,op] of Object.entries(item.operations || {}))
    operations[role]={...op,paths:reviewedSchema?.paths[role] || []};
  selectOperations(Object.values(operations),{...item,operations},result || {});
}
async function discover() {
  if (busy) return;
  const file = current.kind==='openapi' && el('specFile').files[0];
  const endpoint = el('endpoint').value.trim();
  if (!file && !endpoint) return notice(current.kind==='mcp'?'MCP 서버 주소를 입력하세요.':'주소를 입력하거나 명세 파일을 선택하세요.',true);
  if (endpoint && !el('endpoint').reportValidity()) return;
  if (file && file.size>2*1024*1024) return notice('2MB 이하인 JSON 또는 YAML 파일을 선택하세요.',true);
  if (catalog.length && !confirm('목록을 다시 불러오면 입력 항목과 응답 필드 선택을 초기화합니다. 계속할까요?')) return;
  const authKind=file?'none':el('auth').value;
  const payload = {kind:current.kind,endpoint,auth:authKind};
  if (authKind!=='none') {
    if (!sameOrigin(endpoint,effectiveAddress()))
      return notice('명세와 작업의 서버가 다릅니다. 작업 인증값을 다른 서버에 보낼 수 없습니다. 명세 파일을 이용하세요.',true);
    if (!el('secret').value) return notice('목록을 요청할 때는 인증값을 다시 입력하세요.',true);
    payload.secret=el('secret').value;
    if (authKind==='header') payload.header=el('header').value.trim();
  }
  if (file) {
    busy=root.inert=true;
    try {
      payload.document=await file.text();
      if (!payload.document.trim()) return notice('명세 파일이 비어 있습니다.',true);
    } catch { return notice('파일을 읽지 못했습니다.',true); }
    finally { busy=root.inert=false; }
  }
  await send('discover',payload);
}
function discovered(operations) {
  const changes=[];
  for(const [role,old] of Object.entries(current.operations||{})){
    const next=operations.find(o=>o.method===old.method&&
      (o.method==='MCP'?o.tool===old.tool:o.endpoint===old.endpoint));
    if(!next||next.unavailable){changes.push(roles[role]+' 작업 주소·이름·지원 여부');continue;}
    for(const field of old.inputs){
      const after=next.inputs.find(v=>v.name===field.name);
      if(!after||['in','type','required','structure','choices','default'].some(k=>JSON.stringify(field[k])!==JSON.stringify(after[k])))
        changes.push(roles[role]+' 입력 '+field.name);
    }
    for(const f of next.inputs)if(!old.inputs.some(v=>v.name===f.name))changes.push(roles[role]+' 새 입력 '+f.name);
    if(next.paths?.length)for(const [key,path] of Object.entries(old.fields)){
      if(path&&path!=='$'&&!next.paths.some(p=>p.path===path||p.path.endsWith('.'+path)))
        changes.push(roles[role]+' 응답 '+key);
    }
  }
  el('schemaChanges').textContent=changes.length?
    '저장 설정과 차이 확인 · '+changes.join(', ')+' — 입력·응답을 검토하고 다시 시험하세요.':'';

  dirty=true;
  selectOperations(operations);
  auth();
  if (!operations.some(op=>!op.unavailable)) {
    notice('선택할 수 있는 작업이 없습니다. 작업 목록에서 주소와 지원 여부를 확인하세요.',true);
  } else {
    notice('작업 '+operations.length+'개를 불러왔습니다. 검색 기능을 선택하세요.');
    el('operation-search').focus();
  }
}
function collectOperations(c) {
  if (el('mappingBox').hidden) return;
  c.operations={};
  for (const role of Object.keys(roles)) {
    const op=selectedOp(role);
    if (!op) continue;
    const endpoint=op.method==='MCP'?c.endpoint:el(role+'-endpoint').value.trim();
    const {fields,attributes,statistics}=mapping(role);
    const saved={name:op.name,method:op.method,endpoint,fields,inputs:inputRows(role).map(getParameter)};
    if (statistics) saved.statistics=statistics;
    if (attributes.length) {
      if (new Set(attributes.map(a=>a.label)).size!==attributes.length ||
          new Set(attributes.map(a=>a.path)).size!==attributes.length)
        throw new Error(roles[role]+'에서 표시 이름이나 필드 경로가 중복되었습니다.');
      saved.attributes=attributes;
    }
    if (op.method==='MCP') saved.tool=el(role+'-tool').value.trim();
    if (role==='read') saved.id_input=el('read-id_input').value;
    c.operations[role]=saved;
  }
  if (!c.operations.search) throw new Error('목록을 불러오고 검색 기능을 선택하세요.');
  c.endpoint=c.operations.search.endpoint;
  c.read_only=el('readOnly').checked;
  for (const key of ['search_tool','read_tool','search_param','read_param']) delete c[key];
}
function trialField(field,role,values) {
  let control;
  const options=field.choices || (field.type==='boolean'?[true,false]:null);
  if (options?.length) {
    control=node('select');
    control.add(new Option('선택',''));
    for (const value of options) control.add(new Option(String(value),String(value)));
  } else {
    control=textField('',field.structure?4096:500,field.structure?JSON.stringify(field.structure):'');
    control.type = ['number','integer'].includes(field.type)?'number':field.type==='date'?'date':'text';
    if (field.type==='number') control.step='any';
  }
  control.dataset.operation=role;
  control.dataset.name=field.name;
  control.required=!!field.required;
  control.value=Object.hasOwn(values,field.name)?values[field.name]:(field.default??'');
  control.dataset.initialValue=String(field.default??'');
  return control;
}
function testInputs(item, last={}) {
  const tester=el('conditions');
  tester.replaceChildren();
  tester.hidden=!item.operations;
  el('query').parentElement.hidden=!!item.operations;
  el('testHint').textContent=item.operations ?
    '입력한 시험 조건을 전송합니다.'+(guidance(item)?' 첫 결과의 이용 안내도 확인합니다.':item.operations.read?' 첫 검색 결과의 식별자로 원문 조회도 시험합니다.':'')+' 비공개 정보는 넣지 마세요.' :
    '시험 검색어를 등록한 주소로 보냅니다. 개인정보와 비공개 정보는 입력하지 마세요.';
  if (!item.operations) return;
  const search=new Map();
  for (const role of Object.keys(roles)) {
    const op=item.operations[role];
    if (!op) continue;
    const inputs=op.inputs.filter(p=>p.name!==op.id_input);
    if (!inputs.length) continue;
    const grid=node('div','','fields');
    tester.append(node('b',roles[role]+' 조건'),grid);
    for (const field of inputs) {
      const values=(role==='search'?last.values:last.read_values)||{};
      const control=trialField(field,role,values);
      if (role==='search') search.set(field.name,control);
      else if (search.has(field.name)) {
        const source=search.get(field.name);
        const sync=()=>{if (!control.dataset.edited) control.value=source.value;};
        source.addEventListener('input',sync);
        if (!control.value) sync();
        else if (control.value!==source.value) control.dataset.edited='1';
        control.oninput=()=>control.dataset.edited='1';
      }
      control.disabled=!!item.blocked;
      grid.append(labelled((field.label || field.name)+(field.required?' (필수)':''),control));
    }
  }
}
function testValues(role) {
  return Object.fromEntries([...el('conditions').querySelectorAll('[data-operation='+role+']')]
    .filter(c=>c.value.trim()).map(c=>[c.dataset.name,c.value.trim()]));
}
function renderSamples(result) {
  const area=el('samples');
  area.replaceChildren();
  for (const role of Object.keys(roles)) {
    const sample=role==='search'?result.sample:result.read_sample;
    if (sample===undefined) continue;
    const view=inspect((role==='read' && guidance(current)?'이용 안내':roles[role])+(current.template?' 처리 결과 일부':' 원본 응답 일부'),sample,!!current.error);
    view.id='sample-'+role;
    area.append(view);
    if (!current.managed && !current.template) {
      const button=actionButton(roles[role]+' 응답에서 항목 고르기',()=>{
        edit(current);
        el(role+'-response').scrollIntoView({block:'start'});
      });
      button.id='edit-sample-'+role;
      area.append(button);
    }
  }
}
function exportSettings(item) {
  const box=el('exportSettings');
  box.replaceChildren();
  if (item.managed || !item.operations || (item.template && !templates[item.template])) return;
  const key='source-'+item.id;
  const row={key};
  for (const prop of ['kind','name','description','endpoint','auth','header','personal','oauth','audience','users','orgs','models','operations','read_only'])
    if (Object.hasOwn(item,prop)) row[prop]=item[prop];
  if (item.template) {row.template=item.template; delete row.operations;}
  if (item.auth!=='none') row.secret_file='secrets/'+key+'.token';
  const view=inspect('서버 설정용 JSON 보기',row);
  view.querySelector('pre').before(node('p',
    'connectors 배열에 복사하면 새 항목으로 등록됩니다. 내부 연결의 routes와 인증 파일 경로는 이관할 서버에서 지정하세요. 인증값은 포함하지 않습니다.'));
  box.append(view);
}
"""
