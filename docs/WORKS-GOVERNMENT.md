# 폐쇄망 이관 후 정부 네이버웍스 운영 안내

**관리자 → API·MCP 커넥터 → 네이버웍스**에서 기관별 기능과 사용 범위를 관리한다. 바로 가기는 서비스 원점 뒤에 `/work/ops/connectors#works`를 붙인다. 화면의 **폐쇄망 이관 후 관리자 안내서**는 인터넷 없이 읽을 수 있다. 실제 기관 주소와 키는 이 문서에 기록하지 않는다.

## 1. 필요한 연결만 정한다

| 사용 업무 | 준비할 권한과 관리 위치 | 정상 확인 기준 |
|---|---|---|
| 자료 취합의 보낸 요청 선택·회신 확인 | 정부용 권한 위임 앱의 `mail.read`와 본인 매핑 | 본인 동의 후 안 읽은 메일 수와 보낸메일함을 확인하고 시험 회신의 일반 첨부를 취합한다. |
| 요청·독촉 메일 | 위 앱에 `mail` 추가, 관리자와 사용자가 각각 허용 | 수신처별 본문·전용 링크를 확인하고 승인한 시험 대상 한 곳으로만 확인한다. HTTP 202는 발송 접수다. |
| 개인 주소록 | 해당 환경의 태그·연락처 API와 `contact.read`를 공급사가 확인한 경우에만 사용 | 사용자 동의 후 태그와 연락처를 조회한다. 미지원 시 수신처 그룹이나 명단 입력을 사용한다. |
| 클로바노트 회의자료 | [기관 연결](CLOSED-CONNECTOR-INSTALL.md)의 OIDC 리소스와 본인 `ainote.read` | 승인된 모델과 사용자만 회의 목록을 보고, 미리 본 녹취록 중 선택한 건만 첨부한다. 미지원 시 TXT를 직접 첨부한다. |

첨부 가이드의 4~19쪽은 정부용 앱·위임·네트워크, 38~39쪽은 메일 조회, 66~73쪽은 메일 발송, 76쪽은 오류 대응 근거다. 45쪽의 AI노트 바로가기 코드는 타 제품 전용이다. 개인 주소록과 클로바노트 API의 정부망 제공 여부는 이 가이드로 확인되지 않는다. 조직 구성원 조회 권한은 개인 주소록 권한으로 대체할 수 없다. 기관 통합 로그인에서는 가입 메일용 SMTP가 필요 없다. 게시판·봇·간부 일정은 별도 일반 앱으로 분리한다. 메일 일괄 삭제·사진 변경 권한은 필요 없다.

## 2. 설치 관리자가 서버에 준비한다

