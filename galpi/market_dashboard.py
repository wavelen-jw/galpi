"""Market administration in the same-origin connector dashboard."""
from .tool_market_store import bundles_enabled

MARKET_CSS = """
#market-panel .connector-grid{margin-top:12px}
#market-nav{padding:12px;background:var(--card);border:1px solid var(--line);border-radius:14px}
#market-panel #market-nav p{margin:4px 0 0;font-size:13px}
#market-nav label{font-weight:600;display:flex;align-items:center}
#market-nav>div:last-child{flex:1 1 380px;max-width:570px}
#market-panel #market-report-reason{white-space:pre-wrap;background:var(--bg);padding:12px;border-radius:8px}
#market-panel #market-list .connection{overflow-wrap:anywhere}
#market-panel .market-filters{display:grid;gap:6px;grid-template-columns:repeat(2,minmax(0,1fr))}
#market-panel .market-filters select{padding-inline:6px}
#market-panel article{margin:0}
#market-list{margin:10px 0;overflow:auto;max-height:68vh}
#market-list [aria-current=true]{box-shadow:inset 3px 0 var(--accent)}
#market-editor{display:block}
#market-editor .line:has(input[type=checkbox]){margin:14px 0}
#market-panel dd{white-space:pre-line}
#market-title{overflow-wrap:anywhere}
#market-summary:empty{margin:0}
#market-panel small{overflow-wrap:anywhere}
@media(max-width:750px){#market-list{max-height:180px}#market-panel aside h2{margin-bottom:4px}}
"""


def market_panel():
    bundles = bundles_enabled()
    option = '<option value="bundle">묶음</option>' if bundles else ""
    return f"""
<div id="market-panel" hidden>
<div class="line split" id="market-nav" hidden>
<div class="line" role="group" aria-label="마켓 관리">
<button id="market-items-tab" class="secondary" aria-pressed="true">게시 관리</button>
<button id="market-reports-tab" class="secondary" aria-pressed="false">신고 관리</button>
</div>
<div><label><input type="checkbox" id="market-approval">스킬·플러그인{'·묶음' if bundles else ''} 게시 전 관리자 승인</label>
<p>변경 후 접수한 신청부터 적용됩니다. 이미 대기 중인 건은 직접 처리하세요.</p></div>
</div>
<div class="connector-grid">
<aside>
<div class="line split"><h2><span id="market-section">업무도구</span> <span id="market-count"></span></h2>
<button class="secondary" id="market-refresh">새로고침</button></div>
<input type="search" id="market-search" aria-label="게시 도구 찾기" placeholder="이름, 등록자, 키워드 검색">
<div class="market-filters">
<select id="market-kind" aria-label="도구 유형">
<option value="">전체 유형</option><option value="skill">스킬</option><option value="plugin">플러그인</option>
<option value="connector">커넥터</option>{option}</select>
<select id="market-filter" aria-label="처리 상태"></select>
</div>
<div id="market-list"></div>
</aside>
<div>
<article id="market-report" hidden>
<h2 id="market-report-title" tabindex="-1"></h2>
<p id="market-report-info"></p>
<h3>신고 사유</h3><p id="market-report-reason"></p>
<small id="market-report-note"></small>
<div class="line end">
<button class="secondary" id="market-review-current">현재 게시 정보 보기</button>
<button id="market-resolve">신고 처리 완료</button>
</div>
</article>
<article id="market-detail" hidden>
<div class="line split"><h2 id="market-title" tabindex="-1"></h2><span id="market-status"></span></div>
<p id="market-description"></p>
<dl id="market-summary"></dl>
<div class="line end">
<button id="market-approve">게시 승인</button>
<button class="delete" id="market-reject">반려</button>
<button class="secondary" id="market-recommend"></button>
<button class="delete" id="market-stop">게시 중지</button>
</div>
<form id="market-editor" class="block" autocomplete="off">
<h3>커넥터 게시 정보</h3>
<p>이름과 설명, 이용 조건을 확인하세요. 사용 예에는 공개 가능한 정보만 입력하세요.</p>
<div class="fields">
<label>업무 분야<select id="market-field" required></select></label>
<label>키워드<input id="market-tags" placeholder="쉼표로 구분 · 8개까지" maxlength="256"></label>
<label class="span">사용 예<input id="market-example" required maxlength="300" placeholder="연도별 예산 집행 자료 찾기"></label>
<label>게시 범위<select id="market-scope" required>
<option value="">범위 선택</option><option value="org">특정 기관</option><option value="all">갈피 전체</option>
</select></label>
<label id="market-org-box" hidden>게시 기관<select id="market-org" required disabled></select></label>
</div>
<label class="line"><input type="checkbox" required id="market-confirm"><span id="market-confirm-text"></span></label>
<div class="line end"><button id="market-publish">마켓에 게시</button></div>
</form>
<p id="market-unavailable" hidden>커넥터의 연결 상태와 활성화 여부를 확인한 뒤 게시하세요.</p>
</article>
</div>
</div>
</div>
"""


