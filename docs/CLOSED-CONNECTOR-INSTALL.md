# 폐쇄망 기관 연결 설치와 운영

## 설치자가 한 번 준비할 항목

1. 기존 회원용 PostgreSQL과 인증정보 보관 디렉터리를 백업한다. 회원용 갈피의 [커넥터 스키마](../scripts/galpi_connectors_upgrade.sql) 적용 여부를 확인한다. 기존 자료원, 개인 위임, 마켓 감사 테이블을 사용한다. 게스트 저장소에는 설치하지 않는다.
2. 갈피의 HTTPS 원점, 기관 인증과 관리자 계정을 준비한다. 서버의 GALPI_OPS_ADMINS에는 승인한 관리자 workspace ID를 지정한다. 브라우저의 텍스트나 이메일 주소로 권한을 부여하지 않는다.
3. GALPI_CONNECTORS_MODE=closed 와 GALPI_CONNECTORS_FILE의 절대 경로를 지정한다. 아래 예시에서 기관 식별자, IP, 정확한 URL, 인증 방식, 허용 도구와 인증서 파일을 교체한다. 파일과 상위 디렉터리는 서비스 계정과 설치자만 변경할 수 있어야 한다. 방화벽도 승인한 목적지에 한정한다.
4. 기관 인증은 GALPI_AUTH_MODE=institution 및 GALPI_INSTITUTION_LINKS로 설정한다. 기존 검증 미들웨어가 없으면 [OIDC 설정](INSTITUTION-OAUTH.md)에 따라 GALPI_OIDC_FILE, 포털 클라이언트, 반환 주소, 암호화 키를 준비한다. 클로바노트는 별도 사용자 위임과 [전용 경로](CLOVANOTE-CLOSED-EVAL.md)가 필요하다. 기존 로컬 인증에서 일반 API·MCP만 쓸 때는 GALPI_USAGE_CONFIG의 organizations에 계정별 소속을 지정할 수 있다.

기관 계정 파일의 예시는 다음과 같다. subject에는 포털에서 검증한 고유 식별자, workspace에는 최초 로그인이 끝난 기존 갈피 계정 식별자를 넣는다. 동일인 중복이나 여러 계정의 공유 매핑은 허용하지 않는다.

```json
{"issuer":"https://portal.internal","links":[
  {"subject":"staff-a","workspace":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","org":"기관A"},
  {"subject":"staff-b","workspace":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb","org":"기관B"}
]}
```

org가 없으면 기존 issuer와 사용량 설정을 따른다. 명시한 org와 사용량 설정이 다르면 기동 전 확인한다. org는 마켓과 사용량 집계에도 쓰이므로 기존 기관명을 유지한다. 소속 변경 후 다시 로그인하고, 전출자는 기존 위임도 해제한다.

## 승인된 경로와 인증 참조 예시

```json
{
  "allow_public":false,
  "routes":[
    {"endpoint":"https://records.internal/search","ip":"10.20.30.40","ca_file":"office.pem"},
    {"endpoint":"https://catalog.internal/mcp","ip":"10.20.30.41","ca_file":"office.pem"}
  ],
  "admin_profiles":[
    {"ref":"records-a","org":"기관A","kind":"get","endpoint":"https://records.internal/search",
     "auth":"bearer","secret_file":"records.token"},
    {"ref":"catalog-a","org":"기관A","kind":"mcp","endpoint":"https://catalog.internal/mcp",
     "tools":["search_documents"]}
  ]
}
```

비밀 파일은 서비스 계정 전용 0600 일반 파일로 보관한다. 경로는 설정 파일 기준이다. 관리자와 DB에는 참조 이름만 제공한다. 사설 CA는 PEM을 제공하고, 시스템 신뢰 체인을 쓰면 ca_file을 생략한다. 기존 connectors 선언은 그대로 둘 수 있다. 기존 일반 등록과 동일 주소를 기관 전용으로 예약하면 해당 일반 등록을 사용할 수 없으므로 이관 전에 중복 여부를 대조한다.

클로바노트는 목록·검색·단건 주소를 각각 routes와 OIDC 리소스에 승인하고 다음 항목을 admin_profiles에 추가한다. oauth는 서버에 등록된 리소스 이름이다.

```json
{"ref":"notes-a","org":"기관A","kind":"clovanote","endpoint":"https://notes.internal/v1.0/users/{userId}/ainote/notes","oauth":"records"}
```

서버 계정과 동일한 환경에서 오프라인 검사를 먼저 실행한다.

```sh
python -m galpi.connector_install --origin https://galpi.internal
```

계정·경로·인증서·위임 설정의 구성과 개수를 확인한다. 연결 요청과 DB 접근은 없다. 미매핑 기관이나 검증 실패 시 종료 코드 1을 반환한다. 회원 활성 상태는 실제 서버 시작 시 검사한다. 설치 환경을 바꿀 때는 별도 사본에서 검증한 뒤 전환하고, 실패하면 이전 설정과 보관 파일을 유지한다. 다중 서버는 파일 메타데이터까지 같은 읽기 전용 공유 비밀 저장소를 사용한다. 키 교체나 인증서 변경 후 기존 연결은 다시 시험한다.

## 관리자가 화면에서 하는 일

1. 관리자 계정으로 /work/ops/connectors → 기관 연결 → 새 연결을 연다.
2. 소속 기관의 승인 프로필과 이름, 검색 변수 또는 공급사 workspaceId, 적용 대상과 허용 모델을 고른다. API나 MCP 시험에는 외부 공개 가능한 합성 검색어만 사용한다.
3. 연결 시험 결과와 대상 기관을 확인하고 10분 내 같은 설정으로 저장 및 활성화한다. 실패하면 기존 정상 판본이 유지된다. 시험한 설정을 수정하거나 다른 관리자가 먼저 변경하면 새로 시험한다.
4. 클로바노트의 관리자 시험은 인증 공개키와 API 응답까지만 확인한다. 실제 노트는 사용자가 직접 동의해 조회한다. 사용 중지와 재적용은 기존 선택·개인 위임에 영향을 주므로 먼저 이용자에게 알린다.
5. 최근 감사 기록에서 결과를 확인한다. 문제 시 해당 연결만 중지하고 이전 값을 재입력해 시험 후 적용한다. 활성 설정은 회원 PostgreSQL에 보존된다. 관리자가 변경할 수 있는 범위는 설치자가 승인한 경로·소속·인증 참조 안이다. 새 신뢰 기관, 주소, 키, 인증서 변경은 설치자 작업이다.

## 현장 인수 확인

- 클로바노트 진단은 인증 공개키 조회와 노트 목록 경로의 무인증 OPTIONS 응답(200 또는 204)을 확인한다. 내부 중계가 OPTIONS를 차단하면 관리자 시험을 통과할 수 없다. 기관에서 승인한 진단 경로와 응답을 이관 전에 확인한다.
- 활성화 후 사용자가 본인 계정을 연결해 노트 목록과 미리보기를 확인한다. 선택한 녹취록으로 회의결과를 작성하고, 연결을 중지한 뒤에는 기존 선택으로 새 요청을 보낼 수 없는지 확인한다.
- 내부 검색 API와 MCP는 합성 검색어에 대한 유효한 결과가 한 건 이상 필요하다. MCP 도구 이름과 검색 인수 이름이 기관 서버 설정과 일치하는지 확인한다.
- 인증 참조를 바꾸거나 허용 경로를 교체한 경우 서버를 다시 시작한 뒤 해당 연결의 상태를 확인하고 재시험한다.
