"""Registration help bundled with the admin page. All example values are synthetic or public."""

# No dependency on the installation's docs directory, routes, users or credentials.
_SERVERS = {
    "법령": ("국가법령정보", "https://law.internal/mcp", "10.20.30.40"),
    "자료": ("공공데이터", "https://data.internal/mcp", "10.20.30.41"),
    "통계": ("국가통계", "https://kosis.internal/mcp", "10.20.30.42"),
}
_EXAMPLES = {
    "law": ("법령", "law", {"query": "행정절차법", "display": 3}, {"articleNumber": "제1조"},
            "검색 결과의 첫 시행본에서 제1조를 조회합니다. 다른 조문을 보려면 조문 번호를 바꾸세요."),
    "law-cases": ("법령", "cases", {"query": "정보공개", "display": 3}, {},
                  "판례 본문을 검색하고 첫 결과의 사건번호와 판결 내용을 확인합니다."),
    "law-interpretations": ("법령", "interpretations", {"query": "지방자치법", "display": 3}, {},
                            "법령해석례를 검색하고 첫 안건의 회신기관과 회답을 확인합니다."),
    "public-data": ("자료", "data", {"query": "공영주차장", "limit": 3}, {},
                    "목록에서 제공기관과 이용 안내를 확인합니다. 실제 데이터 행과 파일은 포함하지 않습니다."),
    "kosis-search": ("통계", "kosis-search", {"keyword": "주민등록인구", "count": 3}, {},
                     "검색 결과에서 기관 코드와 통계표 ID를 확인하세요. 수치 조회에는 통계값 조회 서식도 등록하세요."),
    "kosis-data": ("통계", "kosis-data",
                   {"orgId": "101", "tblId": "DT_1B040A3", "itmId": "T20", "objL1": "11+26",
                    "prdSe": "Y", "startPrdDe": "2023", "endPrdDe": "2024"}, {},
                   "서울·부산의 2023년과 2024년 인구 네 건을 조회합니다. 여러 지역 코드는 +로 구분합니다."),
}


def registration_guide(templates, *, internet=False):
    """Produce one safe, downloadable manifest and the per-form trial hints."""
    routes = []
    connectors = []
    examples = {}
    for template, (server, key, values, read, note) in _EXAMPLES.items():
        if template not in templates:
            continue
        group, address, ip = _SERVERS[server]
        spec = templates[template]
        if internet:
            address = spec["endpoint"]
            if template == "law":
                note += " 기본 커넥터에서 ‘행정절차법 제21조를 2018년 1월 1일과 2024년 12월 31일 기준으로 비교해 줘’처럼 요청할 수 있습니다."
            elif template == "law-cases":
                values = dict(values, query="부당해고")
                note = "사건명을 검색해 판결문을 조회합니다. 기본 커넥터에서는 ‘행정절차법 제21조’처럼 참조 조문으로도 찾을 수 있습니다."
            elif template == "law-interpretations":
                note += " 기본 커넥터에서 ‘행정절차법 제22조와 관련된 법제처 해석례를 찾아 줘’처럼 요청할 수 있습니다."
            elif template == "public-data":
                note = "연결 시험에서는 목록과 이용 안내를 확인합니다. 기본 커넥터에서는 ‘전국 주차장 표준데이터의 공영·민영별 주차구획수 합계를 구해 줘’처럼 파일 분석을 요청하거나 주소 기준 시도별로 집계할 수 있습니다."
            elif template == "kosis-data":
                note += " 기본 커넥터에서는 ‘2022년부터 2024년까지 서울·부산의 연말 주민등록인구와 증감률을 비교해 줘’처럼 요청할 수 있습니다."
        else:
            route = dict(endpoint=address, ip=ip)
            if route not in routes:
                routes.append(route)
        connectors.append(dict(key=key, kind=spec["kind"] if internet else "mcp", template=template, read_only=True, name=spec["name"],
                               endpoint=address, auth="none", audience="selected", orgs=["가상기관"], models=["luna"]))
        examples[template] = dict(group=group, note=note, values=values, read_values=read)
    return dict(examples=examples, manifest=dict(allow_public=internet, routes=routes, connectors=connectors))