MARKET_SCRIPT = r"""
(function marketAdmin() {
  const get = id => el('market-'+id);
  const editor = get('editor');
  const states = {private:'미게시',public:'게시 중',pending:'승인 대기',rejected:'반려',stopped:'게시 중지',outdated:'판본 변경'};
  let catalogue, currentItem, requested;

  function badge(item) {
    const label = (item.live?'v'+item.version+' ':'')+(states[item.status] || '미게시');
    return node('span',label,'badge'+(item.status==='public' ? ' ok' : ''));
  }
  function reference(item) {
    const {kind,id,version,revision} = item;
    return {kind,id,version,revision};
  }
  function line(label, text) {
    if (Array.isArray(text)) text = text.join('\n');
    if (text) get('summary').append(node('dt',label),node('dd',text));
  }
  function options(id, entries, picked, placeholder) {
    const menu = get(id);
    menu.replaceChildren(new Option(placeholder,''));
    for (const entry of entries) menu.append(new Option(entry,entry));
    menu.value = entries.includes(picked) ? picked : '';
  }
  function audience() {
    get('org-box').hidden = get('org').disabled = get('scope').value!=='org';
  }
  const kinds = {skill:'스킬', plugin:'플러그인', connector:'커넥터', bundle:'묶음'};
  const permissions = {ai:'AI 호출','chat.read':'대화 읽기','files.read':'첨부 읽기','chat.write':'대화에 전달',
    'sources.read':'자료원 조회','document.propose':'온편집 제안',storage:'개인 저장소'};
  function pluginPermissions(values) {
    return values.length ? values.map(p=>Object.hasOwn(permissions,p)?permissions[p]:p).join(' · ') : '없음';
  }
  function scopeLabel(item) {
    return item.scope==='org' ? item.org : '갈피 전체';
  }
  const reportStates = {open:'미처리',resolved:'처리 완료'};
  let reports = false;
  function filters(reportMode) {
    reports = reportMode;
    get('section').textContent = reports ? '신고' : '업무도구';
    get('items-tab').setAttribute('aria-pressed',String(!reports));
    get('reports-tab').setAttribute('aria-pressed',String(reports));
    get('search').value = get('kind').value = '';
    get('search').placeholder = reports ? '도구 이름, 신고 사유 검색' : '이름, 등록자, 키워드 검색';
    const menu = get('filter');
    menu.replaceChildren(new Option('전체 상태',''));
    for (const [value,label] of Object.entries(reports ? reportStates : {...states,recommended:'추천'}))
      menu.append(new Option(label,value));
  }
  function matches() {
    const query = get('search').value.toLocaleLowerCase().trim();
    const kind = get('kind').value;
    const filter = get('filter').value;
    return (reports ? catalogue.reports : catalogue.items).filter(item=>{
      if (kind && item.kind!==kind) return false;
      const state = reports ? (item.resolved?'resolved':'open') : item.status;
      if (filter==='recommended' ? !item.recommended : filter && filter!==state && !(filter==='public' && item.published))
        return false;
      const values = reports ? [item.name,item.reason] :
        [item.name,item.live?.name,item.author,item.description,item.field,...item.tags];
      return values.join(' ').toLocaleLowerCase().includes(query);
    });
  }
  function renderList(items) {
    const list = get('list');
    list.replaceChildren();
    get('count').textContent = items.length;
    if (!items.length) list.append(node('p','표시할 항목이 없습니다.','empty'));
    for (const item of items) {
      const button = actionButton('', () => change(() => view(item,true)), 'connection');
      const row = node('div','','line split');
      const tag = reports ? node('span',item.resolved?'처리 완료':'미처리',item.resolved?'badge':'badge bad') : badge(item);
      row.append(node('b',item.name || '삭제된 도구'), tag);
      const summary = reports ? [kinds[item.kind],when(item.created)] :
        [kinds[item.kind],item.author,item.live?'v'+item.live.version+' 게시 중':'',item.recommended?'추천':''];
      button.append(row,node('small',summary.filter(Boolean).join(' · ')));
      if (item===currentItem) button.setAttribute('aria-current','true');
      list.append(button);
    }
  }
  function when(seconds) {
    return new Date(seconds*1000).toLocaleString('ko-KR',{timeZone:'Asia/Seoul'});
  }
  function focus(title) {
    title.focus({preventScroll:true});
    if (title.getBoundingClientRect().top < 30 || title.getBoundingClientRect().bottom > innerHeight)
      title.scrollIntoView({block:'center'});
  }
  function reportDetail(item, jump) {
    const title = get('report-title');
    title.textContent = item.name || '삭제된 도구';
    get('report-info').textContent = [kinds[item.kind], '신고 판본 '+item.version,
      when(item.created)+' (한국 시간)',item.resolved?'처리 완료':'미처리'].join(' · ');
    get('report-reason').textContent = item.reason;
    const found = catalogue.items.find(row=>row.kind===item.kind && row.id===item.source);
    get('report-note').textContent = !found ? '현재 마켓에 등록되어 있지 않습니다.' :
      (found.live || found).version!==item.version ? '신고 판본과 현재 판본이 다릅니다. 처리 전에 변경 내용을 확인하세요.' :
      found.live ? '신고된 v'+found.live.version+'이 현재 게시 중입니다. 게시를 중지하면 변경 신청도 함께 종료됩니다.' :
      '게시 중지는 게시 관리에서 별도로 선택하세요. 신고 처리 상태만 변경됩니다.';
    get('review-current').hidden = !found;
    get('review-current').onclick = () => {filters(false); view(found,true);};
    get('resolve').hidden = item.resolved;
    if (jump) focus(title);
  }
  function view(pick, jump=false) {
    const items = matches();
    const item = pick && items.find(i=>i.kind===pick.kind && i.id===pick.id) || items[0];
    currentItem = item;
    dirty = false;
    renderList(items);
    get('detail').hidden = !item || reports;
    get('report').hidden = !item || !reports;
    if (!item) return;
    if (reports) return reportDetail(item,jump);
    const title = get('title');
    const connector = item.kind==='connector';
    const pending = item.status==='pending', published = item.status==='public';
    title.textContent = item.name;
    get('description').textContent = item.description;
    get('status').replaceChildren(badge(item));
    get('summary').replaceChildren();
    line('유형',kinds[item.kind]);
    line('등록자',item.author);
    if (item.live) {
      const live = item.live;
      line('현재 게시','v'+live.version+' · '+live.name+' · '+scopeLabel(live));
      if (item.kind==='plugin') line('현재 권한',pluginPermissions(live.permissions));
      line('신청 판본','v'+item.version+' · '+states[item.status]);
    } else line('판본',item.version);
    line('이용 조건',item.conditions);
    line('필요 권한',item.kind==='plugin' ? pluginPermissions(item.permissions) : item.permissions);
    if (item.live && item.kind==='plugin') {
      const added = item.permissions.filter(p=>!item.live.permissions.includes(p));
      if (added.length) line('추가 권한',pluginPermissions(added));
    }
    line(item.kind==='bundle'?'구성':'포함 자료',item.materials);
    if (item.kind==='bundle') {
      line('예시 질문',item.questions);
      (item.reviewMembers||[]).forEach((tool,index)=>{
        const label = String(index+1)+'. '+(tool?kinds[tool.kind]:'도구');
        if (!tool) return line(label,'이용할 수 없는 도구');
        line(label,[tool.name+' · '+tool.author,'필요 권한 · '+pluginPermissions(tool.permissions)]);
      });
    }
    if (item.status!=='private') line(item.live?'신청 범위':'게시 범위',scopeLabel(item));
    if (!connector) {
      line('업무 분야',item.field);
      line('키워드',item.tags.join(' · '));
      line('사용 예',item.example);
    }
    if (item.kind!=='bundle') line('최근 30일','이용자 '+item.users.toLocaleString('ko-KR')+'명 · 이용 '+item.uses.toLocaleString('ko-KR')+'회'+
      (Number.isInteger(item.repeaters) ? ' · 이틀 이상 이용한 사람 '+item.repeaters.toLocaleString('ko-KR')+'명' : ''));
    get('stop').hidden = !item.published && !['public','outdated'].includes(item.status);
    get('approve').hidden = get('reject').hidden = !pending;
    get('approve').disabled = !item.available;
    get('recommend').hidden = !published;
    get('recommend').textContent = item.recommended?'추천 해제':'관리자 추천';
    get('recommend').setAttribute('aria-pressed',String(!!item.recommended));
    get('unavailable').hidden = item.available;
    get('unavailable').textContent = connector ? '커넥터의 연결 상태와 활성화 여부를 확인한 뒤 게시하세요.' :
      '원본과 게시 판본의 상태를 확인하세요.';
    editor.hidden = !connector || !item.available;
    editor.reset();
    options('field',catalogue.fields,item.field,'분야 선택');
    get('tags').value = item.tags.join(', ');
    get('example').value = item.example;
    get('scope').value = item.status==='private' ? '' : item.scope;
    options('org',catalogue.orgs,item.org,'기관 선택');
    get('scope').querySelector('[value=org]').disabled = catalogue.orgs.length===0;
    get('confirm-text').textContent = '판본 '+item.version+'의 게시 정보와 범위를 확인했습니다.';
    get('publish').textContent = item.status==='public' ? '게시 정보 변경' : '마켓에 게시';
    audience();
    if (jump) focus(title);
  }
  async function request(action, extra={}, message='') {
    if (busy) return;
    busy = root.inert = true;
    root.setAttribute('aria-busy','true');
    notice('게시 정보를 확인하고 있습니다…');
    try {
      const {response,updated} = await post({action:'market.'+action,...extra});
      if (!response.ok) return notice(updated.error || updated.detail || '목록과 권한을 다시 확인하세요.',true);
      catalogue = updated;
      const pick = requested || currentItem;
      requested = undefined;
      get('approval').checked = !!updated.approval;
      get('items-tab').textContent = '게시 관리 · 대기 '+updated.items.filter(i=>i.status==='pending').length;
      get('reports-tab').textContent = '신고 관리 · 미처리 '+updated.reports.filter(i=>!i.resolved).length;
      get('nav').hidden = root.inert = false;
      view(pick);
      notice(message);
    } catch {
      notice('게시 정보를 확인하지 못했습니다. 로그인 상태를 확인하고 새로고침하세요.',true);
    } finally {
      if (catalogue) get('approval').checked = !!catalogue.approval;
      busy = root.inert = false;
      root.removeAttribute('aria-busy');
    }
  }
  get('scope').onchange = audience;
  get('search').oninput = () => {
    if (!catalogue) return;
    if (dirty) renderList(matches());
    else view(currentItem);
  };
  for (const id of ['kind','filter']) get(id).onchange = get('search').oninput;
  get('refresh').onclick = () => change(() => request('list'));
  for (const id of ['items','reports']) get(id+'-tab').onclick = () => change(() => {
    filters(id==='reports');
    view();
  });
  get('approval').onchange = event => {
    const approval = event.target.checked;
    if (dirty && !confirm('저장하지 않은 변경 사항을 버릴까요?')) {
      event.target.checked = catalogue.approval;
      return;
    }
    request('approval',{approval},approval?'게시 승인제를 켰습니다.':'게시 승인제를 껐습니다.');
  };
  get('approve').onclick = () => {
    const question = currentItem.live && currentItem.kind==='bundle' ?
      '현재 게시 중인 묶음을 확인한 v'+currentItem.version+'으로 교체할까요?' : currentItem.live ?
      'v'+currentItem.version+'을 신청 범위로 게시할까요? 기존 사용자는 업데이트할 때까지 설치한 판본으로 작업할 수 있습니다.' :
      '확인한 판본과 범위로 마켓에 게시할까요?';
    if (confirm(question))
      request('approve',reference(currentItem),'게시를 승인했습니다.');
  };
  get('reject').onclick = () => {
    const live = currentItem.live;
    const kept = live ? ' 현재 게시 중인 v'+live.version+'은 유지됩니다.' : '';
    if (confirm('이 게시 신청을 반려할까요?'+kept))
      request('reject',reference(currentItem),'게시 신청을 반려했습니다.'+kept);
  };
  get('recommend').onclick = () => change(() => {
    const recommended = !currentItem.recommended;
    request('recommend',{...reference(currentItem),recommended},
      recommended?'추천 도구로 등록했습니다.':'추천을 해제했습니다.');
  });
  get('resolve').onclick = () => {
    if (confirm('이 신고를 처리 완료로 표시할까요? 게시 상태는 유지됩니다.'))
      request('resolve',{report:currentItem.id},'신고 처리를 완료했습니다.');
  };
  editor.oninput = event => {
    if (event.target!==get('confirm')) get('confirm').checked=false;
    dirty = true;
  };
  editor.onsubmit = event => {
    event.preventDefault();
    const tags = [...new Set(get('tags').value.split(',').map(t=>t.trim()).filter(Boolean))];
    const example = get('example').value.trim();
    if (tags.length>8 || tags.some(tag=>Array.from(tag).length>24)) return notice('키워드는 24자 이내로 8개까지 입력하세요.',true);
    if (!example) return notice('사용 예를 입력하세요.',true);
    const scope = get('scope').value;
    request('publish',{...reference(currentItem),field:get('field').value,tags,example,scope,
      ...(scope==='org'?{org:get('org').value}:{}),confirm:get('confirm').checked},'마켓에 게시했습니다.');
  };
  get('stop').onclick = () => {
    const question = currentItem.live && currentItem.status==='pending' ?
      '현재 게시 중인 v'+currentItem.live.version+'의 마켓 게시를 중지하고 v'+currentItem.version+' 신청도 취소할까요?' :
      '이 도구의 마켓 게시를 중지할까요?';
    if (confirm(question+' 직접 공유는 유지됩니다.'))
      request('stop',reference(currentItem),'마켓 게시를 중지했습니다.');
  };
  registerPanel('market','업무도구 마켓', () => {
    get('detail').hidden = get('report').hidden = get('nav').hidden = true;
    get('list').replaceChildren();
    filters(false);
    request('list');
  }, () => {
    editor.reset();
    catalogue = currentItem = requested = undefined;
  });
  get('open').onclick = () => {
    requested = {kind:'connector',id:current.id};
    get('tab').click();
  };
  if (location.hash==='#market') get('tab').click();
})();
"""
