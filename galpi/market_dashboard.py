"""Market administration in the same-origin connector dashboard."""
from .tool_market_store import bundles_enabled

MARKET_CSS = """
#market-form-activity .line{flex-wrap:wrap}
#market-form-activity form{margin-top:16px}
#market-form-activity input{width:27ch;max-width:100%}
#market-form-activity table{width:100%;border-collapse:collapse;text-align:left;font-size:14px}
#market-form-activity :is(td,th){padding:9px;border-bottom:1px solid var(--line);white-space:nowrap;text-align:left}
#market-form-activity th{background:var(--bg)}
#market-form-activity small{display:block;margin:8px 0}
#market-form-activity .metrics-scroll{max-height:390px;overflow:auto}
#market-form-activity tr[aria-current=true]{background:color-mix(in srgb,var(--ok) 8%,transparent)}
#market-panel .connector-grid{margin-top:12px}
#market-panel details{border:1px solid var(--line);border-radius:12px;margin:12px 0;padding:12px;background:var(--card)}
#market-panel summary{font-weight:650;cursor:pointer}
#market-panel #market-controls{display:grid;gap:12px;grid-template-columns:repeat(auto-fit,minmax(min(310px,100%),1fr))}
#market-panel #market-controls article{display:grid;gap:10px;align-content:start;min-width:0}
#market-panel #market-controls h3{margin:0}
#market-panel #market-controls button{justify-self:end}
#market-panel #market-duty{margin-top:12px;font-weight:600}
#market-panel #market-handover label{display:block;margin:8px 0}
#market-panel #market-resume-box{border:2px solid var(--bad);padding:14px;border-radius:12px}
#market-nav{padding:12px;background:var(--card);border:1px solid var(--line);border-radius:14px}
#market-panel #market-nav p{margin:4px 0 0;font-size:13px}
#market-nav label{font-weight:600;display:flex;align-items:center}
#market-nav>div:last-child{flex:1 1 380px;max-width:525px}
#market-nav label+label{margin-top:6px}
#market-panel .review-text{display:block;white-space:pre-wrap;background:var(--bg);padding:12px;border-radius:8px;
  max-height:320px;overflow:auto;overflow-wrap:anywhere;font:inherit;color:inherit}
#market-panel textarea{font:inherit;color:inherit;padding:8px 12px;width:100%;background:var(--bg);resize:vertical;
  margin-top:4px;border:1px solid var(--line);border-radius:10px}
#market-review-content iframe{width:100%;height:420px;border:1px solid var(--line);border-radius:10px;background:white}
#market-inspection{margin-bottom:12px}
#market-panel #market-review-confirm-label{margin-top:12px}
#market-comparison{padding:12px;margin-bottom:16px;border:1px solid var(--line);border-radius:12px;overflow-wrap:anywhere}
#market-comparison .diff-pair{display:grid;gap:8px;grid-template-columns:repeat(2,minmax(0,1fr));margin:6px 0 12px}
#market-comparison .diff-pair pre{margin:4px 0;font:inherit}
#market-comparison mark{color:inherit;background:color-mix(in srgb,var(--ok) 20%,transparent)}
#market-comparison .diff-pair>div:first-child mark{background:color-mix(in srgb,var(--bad) 18%,transparent)}
#market-comparison #market-compare-detail pre{font:13px/1.6 monospace}
#market-panel #market-feedback-box{display:block;margin-top:14px}
#market-panel #market-feedback-box small{display:block}
#market-block.delete{background:var(--bad);color:var(--card)}
#market-panel select{max-width:100%}
#market-panel #market-list .connection{overflow-wrap:anywhere}
#market-panel .market-filters{display:grid;gap:6px;grid-template-columns:repeat(2,minmax(0,1fr))}
#market-panel .market-filters select{padding-inline:6px}
#market-area:not([hidden])+#market-filter{grid-column:1/-1}
#market-panel article{margin:0}
#market-list{margin:10px 0;overflow:auto;max-height:68vh}
#market-list [aria-current=true]{box-shadow:inset 3px 0 var(--accent)}
#market-editor{display:block}
#market-more-fields{display:flex;flex-wrap:wrap;gap:6px 14px;padding:6px 0}
#market-more-fields label:not([hidden]){display:flex;align-items:center;gap:6px}
#market-more-fields input{width:auto}
#market-editor .line:has(input[type=checkbox]){margin:14px 0}
#market-panel dd{white-space:pre-line}
#market-title{overflow-wrap:anywhere}
#market-summary:empty{margin:0}
#market-panel small{overflow-wrap:anywhere}
@media(max-width:750px){#market-list{max-height:180px}#market-panel aside h2{margin-bottom:4px}
#market-comparison .diff-pair{grid-template-columns:minmax(0,1fr)}}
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
<button id="market-editions-tab" class="secondary" aria-pressed="false">버전 차단</button>
<button id="market-history-tab" class="secondary" aria-pressed="false">처리 이력</button>
</div>
<div id="market-site-controls" hidden><label><input type="checkbox" id="market-approval">기관 마켓 · 스킬·플러그인{'·묶음' if bundles else ''} 게시 전 관리자 승인</label>
<label id="market-all-label" hidden><input type="checkbox" id="market-all-approval">온AI 전체 마켓 · 게시 전 관리자 승인</label>
<label><input type="checkbox" id="market-sharing">스킬 전체 회원 직접 공유 허용</label>
<p>마켓 승인은 새 게시 신청부터 적용됩니다. 전체 회원 직접 공유를 끄면 기존 전체 공유도 중단됩니다. 특정인·업무공간 공유와 마켓 게시는 유지됩니다.</p></div>
</div>
<div id="market-duty"></div>
<details id="market-operations" hidden><summary>운영 점검</summary>
<p id="market-alerts"></p><div id="market-space"></div>
<small>최근 30일 이용 집계 기준입니다. 용량은 계정별 플러그인 작업과 개인 저장값의 합계입니다.</small></details>
<div id="market-resume-box" hidden>
<b>복구 확인 대기</b>
<p>사용자 실행과 공유를 일시 중지했습니다. 백업 이후의 계정 정지, 위임, 게시 중지, 버전 차단, 자료원과 직접 공유 변경을 대조하세요. 재개 전에 누락된 제한을 다시 설정하세요.</p>
<label>확인 기록<input id="market-resume-note" maxlength="500"></label>
<button id="market-resume">확인 후 재개</button>
</div>
<details id="market-form-activity" hidden>
<summary>문서 취합 운영 현황</summary>
<form class="line" id="market-form-query">
<label>취합 번호 또는 작업번호<input id="market-form-code" type="search" maxlength="24" placeholder="전체 취합" autocomplete="off"></label>
<label>진행 상태<select id="market-form-state">
<option value="all">전체</option><option value="soon">기한 3일 이내</option>
<option value="late">기한 경과</option><option value="old">개설 7일 이상 미완료</option>
</select></label>
<button type="submit">조회</button></form>
<small>정식 문서 취합 기준입니다. 담당자에게 취합 번호를 받아 조회하세요. 기한과 장기 미완료 필터는 반영되지 않은 대상이 있는 미마감 건에 적용합니다.</small>
<div role="status" id="market-form-message"></div>
<div class="metrics-scroll" id="market-form-stats"></div>
<div class="line" id="market-form-pages"></div>
<small>파일 용량은 원본 서식·교체판·제출 이력·합본·보고서를 판본별로 합산합니다. 공동편집 임시 데이터는 제외합니다.</small>
<small>최근 24시간의 AI 보고서 저장 건수, 회원 제출용 초안 완료 건수, 외부 초안 요청과 예약 비용(미국 센트)을 표시합니다. 실제 청구액은 다를 수 있습니다.</small>
<div id="market-form-events"></div>
</details>
<details id="market-access" hidden>
<summary>공유 정책과 담당자 관리</summary>
<div id="market-controls" class="block">
<article>
<h3>직접 공유 범위</h3>
<label>적용 대상<select id="market-policy-org"></select></label>
<label>스킬<select id="market-policy-skill"></select></label>
<label>플러그인<select id="market-policy-plugin"></select></label>
<label>빈 서식 직접 공유<select id="market-policy-form">
<option value="inherit">스킬 기준 따름</option><option value="open">허용</option>
<option value="org">기관 내부만</option><option value="market">직접 공유 중지</option></select></label>
<label>표 가져오기 · 성명·사번·주소 등 추가 점검<select id="market-policy-sheet">
<option value="basic">기본 검사만</option><option value="warn">경고 후 확인</option><option value="block">전달 차단</option>
</select></label><small>개인정보·인증정보 패턴 차단은 항상 적용합니다. 전체와 소속 기관 중 엄격한 기준을 적용합니다.</small>
<fieldset><legend>문서 취합 · 외부 제출과 비회원 체험</legend>
<label>제출 경로<select id="market-external"><option value="guest">초대받은 비회원 포함</option><option value="member">로그인 필요</option><option value="off">외부 제출 중지</option></select></label>
<label><input type="checkbox" id="market-trial"> 비회원 체험 열기</label>
<label>체험 시간(분)<input type="number" min="1" max="1440" id="market-minutes"></label>
<label>최대 인원<input type="number" min="1" max="100" id="market-people"></label>
<label>파일 크기(MiB)<input type="number" min="1" max="8" id="market-mib"></label>
<label>외부 작성 AI<select id="market-model"><option value="">사용 안 함</option><option value="solar">Solar</option><option value="luna">Luna</option><option value="inkling">Inkling</option><option value="internal_1">폐쇄망 내부 모델 1</option><option value="internal_2">폐쇄망 내부 모델 2</option><option value="internal_3">폐쇄망 내부 모델 3</option><option value="internal_4">폐쇄망 내부 모델 4</option><option value="internal_5">폐쇄망 내부 모델 5</option><option value="internal_6">폐쇄망 내부 모델 6</option><option value="internal_7">폐쇄망 내부 모델 7</option><option value="internal_8">폐쇄망 내부 모델 8</option></select></label>
<label>요청별 24시간 비용 상한 (미국 센트)<input type="number" min="1" max="100000" id="market-cents"></label>
<label>요청별 24시간 최대 초안 수<input type="number" min="1" max="20" id="market-calls"></label>
<small>전체 정책에서 허용한 범위 안에서만 사용합니다. 비회원 체험은 전체 설정을 따릅니다.</small></fieldset>
<small id="market-minimum"></small>
<small>양쪽 기관과 전체 정책 중 가장 좁은 범위를 즉시 적용합니다. 제한을 풀면 기존 직접 공유도 재개됩니다. 마켓만 허용할 때에는 새 게시에 검수가 필요합니다.</small>
<label>정책 변경 사유<input id="market-policy-reason" maxlength="500"></label>
<button id="market-policy-save">공유 정책 저장</button>
</article>
<article id="market-delegation">
<h3>기관별 담당자</h3>
<label>담당자 선택<select id="market-person"></select></label>
<label>역할<select id="market-role"><option value="">위임 해제</option><option value="reviewer">검수 담당자</option><option value="manager">기관 관리자</option></select></label>
<small>검수 담당자는 소속 기관의 신청 검수와 승인·반려를 맡습니다. 기관 관리자는 기관 공유 정책, 추천, 게시 중지, 소유권 이전도 담당합니다.</small>
<label>위임 변경 사유<input id="market-role-reason" maxlength="500"></label>
<button id="market-delegate">역할 저장</button>
<div id="market-assigned"></div>
</article>
</div>
</details>
<div class="connector-grid">
<aside>
<div class="line split"><h2><span id="market-section">업무도구</span> <span id="market-count"></span></h2>
<button class="secondary" id="market-refresh">새로고침</button></div>
<small class="block" id="market-count-scope" hidden></small>
<input type="search" id="market-search" aria-label="게시 도구 찾기" placeholder="이름, 등록자, 분야, 키워드 검색">
<div class="market-filters">
<select id="market-kind" aria-label="도구 유형">
<option value="">전체 유형</option><option value="skill">스킬</option><option value="plugin">플러그인</option>
<option value="connector">커넥터</option>{option}<option value="policy" hidden>정책</option></select>
<select id="market-area" aria-label="업무 분야"></select>
<select id="market-filter" aria-label="처리 상태"></select>
</div>
<div id="market-history-tools" hidden>
<button class="secondary" id="market-earlier">이전 200건 더 보기</button>
<button class="secondary" id="market-export">조회 이력 CSV</button>
<small>불러온 이력 중 현재 검색 결과만 내보냅니다. 사유와 의견은 제외됩니다.</small></div>
<div id="market-list"></div>
</aside>
<div>
<article id="market-edition" hidden>
<div class="line split"><h2 id="market-edition-title" tabindex="-1"></h2><span id="market-edition-state"></span></div>
<dl id="market-edition-info"></dl>
<p class="block">긴급 차단은 해당 버전의 실행과 온AI 연계를 중단합니다. 제작자와 직접 공유·마켓 사용자에게 모두 적용되며 다른 버전과 개인 저장 데이터는 유지됩니다.</p>
<label><span id="market-block-label">차단 사유</span>
<textarea id="market-block-reason" rows="2" maxlength="500" required placeholder="처리 이력에 남길 사유를 입력하세요."></textarea></label>
<small>관리자에게만 보입니다. 개인정보나 인증정보는 적지 마세요.</small>
<div class="line end"><button id="market-block">긴급 차단</button></div>
</article>
<article id="market-history-detail" hidden>
<h2 id="market-history-title" tabindex="-1"></h2>
<dl id="market-history-info"></dl>
<small class="block">한국 시간으로 표시합니다. 이전 이력은 목록에서 더 불러오세요.</small>
</article>
<article id="market-report" hidden>
<h2 id="market-report-title" tabindex="-1"></h2>
<p id="market-report-info"></p>
<h3>신고 사유</h3><p id="market-report-reason" class="review-text"></p>
<small id="market-report-note"></small>
<label class="block" id="market-report-memo">처리 사유 (선택)
<input maxlength="500" id="market-resolution" placeholder="개인정보나 인증정보를 제외하고 입력하세요."></label>
<div class="line end">
<button class="secondary" id="market-report-edition">신고 버전 차단 관리</button>
<button class="secondary" id="market-review-current">현재 게시 정보 보기</button>
<button id="market-resolve">신고 처리 완료</button>
</div>
</article>
<article id="market-detail" hidden>
<div class="line split"><h2 id="market-title" tabindex="-1"></h2><span id="market-status"></span></div>
<p id="market-description"></p>
<dl id="market-summary"></dl>
<div id="market-inspection" class="block" hidden>
<button type="button" id="market-inspect" class="secondary">검수 자료 확인</button>
<div id="market-review-content" hidden>
<h3>버전 검수</h3>
<p id="market-review-summary"></p>
<div id="market-review-warnings" class="bad"></div>
<section id="market-form-review" hidden></section>
<section id="market-comparison" hidden>
<h3>게시본과 신청본 비교</h3>
<p id="market-compare-summary"></p>
<div id="market-compare-fields"></div>
<label id="market-compare-label">변경 파일<select id="market-compare-file"></select></label>
<div id="market-compare-detail"></div>
<button type="button" id="market-compare-original" class="secondary" hidden>신청 파일 원문 보기</button>
</section>
<div id="market-review-instructions" hidden>
<b id="market-review-title"></b><div class="review-text"></div>
</div>
<div id="market-review-files">
<label>포함 파일<select id="market-review-file"></select></label>
<pre id="market-review-text" class="review-text" hidden></pre>
<div class="line">
<button id="market-review-previous" class="secondary" hidden>이전 구간 보기</button>
<button id="market-review-more" class="secondary" hidden>다음 구간 보기</button>
</div>
</div>
<div class="line"><button id="market-review-preview" class="secondary" hidden>격리 미리보기</button>
<small id="market-preview-note" hidden>실제 개인정보를 입력하지 마세요. 온AI 연계와 외부 연결은 제공되지 않습니다.</small></div>
<div id="market-review-frame"></div>
<label id="market-review-confirm-label" class="line"><input type="checkbox" id="market-review-confirm">공개할 내용과 필요 권한, 게시 범위를 확인했습니다.</label>
</div>
</div>
<label id="market-feedback-box" hidden>제작자에게 전달할 검수 의견 (반려 시 필수)
<textarea id="market-feedback" rows="2" maxlength="500" placeholder="보완할 항목과 다시 신청할 때 확인할 점을 적어 주세요."></textarea>
<small>승인·반려 시 제작자에게 전달됩니다. 개인정보나 인증정보를 포함하지 마세요.</small></label>
<label class="block" id="market-memo" hidden>관리자 전용 메모 (선택)
<input maxlength="500" id="market-reason" placeholder="개인정보나 인증정보를 제외하고 입력하세요."></label>
<div class="line end">
<button class="secondary" id="market-manage-edition">버전 차단 관리</button>
<button id="market-approve">게시 승인</button>
<button class="delete" id="market-reject">반려</button>
<button class="secondary" id="market-recommend"></button>
<button class="delete" id="market-stop">게시 중지</button>
</div>
<details id="market-handover" hidden>
<summary>게시본 소유권 이전</summary>
<p id="market-handover-summary"></p>
<small>기존 직접 공유를 해제합니다. 새 담당자에게는 게시본과 게시 자료만 넘어갑니다. 비공개 초안, 개인 저장값, 인증과 작업 기록은 이전하지 않습니다.</small>
<label>새 담당자<select id="market-successor"></select></label>
<label>이전 사유<input maxlength="500" id="market-transfer-note"></label>
<button id="market-transfer">소유권 이전</button>
</details>
<form id="market-editor" class="block" autocomplete="off">
<h3>커넥터 게시 정보</h3>
<p>이름과 설명, 이용 조건을 확인하세요. 사용 예에는 공개 가능한 정보만 입력하세요.</p>
<div class="fields">
<label>대표 업무 분야<select id="market-field" required></select></label>
<label>키워드<input id="market-tags" placeholder="쉼표로 구분 · 8개까지" maxlength="256"></label>
<div class="span">추가 업무 분야 · 선택<div id="market-more-fields" role="group" aria-label="추가 업무 분야"></div></div>
<label class="span">사용 예<input id="market-example" required maxlength="300" placeholder="연도별 예산 집행 자료 찾기"></label>
<label>게시 범위<select id="market-scope" required>
<option value="">범위 선택</option><option value="org">특정 기관</option><option value="all">온AI 전체</option>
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
  const states = {private:'미게시',public:'게시 중',pending:'승인 대기',rejected:'반려',stopped:'게시 중지',outdated:'버전 변경'};
  let catalogue, currentItem, requested;

  function versionOf(item, edition=item) {
    return item.kind==='skill' ? edition.version.slice(0,12) : 'v'+edition.version;
  }
  function badge(item) {
    const label = (item.live?versionOf(item)+' ':'')+(states[item.status] || '미게시');
    return node('span',label,'badge'+(item.status==='public' ? ' ok' : ''));
  }
  function reference(item) {
    const {kind,id,version,revision} = item;
    return {kind,id,version,revision};
  }
  function line(label, text, target='summary') {
    if (Array.isArray(text)) text = text.join('\n');
    if (text) get(target).append(node('dt',label),node('dd',text));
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
  const kinds = {skill:'스킬', plugin:'플러그인', connector:'커넥터', bundle:'묶음', policy:'정책'};
  const permissions = {'sheet.read':'표 파일 읽기','sheet.write':'표 파일 내보내기',ai:'AI 호출','chat.read':'대화 읽기','files.read':'첨부 읽기','chat.write':'대화에 전달',
    'sources.read':'자료원 조회','document.propose':'온편집 제안',storage:'개인 저장소'};
  function pluginPermissions(values) {
    return values.length ? values.map(p=>Object.hasOwn(permissions,p)?permissions[p]:p).join(' · ') : '없음';
  }
  function scopeLabel(item) {
    return item.scope==='org' ? item.org : '온AI 전체';
  }
  const tabs = {items:'업무도구', reports:'신고', editions:'플러그인 버전', history:'처리 이력'};
  let tab = 'items';
  function filters(next) {
    tab = next;
    get('history-tools').hidden = tab!=='history'||!catalogue.history;
    get('section').textContent = tabs[tab];
    for (const id of Object.keys(tabs)) get(id+'-tab').setAttribute('aria-pressed',String(tab===id));
    get('search').value = get('kind').value = '';
    get('area').value = '';
    get('area').hidden = tab!=='items';
    get('kind').hidden = tab==='editions';
    get('kind').querySelector('[value=policy]').hidden = tab!=='history';
    get('search').placeholder = {items:'이름, 등록자, 분야, 키워드 검색', reports:'도구 이름, 신고 사유 검색',
      editions:'앱 이름, 버전, 등록자 검색',history:'이름, 처리자, 처리 사유 검색'}[tab];
    const menu = get('filter');
    menu.replaceChildren(new Option(tab==='history'?'전체 처리':'전체 상태',''));
    const entries = tab==='items' ? {...states,recommended:'추천'} :
      tab==='reports' ? {open:'미처리',resolved:'처리 완료'} :
      tab==='editions' ? {blocked:'차단 중',allowed:'미차단'} :
      Object.fromEntries((catalogue.history||[]).map(event=>[event.action,event.action]));
    if(tab==='items'&&catalogue?.storageStats)
      for(const alert of ['7일 이상 대기','담당자 확인','30일 미사용','연결 점검'])entries[alert]=alert;
    for (const [value,label] of Object.entries(entries)) menu.append(new Option(label,value));
  }
  function issues(i){
    const labels=[];
    if(i.status==='pending'&&i.waitingSince&&Date.now()/1000-i.waitingSince>=7*86400)labels.push('7일 이상 대기');
    if(i.needsOwner)labels.push('담당자 확인');
    if(i.published&&!i.uses&&i.created&&Date.now()/1000-i.created>=30*86400)labels.push('30일 미사용');
    if(i.kind==='connector'&&i.published&&!i.available)labels.push('연결 점검');
    return labels;
  }
  function operations(data){
    const stats=data.storageStats;
    get('operations').hidden=!stats;
    get('space').replaceChildren();
    get('alerts').textContent='';
    if(!stats)return;
    const checks=data.items.flatMap(issues);
    const alerts=checks.length+data.nearQuota+data.expiring;
    get('operations').querySelector('summary').textContent='운영 점검'+(alerts?' · 확인 필요 '+alerts+'건':'');
    get('operations').querySelector('summary').setAttribute('aria-live','polite');
    get('alerts').textContent=['7일 이상 대기','담당자 확인','30일 미사용','연결 점검']
      .map(label=>label+' '+checks.filter(x=>x===label).length+'건').join(' · ')+
      ' · 개인 작업 한도 90% 이상 '+data.nearQuota+'건 · 15분 내 인증 만료 '+data.expiring+'건';
    for(const [org,info] of Object.entries(stats)){
      get('space').append(node('p',org+' · 작업 '+info.works+'건 · '+(info.size/1024).toFixed(1)+' KiB'));
    }
    if(!Object.keys(stats).length)get('space').textContent='저장한 작업이 없습니다.';
    get('earlier').disabled=data.history.length<200;
  }
  function matches() {
    const query = get('search').value.toLocaleLowerCase().trim();
    const kind = get('kind').value;
    const area = tab==='items' && get('area').value;
    const filter = get('filter').value;
    return (catalogue[tab] || []).filter(item=>{
      if (area && !(item.fields||[item.field]).includes(area)) return false;
      if (kind && item.kind!==kind) return false;
      const state = tab==='reports' ? (item.resolved?'resolved':'open') : tab==='editions' ?
        (item.blocked?'blocked':'allowed') : tab==='history' ? item.action : item.status;
      const flagged=tab==='items'&&filter&&issues(item).includes(filter);
      if (!flagged && (filter==='recommended' ? !item.recommended : filter && filter!==state && !(filter==='public' && item.published)))
        return false;
      const values = [item.name,item.live?.name,item.author,item.description,...(item.fields||[item.field]),...(item.tags||[]),
        item.actor,item.action,item.reason,item.feedback,item.scope,item.version?'v'+item.version:'',item.source,item.id];
      return values.join(' ').toLocaleLowerCase().includes(query);
    });
  }
  function editionBadge(item) {
    return node('span',item.blocked?'차단 중':'미차단',item.blocked?'badge bad':'badge');
  }
  function renderList(items) {
    const list = get('list');
    list.replaceChildren();
    get('count').textContent = items.length;
    get('count-scope').hidden = tab!=='items';
    if (tab==='items') {
      const parts=['관리 권한과 필터 기준'];
      for (const [key,label] of [['skill','스킬'],['plugin','플러그인'],['connector','커넥터'],['bundle','묶음']]) {
        const n=items.filter(item=>item.kind===key).length;
        if(n) parts.push(label+' '+n+'건');
      }
      get('count-scope').textContent=parts.join(' · ')+'. 게시 전 신청도 포함하며 커넥터는 기능별로 셉니다. 기본 에이전트는 검수 대상에서 제외합니다.';
    }
    if (!items.length) list.append(node('p','표시할 항목이 없습니다.','empty'));
    for (const item of items) {
      const button = actionButton('', () => change(() => view(item,true)), 'connection');
      const row = node('div','','line split');
      let title = item.name || '삭제된 도구', tag, summary;
      if (tab==='editions') {
        title += ' · v'+item.version;
        tag = editionBadge(item);
        summary = [item.mode.toUpperCase(),item.author,item.direct?'직접 공유':'',item.market?'마켓':''];
      } else if (tab==='history') {
        title = item.name || kinds[item.kind];
        tag = node('span',item.action,'badge');
        summary = [item.actor,when(item.created)];
      } else if (tab==='reports') {
        tag = node('span',item.resolved?'처리 완료':'미처리',item.resolved?'badge':'badge bad');
        summary = [kinds[item.kind],when(item.created)];
      } else {
        tag = badge(item);
        summary = [kinds[item.kind],item.author,...issues(item),item.live?versionOf(item,item.live)+' 게시 중':'',
          item.recommended?'추천':'',item.blocked?'실행 차단 중':''];
      }
      row.append(node('b',title), tag);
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
  function editionLink(button,kind,id,version) {
    const row = kind==='plugin' && catalogue.editions?.find(e=>e.id===id && e.version===version);
    get(button).hidden = !row;
    get(button).onclick = row ? () => change(() => {filters('editions'); view(row,true);}) : null;
  }
  function editionDetail(item,jump) {
    const title = get('edition-title');
    title.textContent = item.name+' · v'+item.version;
    get('edition-state').replaceChildren(editionBadge(item));
    const target = 'edition-info';
    get(target).replaceChildren();
    line('등록자',item.author,target);
    line('유형',item.mode.toUpperCase(),target);
    line('앱 ID',item.id,target);
    const paths = [item.direct?'직접 공유':'',item.market?'마켓':''].filter(Boolean);
    line('공유 경로',paths.join(' · ') || '이전 버전',target);
    line('필요 권한',pluginPermissions(item.permissions),target);
    line('최근 사유',item.reason,target);
    get('block-reason').value = '';
    get('block-label').textContent = item.blocked?'차단 해제 사유 (필수)':'차단 사유 (필수)';
    get('block').textContent = item.blocked?'차단 해제':'긴급 차단';
    get('block').className = item.blocked?'':'delete';
    get('block').disabled = true;
    if (jump) focus(title);
  }
  function historyDetail(item,jump) {
    const title = get('history-title');
    title.textContent = item.action;
    const target = 'history-info';
    get(target).replaceChildren();
    line('처리 시각',when(item.created),target);
    line('처리자',item.actor,target);
    line('소유권 이전',item.handover,target);
    line('유형',kinds[item.kind],target);
    line('대상',item.name,target);
    line('식별자',item.source,target);
    line('버전',item.version,target);
    line('범위',item.scope,target);
    line('제작자 전달',item.feedback,target);
    line('관리자 메모',item.reason || '입력하지 않음',target);
    if (jump) focus(title);
  }
  let reviewToken, previewRun;
  function releasePreview() {
    get('review-frame').replaceChildren();
    get('review-preview').textContent = '격리 미리보기';
    if (!previewRun) return;
    post({action:'market.releasePreview',run:previewRun}).catch(()=>{});
    previewRun = undefined;
  }
  function resetReview() {
    releasePreview();
    reviewToken = undefined;
    get('inspect').hidden = false;
    get('review-content').hidden = true;
    get('review-confirm').checked = false;
    get('review-instructions').lastElementChild.textContent = get('review-text').textContent = '';
    get('review-summary').textContent = '';
    get('review-warnings').replaceChildren();
    get('form-review').replaceChildren();
    get('form-review').hidden = true;
    get('comparison').hidden = true;
    get('compare-summary').textContent = '';
    get('compare-fields').replaceChildren();
    get('compare-detail').replaceChildren();
    get('compare-file').replaceChildren();
    get('compare-file').onchange = get('compare-original').onclick = null;
    get('review-file').replaceChildren();
    get('review-more').onclick = get('review-previous').onclick = null;
  }
  function pair(target,before='',after='') {
    // Highlight the changed span without interpreting any source as HTML.
    const old = Array.from(before), submitted = Array.from(after);
    let start = 0, end = 0;
    const length = Math.min(old.length,submitted.length);
    while(start<length && old[start]===submitted[start]) start++;
    while(end<length-start && old.at(-1-end)===submitted.at(-1-end)) end++;
    const group = node('div','','diff-pair');
    for (const [label,value] of [['게시본',old],['신청본',submitted]]) {
      const column = node('div'), text = node('pre','','review-text');
      if (!value.length) text.textContent = '없음';
      else text.append(value.slice(0,start).join(''),node('mark',value.slice(start,value.length-end).join('')),
                       value.slice(value.length-end).join(''));
      column.append(node('small',label),text);
      group.append(column);
    }
    target.append(group);
  }
  function compare(data) {
    if (!data) return;
    get('comparison').hidden = false;
    const {fields,files,unchanged,note} = data;
    const prior = currentItem.live?.permissions, next = currentItem.permissions;
    if (prior && (prior.length!==next.length || prior.some(p=>!next.includes(p))))
      fields.push({label:'필요 권한',before:pluginPermissions(prior),after:pluginPermissions(next)});
    const summary = ['변경 항목 '+fields.length+'개','변경 파일 '+files.length+'개','동일 파일 '+unchanged+'개'];
    get('compare-summary').textContent = summary.join(' · ')+(note?'\n'+note:'');
    const target = get('compare-fields');
    for (const field of fields) {
      target.append(node('b',field.label));
      pair(target,field.before,field.after);
    }
    get('compare-original').hidden = get('compare-label').hidden = !files.length;
    if (!files.length) return;
    const menu = get('compare-file');
    files.forEach((file,i)=>menu.append(new Option(file.action+' · '+file.name,String(i))));
    const detail = get('compare-detail');
    function show() {
      const item = files[menu.selectedIndex];
      detail.replaceChildren();
      const size = n=>n==null?'없음':n.toLocaleString('ko-KR')+' 바이트';
      const old = item.oldRole || size(item.oldSize), next = item.newRole || size(item.newSize);
      detail.append(node('small','게시본 '+old+' → 신청본 '+next));
      if (item.line) {
        const block = item.block?item.block+'번째 구간 ':'';
        detail.append(node('p','첫 변경 위치 '+block+item.line+'행'+(item.partial?' · 일부만 표시':'')));
        pair(detail,item.before,item.after);
      }
      if (item.note) detail.append(node('p',item.note));
      const open = get('compare-original');
      open.hidden = item.index==null;
      open.textContent = item.offset?'첫 변경 구간 원문 보기':'신청 파일 원문 보기';
      open.onclick = open.hidden ? null : async () => {
        const file = get('review-file');
        file.selectedIndex = item.index;
        if (item.step) file.selectedOptions[0].dataset.step = String(item.step);
        await showFile(item.offset);
        focus(file);
      };
    }
    menu.onchange = show;
    show();
  }
  async function showFile(offset=0) {
    const file = get('review-file').selectedOptions[0];
    const text = get('review-text');
    const more = get('review-more');
    const previous = get('review-previous');
    text.hidden = more.hidden = previous.hidden = true;
    text.textContent = '';
    if (!file) return;
    if (file.dataset.text!=='true') {
      text.textContent = '이 파일은 텍스트로 표시할 수 없습니다.';
      text.hidden = false;
      return;
    }
    const page = await request('inspect',{...reference(currentItem),reviewToken,file:Number(file.value),offset});
    if (file!==get('review-file').selectedOptions[0]) return;
    if (!page) {
      more.hidden = false;
      more.textContent = '다시 시도';
      more.onclick = () => showFile(offset);
      return;
    }
    text.textContent = page.text || '내용이 비어 있습니다.';
    text.hidden = false;
    text.scrollTop = 0;
    if (!offset && page.next) file.dataset.step = String(page.next);
    previous.hidden = !offset;
    previous.onclick = () => showFile(Math.max(0,offset-Number(file.dataset.step)));
    more.textContent = '다음 구간 보기';
    more.hidden = page.next==null;
    more.onclick = () => showFile(page.next);
  }
  get('review-file').onchange = () => showFile();
  get('inspect').onclick = async () => {
    const item = currentItem;
    const result = await request('inspect',reference(item));
    if (!result || currentItem!==item) return;
    reviewToken = result.reviewToken;
    get('inspect').hidden = true;
    get('review-content').hidden = false;
    get('review-summary').textContent = result.summary;
    get('review-warnings').replaceChildren(...result.warnings.map(text=>node('div',text)));
    const holder = get('form-review');
    holder.hidden = !result.sharedForm;
    holder.replaceChildren();
    if (result.sharedForm) {
      const form = result.sharedForm;
      holder.append(node('h3','공유용 HWPX 사본'), node('p','입력 위치 · '+form.fields.join(' / ')),
        node('p',form.properties.flatMap(p=>Object.values(p)).join(' · ')),node('pre',form.fixed||'고정 문구 없음','review-text'));
      for (const src of form.images) {
        const image = document.createElement('img');
        image.alt = '공유 그림';
        image.src = src;
        holder.append(image);
      }
    }
    compare(result.comparison);
    get('review-instructions').hidden = !result.instructions;
    get('review-title').textContent = item.kind==='skill'?'공개 지침':'버전 변경 내용';
    get('review-instructions').lastElementChild.textContent = result.instructions;
    get('review-files').hidden = !result.files.length;
    result.files.forEach((file,index) => {
      const option = new Option([file.role,file.name,file.size.toLocaleString('ko-KR')+' 바이트'].filter(Boolean).join(' · '),String(index));
      option.dataset.text = String(file.text);
      get('review-file').append(option);
    });
    get('review-preview').hidden = get('preview-note').hidden = !result.canPreview;
    get('review-confirm-label').hidden = item.status!=='pending' || !!item.selfReview;
    if (result.files.length) await showFile();
  };
  get('review-preview').onclick = async () => {
    if (previewRun) return releasePreview();
    const item = currentItem;
    const result = await request('inspect',{...reference(item),reviewToken,preview:true});
    if (!result || currentItem!==item) return;
    if (!/^\/work\/plugin-frame\/[\w-]+\/index\.html$/.test(result.src))
      return notice('미리보기 주소를 확인할 수 없습니다.',true);
    const frame = node('iframe');
    frame.title = item.name+' 버전 검수';
    frame.setAttribute('sandbox','allow-scripts');
    frame.referrerPolicy = 'no-referrer';
    frame.src = result.src;
    get('review-frame').replaceChildren(frame);
    previewRun = result.run;
    get('review-preview').textContent = '미리보기 닫기';
  };
  get('review-confirm').onchange = event => {
    get('approve').disabled = !event.target.checked || !reviewToken || !currentItem.available || !!currentItem.blocked;
  };
  const memo = (id='reason') => {
    const reason = get(id).value.trim();
    return reason ? {reason} : {};
  };
  get('block-reason').oninput = event => {
    dirty = !!event.target.value.trim();
    get('block').disabled = !dirty;
  };
  get('block').onclick = () => {
    const item = currentItem;
    const reason = get('block-reason').value.trim();
    if (!reason || tab!=='editions') return;
    const question = item.blocked?'의 차단을 해제할까요? 기존 권한이 있는 사용자가 다시 실행할 수 있습니다.' :
      '을 긴급 차단할까요? 모든 이용자에게 적용됩니다.';
    if (confirm(item.name+' v'+item.version+question))
      request(item.blocked?'unblock':'block',{...reference(item),reason},
        item.blocked?'해당 버전의 차단을 해제했습니다.':'해당 버전을 긴급 차단했습니다.');
  };
  get('sharing').onchange = event => {
    const allowGlobalSharing = event.target.checked;
    const question = allowGlobalSharing ?
      '마켓 심사 없이 전체 회원에게 스킬을 직접 공유할 수 있도록 허용할까요? 기존 전체 공유도 다시 적용됩니다.' :
      '기존 전체 공유를 포함해 전체 회원 직접 공유를 중단할까요? 특정인·업무공간 공유와 마켓 게시는 유지됩니다.';
    if (!confirm((dirty?'저장하지 않은 변경 사항이 사라집니다. ':'')+question)) {
      event.target.checked = catalogue.allowGlobalSharing;
      return;
    }
    request('sharing',{allowGlobalSharing},allowGlobalSharing?'전체 회원 직접 공유를 허용했습니다.':'전체 회원 직접 공유를 중단했습니다.');
  };
  function reportDetail(item, jump) {
    const title = get('report-title');
    title.textContent = item.name || '삭제된 도구';
    get('report-info').textContent = [kinds[item.kind], '신고 버전 '+item.version,
      when(item.created)+' (한국 시간)',item.resolved?'처리 완료':'미처리'].join(' · ');
    get('report-reason').textContent = item.reason;
    const found = catalogue.items.find(row=>row.kind===item.kind && row.id===item.source);
    get('report-note').textContent = !found ? '현재 마켓에 등록되어 있지 않습니다.' :
      (found.live || found).version!==item.version ? '신고 버전과 현재 버전이 다릅니다. 처리 전에 변경 내용을 확인하세요.' :
      found.live ? '신고된 '+versionOf(found,found.live)+'이 현재 게시 중입니다. 게시를 중지하면 변경 신청도 함께 종료됩니다.' :
      '게시 중지는 게시 관리에서 별도로 선택하세요. 신고 처리 상태만 변경됩니다.';
    get('review-current').hidden = !found;
    get('review-current').onclick = () => change(() => {filters('items'); view(found,true);});
    editionLink('report-edition',item.kind,item.source,item.version);
    get('report-memo').hidden = item.resolved;
    get('resolution').value = '';
    get('resolve').hidden = item.resolved;
    if (jump) focus(title);
  }
  function view(pick, jump=false) {
    const items = matches();
    const item = pick && items.find(i=>i.kind===pick.kind && i.id===pick.id &&
      (tab!=='editions' || i.version===pick.version)) || items[0];
    resetReview();
    currentItem = item;
    dirty = false;
    renderList(items);
    get('detail').hidden = !item || tab!=='items';
    get('report').hidden = !item || tab!=='reports';
    get('edition').hidden = !item || tab!=='editions';
    get('history-detail').hidden = !item || tab!=='history';
    if (!item) return;
    if (tab==='reports') return reportDetail(item,jump);
    if (tab==='editions') return editionDetail(item,jump);
    if (tab==='history') return historyDetail(item,jump);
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
      line('현재 게시',versionOf(item,live)+' · '+live.name+' · '+scopeLabel(live));
      if (live.permissions && item.kind!=='bundle') line('현재 권한',pluginPermissions(live.permissions));
      line('신청 버전',versionOf(item)+' · '+states[item.status]);
    } else line('버전',item.version);
    line('이용 조건',item.conditions);
    line('필요 권한',item.kind==='plugin' ? pluginPermissions(item.permissions) : item.permissions);
    if (item.live?.permissions && item.kind!=='bundle') {
      const added = item.permissions.filter(p=>!item.live.permissions.includes(p));
      const removed = item.live.permissions.filter(p=>!item.permissions.includes(p));
      if (added.length) line('추가 권한',pluginPermissions(added));
      if (removed.length) line('제외 권한',pluginPermissions(removed));
    }
    line('제작자 전달',item.feedback);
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
      line('업무 분야',(item.fields||[item.field]).join(' / '));
      line('키워드',item.tags.join(' · '));
      line('사용 예',item.example);
    }
    if (item.kind!=='bundle') line('최근 30일','이용자 '+item.users.toLocaleString('ko-KR')+'명 · 이용 '+item.uses.toLocaleString('ko-KR')+'회'+
      (Number.isInteger(item.repeaters) ? ' · 이틀 이상 이용한 사람 '+item.repeaters.toLocaleString('ko-KR')+'명' : ''));
    get('stop').hidden = !item.published && !['public','outdated'].includes(item.status);
    const readOnly = catalogue.duty==='reviewer';
    if (readOnly) get('stop').hidden=true;
    get('approve').hidden = get('reject').hidden = !pending || !!item.selfReview;
    if (pending && item.selfReview) line('검수 제한','본인의 신청은 다른 담당자가 심사합니다.');
    get('handover').hidden = !item.transferOrg;
    get('handover').open = false;
    get('transfer-note').value = '';
    if (item.transferOrg) {
      get('handover-summary').textContent = item.transferOrg+' · '+item.author+' · '+
        (item.live?'변경 신청을 종료하고 기존 게시본 '+item.live.name+' '+versionOf(item,item.live)+'만 이전합니다.':versionOf(item))+
        (item.kind==='skill'?' · 이전 작성자의 편집본은 비공개 사본으로 남습니다.':' · 이전 작성자의 비공개 버전은 새 담당자가 열 수 없습니다.');
      const choices = Object.entries(catalogue.members).filter(([id,m])=>
        m.org===item.transferOrg && id!==item.custodian && id!==root.dataset.uid);
      get('successor').replaceChildren(new Option('담당자 선택',''),...choices.map(([id,m])=>new Option(m.label,id)));
      get('transfer').disabled=!choices.length;
    }
    editionLink('manage-edition',item.kind,item.id,item.version);
    get('reason').value = '';
    get('feedback').value = '';
    get('feedback-box').hidden = !pending || connector || !!item.selfReview;
    get('memo').hidden = (readOnly && (!pending || item.selfReview)) || !(pending || published || item.published || item.status==='outdated');
    get('inspection').hidden = !item.inspectable;
    get('approve').disabled = !item.available || !!item.blocked || !!item.inspectable;
    get('recommend').hidden = readOnly || !published || !!item.blocked;
    get('recommend').textContent = item.recommended?'추천 해제':'추천';
    get('recommend').setAttribute('aria-pressed',String(!!item.recommended));
    get('unavailable').hidden = item.available && !item.blocked;
    get('unavailable').textContent = item.blocked ? '이 버전은 긴급 차단 중입니다.' :
      connector ? '커넥터의 연결 상태와 활성화 여부를 확인한 뒤 게시하세요.' :
      '원본과 게시 버전의 상태를 확인하세요.';
    editor.hidden = !connector || !item.available;
    editor.reset();
    options('field',catalogue.fields,item.field,'분야 선택');
    const holder = get('more-fields');
    holder.replaceChildren();
    for (const value of catalogue.fields) {
      const box = node('input');
      box.type='checkbox';
      box.value=value;
      box.checked=!!item.fields?.slice(1).includes(value);
      const label=node('label');
      label.append(box,value);
      holder.append(label);
    }
    const syncFields = () => {
      for (const box of holder.querySelectorAll('input')) {
        box.disabled=box.value===get('field').value;
        box.parentElement.hidden=box.disabled;
        if (box.disabled) box.checked=false;
      }
    };
    get('field').onchange=syncFields;
    syncFields();
    get('tags').value = item.tags.join(', ');
    get('example').value = item.example;
    get('scope').value = item.status==='private' ? '' : item.scope;
    options('org',catalogue.orgs,item.org,'기관 선택');
    get('scope').querySelector('[value=org]').disabled = catalogue.orgs.length===0;
    get('confirm-text').textContent = '버전 '+item.version+'의 게시 정보와 범위를 확인했습니다.';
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
      if (action==='inspect') {
        notice();
        return updated;
      }
      catalogue = updated;
      options('area',updated.fields||[],get('area').value,'모든 업무 분야');
      controls(updated);
      operations(updated);
      if(tab==='items'&&updated.storageStats&&!get('filter').querySelector('[value="담당자 확인"]')){
        for(const label of ['7일 이상 대기','담당자 확인','30일 미사용','연결 점검'])get('filter').append(new Option(label,label));
      }
      const pick = requested || currentItem;
      requested = undefined;
      get('approval').checked = !!updated.approval;
      get('all-label').hidden = updated.approvalAll===undefined;
      get('all-approval').checked = !!updated.approvalAll;
      get('sharing').checked = !!updated.allowGlobalSharing;
      get('editions-tab').hidden = !updated.editions;
      get('history-tab').hidden = !updated.history;
      get('items-tab').textContent = '게시 관리 · 대기 '+updated.items.filter(i=>i.status==='pending').length;
      get('reports-tab').textContent = '신고 관리 · 미처리 '+updated.reports.filter(i=>!i.resolved).length;
      get('nav').hidden = root.inert = false;
      view(pick);
      notice(message);
    } catch {
      notice('게시 정보를 확인하지 못했습니다. 로그인 상태를 확인하고 새로고침하세요.',true);
    } finally {
      if (catalogue) {
        get('approval').checked = !!catalogue.approval;
        get('all-approval').checked = !!catalogue.approvalAll;
        get('sharing').checked = !!catalogue.allowGlobalSharing;
      }
      busy = root.inert = false;
      root.removeAttribute('aria-busy');
    }
  }
  const scopeNames = {open:'허용',org:'기관 내부만',market:'마켓만 허용'};
  const dutyNames = {root:'전체 관리자',manager:'기관 관리자',reviewer:'검수 담당자'};
  function policyFields() {
    const org = get('policy-org').value;
    const rules = catalogue.policies;
    for (const kind of ['skill','plugin']) {
      const menu=get('policy-'+kind);
      menu.replaceChildren(...Object.entries(scopeNames).map(([key,text])=>new Option(text,key)));
      menu.value=rules[org]?.[kind] || 'open';
    }
    const intake={external:'guest',trial:false,minutes:120,people:50,mib:8,model:'',calls:3,cents:500,...rules['']?.intake,...rules[org]?.intake};
    for(const k of Object.keys(intake))get(k)[k==='trial'?'checked':'value']=intake[k];
    // Anonymous practice has no verified organization. Only site policy applies.
    for(const k of ['trial','minutes','people','mib']) get(k).disabled=Boolean(org);
    get('policy-form').value=rules[org]?.form||'inherit';
    get('policy-sheet').value=rules[org]?.sheet||'basic';
    get('minimum').textContent=org?'전체 기준 · 스킬 '+scopeNames[rules['']?.skill||'open']+
      ' / 플러그인 '+scopeNames[rules['']?.plugin||'open']+
      ' / 빈 서식 '+({market:'중지',org:'기관 내부',open:'허용'}[rules['']?.form]||'스킬 기준'):'';
  }
  let activitySeq = 0;
  const activity = get('form-activity'), stats = get('form-stats'), events = get('form-events');
  const activityMessage = get('form-message'), statsPages = get('form-pages');
  function clearActivity() {
    ++activitySeq;
    stats.replaceChildren(); statsPages.replaceChildren(); events.replaceChildren();
    activityMessage.textContent='';
  }
  function rowsOf(parent, title, labels, rows) {
    const table=node('table');
    table.setAttribute('aria-label',title);
    const header=table.createTHead().insertRow();
    for(const label of labels) header.append(node('th',label));
    const body=table.createTBody();
    for(const values of rows){
      const tr=body.insertRow();
      for(const value of values) {
        const td=tr.insertCell();
        td.append(value instanceof Node?value:document.createTextNode(String(value)));
      }
    }
    parent.append(table);
  }
  function activityButton(label, click) {
    const button=node('button',label,'secondary');
    button.type='button'; button.onclick=click;
    return button;
  }
  function fileSize(value){
    return (value.bytes>=1048576?(value.bytes/1048576).toFixed(1)+' MiB':
            Math.ceil(value.bytes/1024)+' KiB')+(value.missing?' · '+value.missing+'건 확인 필요':'');
  }
  const eventTime=new Intl.DateTimeFormat('ko-KR',{timeZone:'Asia/Seoul',dateStyle:'short',timeStyle:'medium'});
  async function activityPage(offset=0, selected='') {
    if(activity.hidden||!activity.open) return;
    const query = get('form-code').value.trim();
    if(!selected) clearActivity();
    const seq=++activitySeq;
    events.replaceChildren();
    activityMessage.textContent='취합 현황을 조회하고 있습니다…';
    const trace=/^[0-9a-f]{24}$/i.test(query)?query.toLowerCase():'';
    const job=selected||(trace?'':query);
    try {
      const {response,updated}=await post({action:'market.formActivity',job,offset,trace,
          state:selected?'all':get('form-state').value});
      if(seq!==activitySeq)return;
      if(!response.ok)throw Error();
      const {items,total,more}=updated;
      if(!selected){
        const flags={soon:'기한 임박',old:'장기 미완료',late:'기한 경과'};
        activityMessage.textContent=total?'총 '+total+'건':'조건에 맞는 취합이 없습니다.';
        if(!total)return;
        rowsOf(stats,'취합별 용량과 사용 현황',['취합 번호','제출 기한','반영 / 대상','파일 용량','AI 보고서','회원 초안','외부 초안','외부 예약','오류','최근 30일'],
          items.map(x=>[x.id,x.deadline+' · '+(x.closed?'마감':x.flags.map(k=>flags[k]).join(' · ')||(x.applied===x.total?'반영 완료':'진행')),
            x.applied+' / '+x.total,fileSize(x),x.reports,x.members,x.guest,x.cents+'¢',x.errors,
            activityButton('기록 보기',()=>activityPage(0,x.id))]));
        if(offset>0)statsPages.append(activityButton('이전 10건',()=>activityPage(offset-10)));
        if(offset+items.length<total)statsPages.append(activityButton('다음 10건',()=>activityPage(offset+10)));
      } else activityMessage.textContent='';
      if(job) {
        events.append(node('h3',job+' · 최근 30일 처리 기록'+(trace?' · 작업번호 일치':'')));
        if(!updated.events.length) {events.append(node('small','표시할 처리 기록이 없습니다.'));return;}
        const pane=node('div','','metrics-scroll');
        events.append(pane);
        rowsOf(pane,'취합 처리 기록',['시각','대상 순번','작업','처리 결과','작업번호'],
          updated.events.map(x=>[eventTime.format(x.at*1000),x.ordinal??'—',x.label,x.reason?x.status+' · '+x.reason:'완료',x.trace]));
        if(offset)events.append(activityButton('이전 기록',()=>activityPage(offset-50,job)));
        if(more)events.append(activityButton('다음 기록',()=>activityPage(offset+50,job)));
      }
    }catch {
      if(seq!==activitySeq)return;
      clearActivity();
      activityMessage.textContent='취합 번호 또는 작업번호, 조회 조건과 관리자 권한을 확인하세요.';
    }
  }
  activity.ontoggle=()=>activity.open?activityPage():clearActivity();
  get('form-query').onsubmit=e=>{e.preventDefault();activityPage();};
  get('form-state').onchange=()=>activityPage();
  get('form-code').oninput=clearActivity;
  function controls(value) {
    const duty=value.duty || 'root';
    get('duty').textContent=(duty==='root'?'':value.institution+' · ')+dutyNames[duty];
    get('site-controls').hidden=get('reports-tab').hidden=duty!=='root';
    get('resume-box').hidden=!value.recovery;
    activity.hidden=!value.policies;
    if(activity.hidden){activity.open=false;clearActivity();}
    else if(activity.open)activityPage();
    get('access').hidden=!value.policies;
    if (!value.policies) return;
    get('delegation').hidden=duty!=='root';
    const scope=get('policy-org'), chosen=scope.value;
    scope.replaceChildren(...[...new Set([...(duty==='root'?['']:[]),...value.orgs,
      ...Object.keys(value.policies).filter(Boolean)])].map(org=>new Option(org||'온AI 전체',org)));
    if ([...scope.options].some(opt=>opt.value===chosen)) scope.value=chosen;
    policyFields();
    get('policy-reason').value=get('role-reason').value=get('resume-note').value='';
    if (duty!=='root') return;
    const members=value.members, menu=get('person');
    menu.replaceChildren(new Option('담당자 선택',''));
    get('assigned').replaceChildren();
    for (const id of new Set([...Object.keys(value.delegates),...Object.keys(members)])) {
      if (id===root.dataset.uid) continue;
      const m=members[id], grant=value.delegates[id];
      const text=m?m.org+' · '+m.label:'사용 중지 · '+id.slice(0,8);
      menu.append(new Option(text,id));
      if (grant) get('assigned').append(node('small',text+' · '+dutyNames[grant.duty]+
        (m?.org===grant.org?'':' (이전 기관 · 중지)'),'block'));
    }
    get('role').value='';
  }
  get('person').onchange=()=>{get('role').value=catalogue.delegates[get('person').value]?.duty || '';};
  get('policy-org').onchange=policyFields;
  get('policy-save').onclick=()=> {
    const reason=get('policy-reason').value.trim(), org=get('policy-org').value;
    if (!reason) return focus(get('policy-reason'));
    if (confirm((org||'온AI 전체')+'의 기존 공유와 새 공유에 적용할까요?'))
      request('policy',{org,reason,intake:{external:get('external').value,trial:get('trial').checked,
        minutes:+get('minutes').value,people:+get('people').value,mib:+get('mib').value,model:get('model').value,calls:+get('calls').value,cents:+get('cents').value},policyRevision:catalogue.policyRevision,
        skill:get('policy-skill').value,plugin:get('policy-plugin').value,form:get('policy-form').value,sheet:get('policy-sheet').value},'직접 공유 정책을 저장했습니다.');
  };
  get('delegate').onclick=()=>{
    const account=get('person').value, reason=get('role-reason').value.trim();
    if (!account) return focus(get('person'));
    if (!reason) return focus(get('role-reason'));
    if (confirm('선택한 계정의 역할을 변경할까요?')) request('delegate',{account,reason,
      org:catalogue.members[account]?.org,duty:get('role').value,previous:catalogue.delegates[account]},'역할을 저장했습니다.');
  };
  get('transfer').onclick=()=>{
    const account=get('successor').value, reason=get('transfer-note').value.trim();
    if (!account) return focus(get('successor'));
    if (!reason) return focus(get('transfer-note'));
    const live=currentItem.live;
    if (confirm((live?'변경 신청을 종료하고 기존 '+live.name+' '+versionOf(currentItem,live):currentItem.name)+' 게시본을 '+catalogue.members[account].label+
        '에게 넘기고 직접 공유를 해제할까요?')) request('transfer',{...reference(currentItem),account,
        previous:currentItem.custodian,replaceReview:live?.version,confirm:true,reason},'소유권을 이전했습니다.');
  };
  get('resume').onclick=()=>{
    const reason=get('resume-note').value.trim();
    if (!reason) return focus(get('resume-note'));
    if (confirm('백업 이후 변경된 접근 권한과 차단 내역을 모두 확인했습니까?'))
      request('resume',{confirm:true,reason},'업무도구 사용을 재개했습니다.');
  };
  get('scope').onchange = audience;
  get('search').oninput = () => {
    if (!catalogue) return;
    if (dirty) renderList(matches());
    else view(currentItem);
  };
  for (const id of ['kind','area','filter']) get(id).onchange = get('search').oninput;
  get('earlier').onclick = async()=>{
    const data=catalogue;
    if(busy||!data?.history)return;
    get('earlier').disabled=true;
    try{
      const {response,updated}=await post({action:'market.history',until:data.historyUntil,offset:data.history.length});
      if(!response.ok)throw Error();
      if(data!==catalogue)return;
      if(tab!=='history'){get('earlier').disabled=false;return;}
      data.history.push(...updated.history);
      for(const row of updated.history)if(![...get('filter').options].some(o=>o.value===row.action))
        get('filter').append(new Option(row.action,row.action));
      get('earlier').disabled=updated.history.length<200;
      view();
    }catch{notice('이력을 불러오지 못했습니다. 권한을 확인하고 새로고침하세요.',true);}
  };
  get('export').onclick = ()=>{
    if(tab!=='history'||!catalogue?.history)return;
    const quote=v=>'"'+String(v??'').replace(/^\s*([=+@-])/,"'$1").replaceAll('"','""')+'"';
    const rows=[['처리 시각(KST)','유형','버전','조치','처리자','대상 ID'],
      ...matches().map(i=>[when(i.created),kinds[i.kind],i.version,i.action,i.actor,i.source])];
    const file=document.createElement('a');
    file.href=URL.createObjectURL(new Blob(['\ufeff'+rows.map(r=>r.map(quote).join(',')).join('\r\n')],{type:'text/csv'}));
    file.download='market-events.csv';file.click();setTimeout(()=>URL.revokeObjectURL(file.href),30000);
  };
  get('refresh').onclick = () => change(() => request('list'));
  for (const id of Object.keys(tabs)) get(id+'-tab').onclick = () => change(() => {
    filters(id);
    view();
  });
  for (const [id,scope] of [['approval','org'],['all-approval','all']]) get(id).onchange = event => {
    const approval = event.target.checked;
    const label = scope==='org'?'기관':'온AI 전체';
    if ((dirty && !confirm('저장하지 않은 변경 사항을 버릴까요?')) ||
        (!approval && !confirm(label+' 마켓의 새 신청은 관리자 검수 없이 게시됩니다. 승인제를 끌까요?'))) {
      event.target.checked = !approval;
      return;
    }
    request('approval',{approval,...(catalogue.approvalAll===undefined?{}:{scope})},
      label+(approval?' 게시 승인제를 켰습니다.':' 게시 승인제를 껐습니다.'));
  };
  const feedback = () => {
    const value = get('feedback').value.trim();
    return value ? {feedback:value} : {};
  };
  for (const id of ['feedback','reason']) get(id).oninput = () => {
    dirty = true;
  };
  get('approve').onclick = () => {
    const question = currentItem.live && currentItem.kind==='bundle' ?
      '현재 게시 중인 묶음을 확인한 v'+currentItem.version+'으로 교체할까요?' :
      currentItem.live && currentItem.kind==='skill' ?
      '현재 게시 중인 스킬을 검수한 지침과 자료로 교체할까요?' : currentItem.live ?
      'v'+currentItem.version+'을 신청 범위로 게시할까요? 기존 사용자는 업데이트할 때까지 설치한 버전으로 작업할 수 있습니다.' :
      '확인한 버전과 범위로 마켓에 게시할까요?';
    if (confirm(question+(feedback().feedback?' 검수 의견을 제작자에게 전달합니다.':'')))
      request('approve',{...reference(currentItem),...memo(),...feedback(),...(currentItem.inspectable?{reviewToken}:{})},'게시를 승인했습니다.');
  };
  get('reject').onclick = () => {
    const live = currentItem.live;
    const kept = live ? ' 현재 게시 중인 '+versionOf(currentItem,live)+'은 유지됩니다.' : '';
    if (!feedback().feedback) {
      notice('제작자에게 전달할 반려 사유와 보완할 항목을 입력하세요.',true);
      return focus(get('feedback'));
    }
    if (confirm('이 게시 신청을 반려하고 검수 의견을 제작자에게 전달할까요?'+kept))
      request('reject',{...reference(currentItem),...memo(),...feedback()},'게시 신청을 반려했습니다.'+kept);
  };
  get('recommend').onclick = () => change(() => {
    const recommended = !currentItem.recommended;
    request('recommend',{...reference(currentItem),recommended,...memo()},
      recommended?'추천 도구로 등록했습니다.':'추천을 해제했습니다.');
  });
  get('resolve').onclick = () => {
    if (confirm('이 신고를 처리 완료로 표시할까요? 게시 상태는 유지됩니다.'))
      request('resolve',{report:currentItem.id,...memo('resolution')},'신고 처리를 완료했습니다.');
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
    const extraFields = Array.from(get('more-fields').querySelectorAll('input:checked'),box=>box.value);
    request('publish',{extraFields,...reference(currentItem),field:get('field').value,tags,example,scope,
      ...(scope==='org'?{org:get('org').value}:{}),confirm:get('confirm').checked},'마켓에 게시했습니다.');
  };
  get('stop').onclick = () => {
    const question = currentItem.live && currentItem.status==='pending' ?
      '현재 게시 중인 '+versionOf(currentItem,currentItem.live)+'의 마켓 게시를 중지하고 '+versionOf(currentItem)+' 신청도 취소할까요?' :
      '이 도구의 마켓 게시를 중지할까요?';
    if (confirm(question+' 직접 공유는 유지됩니다.'))
      request('stop',{...reference(currentItem),...memo()},'마켓 게시를 중지했습니다.');
  };
  registerPanel('market','업무도구 마켓', () => {
    get('detail').hidden = get('report').hidden = get('edition').hidden = get('history-detail').hidden = get('nav').hidden = true;
    get('list').replaceChildren();
    filters('items');
    if(location.hash==='#market-review') get('filter').value='pending';
    request('list');
  }, () => {
    resetReview();
    editor.reset();
    clearActivity(); activity.open=false; activity.hidden=true;
    catalogue = currentItem = requested = undefined;
  });
  get('open').onclick = () => {
    requested = {kind:'connector',id:current.id};
    get('tab').click();
  };
  if (data.marketOnly || ['#market','#market-review'].includes(location.hash)) get('tab').click();
})();
"""