1. 기존 회원 DB와 비밀 파일을 분리 백업한다. [기관 연결 설치](CLOSED-CONNECTOR-INSTALL.md)와 [취합 DB 전환](HWPX-COLLECTION.md#기존-postgresql-설치-전환)을 확인한다. 기존 settings, collection_works_grants, galpi_connector_results, galpi_market_events를 사용한다. 적용된 스키마를 다시 생성하지 않는다.
2. HTTPS 원점, 기관 로그인, 소속별 회원 매핑과 `GALPI_OPS_ADMINS`를 설정한다. 대상자는 한 번 로그인한다. 검증한 회원 workspace와 본인 네이버웍스 이메일을 일대일로 매핑한다. 사용자 입력 이메일이나 다른 사람의 메일함을 위임 대상으로 쓰지 않는다.
3. 정부용 Developers Console에서 최고 관리자가 권한 위임 앱을 등록한다. 등록 메뉴와 계약은 공급사에 확인한다. 대상 구성원을 최소로 제한하고 Client ID, Client Secret, Service Account, RSA 개인 키를 준비한다. 알파와 운영은 별도 프로필로 구분한다.
4. 해당 환경의 인증·API 호스트와 세 주소를 가이드 및 공급사의 승인표와 대조한다. 모든 서비스 노드에서 세 주소의 TCP 443을 허용하고 TLS 1.2 이상과 시각 동기화를 확인한다. 이 구현은 두 호스트를 동일한 세 사설 IPv4 주소에 고정하고 호스트 이름으로 인증서를 검증한다. 다른 주소 체계나 전용 프록시를 쓰는 환경에서는 적용 전 별도 확인이 필요하다. SMTP와 역방향 수신 포트는 열 필요가 없다.
5. 서버의 서비스 계정 전용 디렉터리(0700)에 아래 설정 파일과 참조 파일을 각각 0600으로 배치한다. 소스 저장소와 웹 정적 경로에는 두지 않는다. 다음 값은 모두 가상 예시다.

```json
{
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
}
```

- `key`는 암호화된 개인 토큰에 쓰는 Fernet 키다. 기관 비밀 관리 절차로 생성한 32바이트 난수의 URL-safe Base64 값을 사용한다. 키를 화면이나 로그에 출력하지 않는다. 여러 서버는 같은 키와 프로필을 사용한다.
- `auth_host`, `api_host`에는 도메인만 입력한다. HTTPS, 443, 토큰 경로와 v1.0 사용자 경로는 자동 구성된다. `secret_file`은 한 줄의 Client Secret, `private_key_file`은 서명용 PEM이다. 사설 인증기관은 `ca_file`에 신뢰할 CA 묶음의 PEM 파일명을 추가한다. 참조 파일은 설정 파일과 같은 디렉터리의 일반 파일이어야 한다.
- `org`는 소속 매핑과 정확히 일치해야 한다. `members`의 왼쪽은 회원 workspace이고 오른쪽은 검증한 네이버웍스 본인 이메일이다. 클로바노트의 공급자 workspaceId와 구분한다.
- `permissions`는 관리자도 넘을 수 없는 한도다. `mail.read`를 기본으로 하고 필요할 때만 `mail`, `contact.read`를 추가한다. `profiles`에 운영 서버와 별도 앱을 추가할 때 서로 다른 `ref`와 `environment` 값 `production`을 지정한다.

서비스에 `GALPI_CONNECTORS_MODE=closed`, `GALPI_WORKS_GOV_FILE=/etc/galpi/works/government.json`을 지정한다. 일반용 `GALPI_COLLECTION_WORKS_FILE`은 함께 사용하지 않는다. 정부용 설정이 지정되면 오류가 있어도 일반용 로그인으로 넘어가지 않는다. 서비스와 같은 계정·환경에서 실제 원점으로 아래 명령을 실행한다.

```sh
python -m galpi.connector_install --origin https://work.example.test
```

외부 호출 없이 설정·서명·CA 형식을 검사한다. `worksProfiles`와 `worksAccounts`가 계획과 일치하고 `unmappedProfiles`가 0인지 확인한다. 환경변수를 변경했다면 모든 노드를 재시작한다. 이후 승인 프로필 선택과 권한·대상 변경, 적용·중지는 관리자 웹에서 한다.

## 3. 관리자 화면에서 시험하고 적용한다

1. **네이버웍스** 탭의 기관과 알파 앱을 확인한다. 목록이 비면 소속, 수신 계정의 첫 로그인, 서버 파일 권한과 검사 결과를 확인한다.
2. 시험 사용자 한 명과 조회만 선택하고 **연결 시험**을 누른다. 로컬 RS256 서명과 인증·API 호스트별 세 경로의 TLS 연결을 확인한다. 기본 연결만 시험하면 토큰을 발급하지 않는다. 추가 기능은 아래 기준으로 실제 토큰 발급과 조회를 시험한다.
3. 5분 안에 **저장 및 활성화**를 누른다. 시험 뒤 값을 바꾸거나 다른 관리자가 먼저 저장했으면 다시 조회·시험한다. 실패한 시험은 기존 DB 설정을 덮어쓰지 않는다. 서버 비밀·매핑 자체가 변경되면 안전을 위해 기존 연결이 차단되므로 변경 전 중지한다.
4. 사용자가 **자료 취합 → 네이버웍스 연결**에서 동의한다. 서버는 사용자마다 서비스 계정 JWT에 delegated_user를 넣고 이메일을 URL 인코딩해 같은 계정의 안 읽은 메일 수를 확인한다. 첫 조회 성공과 관리자 시험 성공을 구분한다. 자동 회신 확인 때문에 해제 전까지 토큰을 갱신할 수 있다.
5. 합성 요청과 회신을 선택하고 일반 첨부를 확인한다. 대용량 링크 첨부는 원본을 직접 등록한다. 발송 권한과 주소록은 필요할 때만 각각 동의한다. 수신 기관별 발송 버튼을 누르기 전까지 실제 메일은 나가지 않는다.
6. **기관 연결**에서 별도 클로바노트 프로필, workspaceId, 대상 모델·사용자를 시험·적용한다. [클로바노트 검증 안내](CLOVANOTE-CLOSED-EVAL.md)를 참조한다. 사용자는 본인 위임 후 미리보기와 첨부를 확인한다.
7. 운영 프로필로 전환할 때 같은 순서로 재시험한다. 적용 판과 감사 기록을 확인하고 사용자에게 재연결을 안내한다. 환경이나 계정이 바뀌면 취합에서 보낸 요청을 다시 선택한다.

## 4. 장애와 권한 회수

- 인증 실패는 위임 앱 종류, 사용자 범위, 권한, 서비스 계정, 키 및 서버 시각을 확인한다. 연결 오류는 승인한 세 주소와 인증서 체인을 점검한다. 인증서 검증을 끄지 않는다.
- 429는 대기 후 확인한다. 발송 도중 타임아웃이나 5xx가 발생하면 보낸메일함을 먼저 대조한다. 같은 요청을 자동 재발송하지 않는다.
- 사용자가 연결을 해제하면 해당 연결의 로컬 토큰이 제거된다. 관리자의 **네이버웍스 사용 중지**와 재적용은 해당 기관의 기존 개인 연결을 해제한다. 이미 접수된 메일과 취합 이력은 유지된다. 공급사에서 발급한 토큰은 만료 전까지 유효할 수 있어 필요하면 공급사에서도 권한을 회수한다.
- 전출·키 재발급·매핑 변경 전에 중지하고 모든 노드의 파일을 함께 갱신한다. 새 키 발급 시 이전 키가 즉시 무효화될 수 있다. 검사 후 재시험·적용한다. 복구 시 유효한 이전 승인 프로필을 다시 시험한 뒤 적용한다. 비밀값이나 실제 회의·메일 원문은 장애 접수 자료에 포함하지 않는다.

## 기능별 설정과 인수 시험

정부용 가이드 39쪽은 포틀릿의 본문 제공에 제한을 명시한다. 이번 연결은 본문과 일반 첨부에 일반용 API가 제공된다는 가정으로 구현했다. 아래는 실제 폐쇄망에서 인수할 때의 절차다. 실패 기능과 종속 기능을 제외하고 다시 시험할 수 있다. 알파에서 확인하기 전에는 운영용으로 선택하지 않는다.

설치 시 위 profiles 항목 안에 `tools`를 추가한다. 아래는 가상 예시다. 자동 변환할 사용자만 `on_ids`에 넣고 같은 사용자를 `members`에서 제거한다. `permissions`에는 발송 시 `mail`도 추가한다. 개인 위임 앱과 일반 앱은 각각 발급한 별도 자격증명을 사용한다. 기관 범위를 확인한 도메인만 등록한다. `readers`에서 허용한 사용자만 해당 기능을 시험·사용한다. 생략한 기능은 관리자가 선택한 사용자 모두가 사용할 수 있다. 민감한 기능에는 시험 관리자와 승인된 사용자만 명시한다.

```json
{
  "features": [
    "mapping",
    "directory",
    "organization",
    "inbox",
    "business_contact",
    "mail_search",
    "posts",
    "post_files",
    "body",
    "download",
    "sync",
    "dispatch",
    "send",
    "calendar",
    "executive",
    "event",
    "board",
    "bot",
    "remind",
    "reply", "forward", "big_download",
    "event_update", "event_delete",
    "post_download", "post_upload", "bot_file"
  ],
  "domain_id": 123,
  "email_domains": [
    "example.test"
  ],
  "on_ids": {
    "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa": "portal01"
  },
  "service_app": {
    "client_id": "<일반 앱 Client ID>",
    "service_account": "app@example.test",
    "secret_file": "app.secret",
    "private_key_file": "app.pem"
  },
  "probe_post": {"기관 공지": 9},
  "probe_event": "meeting",
  "probe_post_file": {"기관 공지": "F1"},
  "probe_big_message": 7,
  "probe_big_name": "large.txt",
  "storage": {"host": "files.example.test", "ips": ["10.77.22.14"], "prefix": "/approved/"},
  "bigfile": {"host": "large.example.test", "ips": ["10.77.22.15"], "prefix": "/"},
  "probe_message": 7,
  "probe_attachment": 2,
  "boards": {
    "기관 공지": "11"
  },
  "executives": {
    "기관장": "chief@example.test"
  },
  "bot_id": "83",
  "channels": {
    "시험방": "12"
  },
  "readers": {
    "post_download": ["aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"],
    "post_upload": ["aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"],
    "bot_file": ["aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"],
    "event_update": ["aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"],
    "event_delete": ["aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"],
    "business_contact": ["aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"],
    "posts": ["aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"],
    "post_files": ["aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"],
    "executive": [
      "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    ],
    "board": [
      "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    ],
    "bot": [
      "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    ],
    "remind": [
      "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    ]
  }
}
```

| 선택 기능 | 시험 및 확인 항목 |
|---|---|
| 포털 ID 자동 매핑 | 일반 앱 user 권한으로 100건씩 변환한다. 누락·중복·허용 도메인 외 주소는 적용하지 않는다. 매핑은 재시험·적용 시 갱신한다. |
| 조직과 구성원 | orgunit.read와 user를 각각 시험한다. 부서 주소와 개인 주소를 구분하고 기관 도메인 필터를 확인한다. 취합 명단에서는 행을 골라 기관명을 확인한다. |
| 안 읽은 메일 → 본문 → 첨부 | 관리자 본인으로 시험에 동의한다. 일반 파일을 붙인 합성 메일과 첨부 번호를 미리 등록한다. 본문 응답과 첨부 파일명·크기를 대조한다. 대용량 링크는 직접 등록한다. |
| 보낸 요청 선택·회신 자동 취합 → 취합 요청·재안내 | 받은메일함·보낸메일함과 일반 첨부를 확인한다. 활성화 후 합성 HWPX 요청·회신을 주고받고 올바른 기관에만 반영되는지 확인한다. |
| 문서 첨부 메일 | 위임 앱 mail 권한을 확인한다. 활성화 후 본인이 발송에 동의하고 주소·등급·내용과 대화 문서 또는 로컬 파일 한 개를 검토한다. 최대 8 MiB, 수신처 50개까지 개별 발송한다. |
| 내 일정·간부 일정·내 일정 등록 | calendar.read 조회는 본인 위임과 일반 앱을 구분한다. 간부는 승인된 목록에서만 고른다. 등록은 calendar 권한 확인 후 한국 시각의 개인 비공개 일정으로 시험한다. |
| 게시판·봇·미제출 기관 봇 | 일반 앱 board 권한과 게시판 공개 범위, bot 및 bot.message 권한과 봇 ID를 확인한다. 발송 전 대상 게시판·개인·대화방을 확인한다. 미제출 알림은 자료 취합에서 기관별 개인 주소로만 보낸다. |

추가 기능이 있는 프로필은 회신 취합과 취합 발송을 각각 선택한다. 기존 tools 없는 기본 메일 프로필은 이전 권한 동작을 유지한다. 기능별 결과를 확인하고 5분 안에 적용한다. 적용하면 기존 개인 연결이 해제된다. 개인 메일은 다시 동의하고 연결한다. 서버 파일 변경은 모든 노드에 같은 내용으로 반영하고 다시 시험한다.

관리자 시험으로는 발송·등록이 이루어지지 않는다. 권한 시험이 통과해도 쓰기 권한과 실제 수신 여부는 알파 전용 계정으로 검수한다. 네이버웍스 메뉴 또는 대화에서 업무를 선택하고 실행 전 확인을 거친다. 대화에서 AI가 만든 초안은 기존 대화 기록에 남는다. 조회 원문은 모델에 자동 전달하지 않는다. 확인 후 응답이 끊기면 재전송 전에 공급자 화면부터 대조한다.

참고한 일반용 명세는 [조직 검색](https://developers.worksmobile.com/kr/docs/orgunit-search), [구성원 검색](https://developers.worksmobile.com/kr/docs/user-search), [메일 API](https://developers.worksmobile.com/kr/docs/mail), [일정 조회](https://developers.worksmobile.com/kr/docs/calendar-event-user-list)다. 폐쇄망에서 본문과 첨부 외에도 실제 설치 버전별 경로·권한과 응답 구조를 인수 시험한다.

### 추가 조회 기능

- `business_contact`는 [구성원 검색](https://developers.worksmobile.com/kr/docs/user-search) 응답에서 같은 기관의 직급·직책과 업무 전화만 추가로 제공한다. readers에 조회자를 명시한다. 휴대전화와 개인 이메일은 노출하지 않는다.

- `mail_search`는 본인 위임으로 받은메일함·보낸메일함·전체 중 하나를 [검색](https://developers.worksmobile.com/kr/docs/mail-search)한다. 기본값은 받은메일함이다. 검색 결과에서 본문과 파일 내용은 제외한다. 답장과 전달은 각각 활성화한다. 원래 대화의 스레드와 첨부파일은 자동 승계하지 않는다.
- `posts`는 일반 앱에 `board.read`를 추가하고 [게시글 목록](https://developers.worksmobile.com/kr/docs/board-post-list)과 [본문](https://developers.worksmobile.com/kr/docs/board-post-get)을 시험한다. 제목 필터는 현재 페이지 기준이므로 다음 페이지가 있으면 계속 조회한다. `post_files`는 첨부 목록까지 제공한다. 파일 전송은 아래 설정을 별도로 적용한다.
- 두 게시글 권한은 각각 `readers`에 관리자 본인과 승인된 사용자를 명시해야 한다. `probe_post`의 키는 `boards` 표시명과 일치해야 한다. 기관 전체 공개가 가능한 게시판만 해당 프로필에 포함한다.
- [클로바노트 상세](https://developers.worksmobile.com/kr/docs/ainote-user-note-get)에서 참석자 이름만 별도로 조회할 수 있다. 발화자 이름과 참석자 명단은 다를 수 있다. 명단은 녹취 본문·첨부 토큰에 저장하지 않는다. 녹음 원본은 제공받을 API를 확인하기 전까지 직접 첨부한다.

[도구 목록과 호출 규격](CONNECTOR-TOOLS.md)

## 선택 기능별 이관 시험

### 원문 답장·전달과 기한부 첨부

본문·발송을 켜고 reply와 forward를 각각 선택합니다. probe_message의 발신자와 인용 본문으로 일반 메일 형식을 시험합니다. 원래 스레드와 첨부는 승계하지 않습니다. big_download는 본문과 함께 선택합니다. probe_big_message와 probe_big_name에 본인의 만료 전 합성 파일을 지정해 다운로드와 크기를 시험하세요. 기한부 파일은 64 MiB까지 받습니다. 대용량 발송은 지원하지 않습니다.

### 내 일정 수정·삭제

본인 일정 조회와 함께 event_update 또는 event_delete를 선택합니다. calendar 권한과 probe_event에 등록한 본인 소유 비공개 일정을 조회합니다. 한국 시간의 단일 일정만 사용하고 참석자·반복·알림·첨부가 있는 일정은 제외하세요. 알파 계정에서 각각 수정·삭제 후 원본 서비스에서 확인합니다.

### 파일 서버 준비

설치 담당자가 storage에 게시판·봇용 HTTPS 호스트와 승인 경로, bigfile에 기한부 다운로드 호스트와 download 앞 경로를 등록합니다. 각각 승인 사설 IP와 서버 인증서를 확인하세요. 예시 주소는 가상입니다. 등록 범위를 벗어나는 이동은 차단합니다. 실제 이관 환경에서 주소나 형식이 다르면 해당 기능은 끄고 원본 서비스에서 직접 처리하세요.

### 게시판과 봇 파일

게시글·첨부 목록과 함께 post_download를 켜고 probe_post_file에 게시판별 시험 파일 ID를 넣어 다운로드를 대조합니다. post_upload는 게시글 조회·공지 등록, bot_file은 봇 발송과 함께 선택합니다. 업로드 시험은 대상·권한과 저장소 TLS 연결을 확인합니다. 일정 수정·삭제 및 게시판·봇 파일 기능별 readers에 시험 관리자와 허용 사용자를 명시하세요. 활성화 후 합성 문서 한 개로 게시판과 봇 수신처를 확인합니다. 올리는 파일은 8 MiB까지입니다.

관리자 시험과 별도로 사용자가 원본을 선택하고 실행 직전 대상을 확인한다. 확인은 5분 안에 한 번 가능하다. 기존 일정이나 게시글 내용이 바뀌면 새로 조회한다. 파일 업로드 도중 연결이 끊기면 게시판과 수신함을 대조하고 미사용 파일의 처리 정책을 공급사에 확인한다.

일반용 [메일 발송](https://developers.worksmobile.com/kr/docs/mail-create), [기한부 파일](https://developers.worksmobile.com/kr/docs/mail), [일정 변경](https://developers.worksmobile.com/kr/docs/calendar-default-event-user-update-put)과 [삭제](https://developers.worksmobile.com/kr/docs/calendar-default-event-user-delete), [파일 전송](https://developers.worksmobile.com/kr/docs/file-upload), [게시글 첨부](https://developers.worksmobile.com/kr/docs/board-post-attachment-create)를 가정한 구현이다. [클로바노트 상세](https://developers.worksmobile.com/kr/docs/ainote-user-note-get)에서 녹음 원본 다운로드 경로는 확인되지 않았다. 폐쇄망 제공 여부와 응답 형식은 각 기능을 시험해 판단한다.