GUIDE_CSS = """
#templateBox{display:block;margin:12px 0 8px;font-weight:600}
#templateBox select{font-weight:400}
#registrationGuide{padding:10px 14px;margin:8px 0 14px}
#registrationGuide>summary{color:var(--accent)}
#registrationGuide p{margin:8px 0}
#registrationGuide ol{padding-left:1.5em;margin:10px 0}
#registrationGuide li+li{margin-top:5px}
#registrationGuide .example{margin-top:12px;padding:12px;border-radius:10px;background:var(--card)}
#registrationGuide dl{margin:6px 0;grid-template-columns:minmax(6em,auto) 1fr;gap:4px 12px}
#registrationGuide dd{font-variant-numeric:tabular-nums}
#registrationGuide button,#fillExample{font-size:13px;padding:5px 10px;min-height:34px}
"""

GUIDE_HTML = """
<div id="guideOptions" hidden>
<p>기본 자료원은 별도 등록 없이 사용할 수 있습니다. 다른 커넥터를 직접 등록하려면
서버 관리자가 연결 정책을 담은 파일의 경로를 GALPI_CONNECTORS_FILE에 지정하고 서버를 다시 시작해야 합니다.</p>
<label>설정 예시 선택<select id="guideMode">
<option value="internet">인터넷망</option><option value="internal">내부망</option>
</select></label>
</div>
<details class="inspector" id="registrationGuide" hidden>
<summary>등록 안내와 예시</summary>
<p id="guideDescription"></p>
<ol>
<li id="guideNetwork">연결할 MCP 서버에서 아래 도구를 읽기 전용으로 제공하는지 확인하세요.
내부망에서는 서버 관리자가 허용한 HTTPS 주소를 선택하세요.</li>
<li id="guideScope"></li>
<li id="guideTrial">저장 후 <b>시험 예시 채우기</b>로 조건을 확인하고 <b>연결 시험</b>을 누르세요.
결과와 출처를 확인한 뒤 <b>활성화</b>하면 허용된 회원이 사용할 수 있습니다.</li>
</ol>
<div class="example">
<b>연결 시험 예시</b>
<dl id="guideFields"></dl>
<small id="guideNote"></small>
</div>
<div id="configExample"></div>
<p><span id="guideSettings">예시의 주소·IP·기관·모델·인증 방식은 설치 환경에 맞게 바꾸세요.</span>
기존 설정이 있으면 필요한 항목만 추가하고 공개 연결 정책을 유지하세요.</p>
<button type="button" id="downloadExample" class="secondary">3대 자료원 전체 설정 예시 다운로드 (JSON)</button>
</details>
"""

