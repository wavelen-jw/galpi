"""Market administration in the same-origin connector dashboard."""

MARKET_CSS = """
#market-panel .connector-grid{margin-top:12px}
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

MARKET_PANEL = """
<div id="market-panel" hidden>
<div class="connector-grid">
<aside>
<div class="line split"><h2>커넥터 게시 <span id="market-count"></span></h2>
<button class="secondary" id="market-refresh">새로고침</button></div>
<input type="search" id="market-search" aria-label="게시 도구 찾기" placeholder="이름, 등록자, 키워드 검색">
<div id="market-list"></div>
</aside>
<div>
<article id="market-detail" hidden>
<div class="line split"><h2 id="market-title" tabindex="-1"></h2><span id="market-status"></span></div>
<p id="market-description"></p>
<dl id="market-summary"></dl>
<div class="line end">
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
    return node('span',states[item.status] || '미게시','badge'+(item.status==='public' ? ' ok' : ''));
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
  function renderList() {
    const list = get('list');
    list.replaceChildren();
    const query = get('search').value.toLocaleLowerCase().trim();
    const items = catalogue.items.filter(item => item.kind==='connector' &&
      [item.name,item.author,item.description,item.field,...item.tags].join(' ').toLocaleLowerCase().includes(query));
    get('count').textContent = items.length;
    if (!items.length) list.append(node('p',query?'검색 결과가 없습니다.':'등록한 커넥터가 없습니다.','empty'));
    for (const item of items) {
      const button = actionButton('', () => change(() => view(item)), 'connection');
      const row = node('div','','line split');
      row.append(node('b',item.name),badge(item));
      button.append(row,node('small',[item.field,item.author].filter(Boolean).join(' · ')));
      if (item===currentItem) button.setAttribute('aria-current','true');
      list.append(button);
    }
  }
  function view(item) {
    currentItem = item;
    dirty = false;
    renderList();
    get('detail').hidden = !item;
    if (!item) return;
    const title = get('title');
    title.textContent = item.name;
    get('description').textContent = item.description;
    get('status').replaceChildren(badge(item));
    get('summary').replaceChildren();
    line('등록자',item.author);
    line('판본',item.version);
    line('이용 조건',item.conditions);
    line('필요 권한',item.permissions);
    if (item.status==='public') line('게시 범위',item.scope==='org' ? item.org : '갈피 전체');
    get('stop').hidden = !['public','outdated','pending'].includes(item.status);
    get('unavailable').hidden = item.available;
    editor.hidden = !item.available;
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
    title.focus({preventScroll:true});
    if (title.getBoundingClientRect().top < 30 || title.getBoundingClientRect().bottom > innerHeight)
      title.scrollIntoView({block:'center'});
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
      const match = pick && updated.items.find(i=>i.kind===pick.kind && i.id===pick.id);
      root.inert = false;
      view(match || updated.items.find(i=>i.kind==='connector'));
      notice(message);
    } catch {
      notice('게시 정보를 확인하지 못했습니다. 로그인 상태를 확인하고 새로고침하세요.',true);
    } finally {
      busy = root.inert = false;
      root.removeAttribute('aria-busy');
    }
  }
  get('scope').onchange = audience;
  get('search').oninput = () => { if (catalogue) renderList(); };
  get('refresh').onclick = () => change(() => request('list'));
  editor.oninput = event => {
    if (event.target!==get('confirm')) get('confirm').checked=false;
    dirty = true;
  };
  editor.onsubmit = event => {
    event.preventDefault();
    const tags = [...new Set(get('tags').value.split(',').map(t=>t.trim()).filter(Boolean))];
    const example = get('example').value.trim();
    if (tags.length>8 || tags.some(tag=>tag.length>24)) return notice('키워드는 24자 이내로 8개까지 입력하세요.',true);
    if (!example) return notice('사용 예를 입력하세요.',true);
    const scope = get('scope').value;
    request('publish',{...reference(currentItem),field:get('field').value,tags,example,scope,
      ...(scope==='org'?{org:get('org').value}:{}),confirm:get('confirm').checked},'마켓에 게시했습니다.');
  };
  get('stop').onclick = () => {
    if (confirm('이 도구의 마켓 게시를 중지할까요? 직접 공유는 유지됩니다.'))
      request('stop',reference(currentItem),'마켓 게시를 중지했습니다.');
  };
  registerPanel('market','업무도구 마켓', () => {
    get('detail').hidden = true;
    get('list').replaceChildren();
    get('search').value = '';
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