GUIDE_SCRIPT = r"""
const guide=data.guide, internetGuide=data.internetGuide;
const isPublic=(key,address)=>!!(address && internetGuide && templates[key]?.endpoint===address && !data.routes?.includes(address));
const selectedGuide=(key,address)=>isPublic(key,address)?internetGuide:guide;
const formGuide=key=>guideOnly ? (el('guideMode').value==='internet'?internetGuide:guide) :
  selectedGuide(key,el('endpoint').value.trim());
function showGuide(key) {
  const selected=formGuide(key);
  const sample=selected?.examples[key];
  el('registrationGuide').hidden=!sample;
  if(!sample) return;
  const manifest=selected.manifest;
  const online=manifest.allow_public;
  const spec=online?templates[key]:(data.internalTemplates||templates)[key];
  el('templateSummary').textContent=spec.name+' · '+spec.tools.join(' → ');
  el('guideTrial').hidden=guideOnly && online;
  el('guideNetwork').textContent=guideOnly && online?
    '기본 커넥터는 인증키 없이 사용합니다. 목록에서 원하는 커넥터를 고른 뒤 시험 예시를 채워 연결을 확인할 수 있습니다.':online?
    '인터넷 공개 주소가 입력됐습니다. 연결 시험과 조회 시 이 서버로 조회 조건을 보냅니다. 별도 인증은 필요 없습니다.':
    '기관 MCP 서버가 표시된 도구를 읽기 전용으로 제공하는지 확인하세요. 내부망에서는 허용된 HTTPS 주소를 선택하세요.';
  el('guideScope').textContent=guideOnly && online?
    '아래 JSON은 별도 설정 파일로 등록할 때 사용하는 예시입니다. 허용할 기관과 모델을 지정하세요.':online?
    '읽기 전용 작업을 확인하고 허용할 모델과 이용 대상을 선택한 뒤 저장하세요.':
    '서버에 맞는 인증 방식과 허용할 모델, 이용 대상을 지정한 뒤 저장하세요. 인증값을 주소나 설명에 넣지 마세요.';
  el('guideSettings').textContent=online?'예시의 기관과 모델을 설치 환경에 맞게 바꾸세요.':'예시의 주소·IP·기관·모델·인증 방식을 설치 환경에 맞게 바꾸세요.';
  el('downloadExample').textContent='3대 자료원 '+(online?'인터넷망':'내부망')+' 전체 설정 예시 다운로드 (JSON)';
  const item=manifest.connectors.find(c=>c.template===key);
  const routes=manifest.routes.filter(r=>r.endpoint===item.endpoint);
  el('guideDescription').textContent=spec.description;
  el('guideNote').textContent=sample.note;
  const fields=el('guideFields');
  fields.replaceChildren();
  const labels={query:'검색어',display:'결과 수',articleNumber:'조문 번호',limit:'결과 수',
    keyword:'검색어',count:'결과 수',orgId:'기관 코드',tblId:'통계표 ID',itmId:'항목 코드',
    objL1:'분류 1 코드',prdSe:'주기',startPrdDe:'시작 시점',endPrdDe:'종료 시점'};
  for (const [name,value] of Object.entries({...sample.values,...sample.read_values}))
    fields.append(node('dt',labels[name]||name),node('dd',name==='prdSe' && value==='Y'?'Y (연간)':value));
  const view=inspect('선택한 기능의 '+(online?'인터넷망':'내부망')+' 설정 예시 (JSON)',{allow_public:online,routes,connectors:[item]});
  view.querySelector('pre').before(node('p',online?'공개 인터넷 연결을 허용하는 서버에서만 사용하세요. 등록 후 기관과 모델을 확인하고 시험하세요.':'서버의 GALPI_CONNECTORS_FILE에 쓸 예시입니다. 실제 서버 주소와 사설 IP를 routes에 함께 지정하세요. 기관 인증서를 쓰면 ca_file도 지정하세요.'));
  el('configExample').replaceChildren(view);
}
el('downloadExample').onclick=()=>{
  const selected=formGuide(current.template);
  if(!selected) return;
  const content=JSON.stringify(selected.manifest,null,2)+'\n';
  const url=URL.createObjectURL(new Blob([content],{type:'application/json'}));
  const link=node('a');
  link.href=url;
  link.download=selected.manifest.allow_public?'connectors.internet.example.json':'connectors.administration.example.json';
  link.click();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
};
el('fillExample').onclick=()=>{
  const sample=selectedGuide(current.template,current.endpoint)?.examples[current.template];
  if(!sample || current.blocked || busy) return;
  const controls=el('conditions').querySelectorAll('[data-operation]');
  if([...controls].some(c=>c.value && c.value!==c.dataset.initialValue) &&
     !confirm('입력한 시험 조건을 예시로 바꿀까요?')) return;
  testInputs(current,sample);
  el('conditions').querySelector('input,select')?.focus();
  notice('예시를 채웠습니다. 조건을 확인한 뒤 연결 시험을 누르세요.');
};
"""
