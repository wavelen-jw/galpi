# 기관 로그인과 자료원별 이용 동의

갈피 계정은 [기관 연결표](INSTALL.md#폐쇄망-기관-로그인-연동)의 발급자와 고정 개인 식별자로 찾습니다. 이메일 자동 가입은 지원하지 않습니다. 기관 로그인을 마친 뒤에도 각 자료원의 이용 대상·허용 모델·기관 권한을 확인합니다. 갈피 로그인 토큰은 자료원에 보내지 않습니다.

## 설치

1. 회원 DB를 백업하고 스키마 소유자로 [커넥터 갱신 SQL](../scripts/galpi_connectors_upgrade.sql)을 다시 적용합니다. 별도 웹 역할에는 파일 상단의 권한을 부여합니다. 새 임시 테이블은 `galpi_oauth`입니다. [의존성 목록](../requirements.lock)에 추가한 PyJWT와 기존 cryptography도 폐쇄망 설치본에 포함합니다.
2. 기관 포털에 갈피를 서버형 클라이언트로 등록합니다. 반환 주소는 갈피의 HTTPS 원점에 `/work/account/oidc`를 붙인 고정 주소입니다. 주소를 정확히 지정하고 프록시에서 이 경로의 질의 문자열·인증 헤더·쿠키·본문을 기록하지 마세요. 브라우저가 포털의 내부 주소를 해석하고 인증서를 신뢰하는지 확인하세요.
3. `GALPI_AUTH_MODE=institution`, `GALPI_INSTITUTION_LINKS`, `GALPI_CONNECTORS_FILE`을 설정합니다. 외부 연결은 끄고 [내부 자료원 경로](CONNECTORS.md)를 등록합니다. 아래 예시를 서비스 전용 절대 경로에 저장한 뒤 `GALPI_OIDC_FILE`로 지정하고 재시작합니다. 이 변수를 생략하면 기존 기관 인증 모듈 경로가 유지됩니다.
4. 포털의 클라이언트 비밀값과 독립된 Fernet 키를 각각 파일로 보관합니다. 키는 32바이트 난수를 URL 안전 Base64로 인코딩한 값입니다. 두 파일 모두 서비스 계정 전용 권한 0600으로 보호하고 저장소·백업·웹 공개 폴더 밖에 둡니다. 다중 웹 서버는 같은 구성과 키를 사용합니다. 비밀 파일의 상대 경로는 OIDC 설정 파일 기준입니다.

```json
{
  "issuer": "https://portal.internal",
  "ip": "10.10.20.15",
  "ca_file": "portal-ca.pem",
  "client_id": "galpi",
  "client_secret_file": "client.secret",
  "key_file": "vault.key",
  "check_seconds": 30,
  "offline_access": true,
  "endpoints": {
    "authorize": "https://portal.internal/authorize",
    "token": "https://portal.internal/token",
    "jwks": "https://portal.internal/jwks",
    "introspect": "https://portal.internal/introspect",
    "revoke": "https://portal.internal/revoke"
  },
  "resources": {
    "records": {
      "label": "업무 기록",
      "audience": "https://records.internal",
      "scope": "records.read",
      "endpoints": ["https://records.internal/search", "https://records.internal/read"]
    }
  }
}
```

포털은 단일 내부 HTTPS 원점을 사용합니다. 서버는 설정 IP와 CA를 사용하고 외부 탐색과 리디렉션을 허용하지 않습니다. 발급자는 연결표와 일치해야 합니다. 자료원의 검색·원문 주소는 커넥터의 내부 경로와 해당 권한 설정 양쪽에 등록합니다. 로그인만 사용할 때는 `resources`를 비워 둘 수 있습니다.

## 포털의 지원 조건

- 인증 코드와 PKCE S256, 쿼리 방식 반환, client_secret_basic, RS256 서명과 kid가 있는 공개키 목록을 사용합니다. [OpenID Connect Core](https://openid.net/specs/openid-connect-core-1_0.html)와 [OAuth 보안 권고](https://www.rfc-editor.org/rfc/rfc9700.html)를 참고하세요.
- 접근 토큰은 Bearer 방식이며 `expires_in`이 필요합니다. 자료원은 `resource`로 대상 주소를 요청하고 사용자 동의를 받습니다. 갱신 토큰이 없거나 갱신이 거부되면 다시 연결합니다. 갱신 토큰을 발급받는 데 별도 동의나 서버 정책이 필요한지 확인하세요.
- [권한 확인](https://www.rfc-editor.org/rfc/rfc7662.html) 응답에 active, sub, client_id, aud, scope, exp가 필요합니다. 로그인 대상은 client_id, 로그인 범위는 openid를 포함해야 합니다. 자료원은 지정한 audience와 scope를 확인합니다. 포털은 [토큰 회수](https://www.rfc-editor.org/rfc/rfc7009.html)를 지원해야 합니다.

## 사용과 복구

- 관리자는 **운영 현황 → API·MCP 커넥터**에서 Bearer 토큰, 사용자별 인증 필요, 기관 OAuth 항목을 선택합니다. 연결 시험에만 쓸 전용 키를 입력하고 시험한 뒤 활성화합니다. 파일 등록은 해당 자료원에 `"auth":"bearer", "personal":true, "oauth":"records"`와 시험용 `secret_file`을 지정합니다. 마켓 게시는 별도입니다.
- 사용자는 **기관 계정으로 계속 → AI 검색 범위 → 연결된 자료원 → 기관 계정으로 연결**을 누릅니다. 같은 계정으로 포털에서 동의하면 원래 창에서 조회합니다. 자동 반영이 늦으면 **연결 확인**을 누르세요.
- 로그인과 자료원 승인은 최대 8시간입니다. 사용 시 갱신하며 로그인 상태 확인 주기는 기본 30초, 설정 범위는 1~60초입니다. 새 자료 조회 시에는 포털에 다시 확인합니다. 권한 변경이 포털에 반영되기까지의 시간은 별도입니다.
- **선택 계정 인증 회수**, **개인 인증 일괄 회수**, 사용자 **인증 해제**는 기존 연결과 선택 자료의 재사용을 중단합니다. 갈피 로그아웃 시 해당 세션과 계정의 OAuth 자료원 연결을 해제합니다. 기관 포털 자체의 로그인은 유지됩니다. 재연결까지 금지하려면 기관 권한 또는 이용 대상을 변경합니다.
- 일시 장애 시 확인이 필요한 요청은 중단합니다. 복구 후 다시 조회하세요. 회수 요청은 로컬 차단 후 만료 전까지 주기적으로 재시도합니다. 갱신 응답 유실이나 회수 중 서버 손실 시 포털의 발급 기록을 별도로 확인합니다.
- 폐쇄망에서도 내부 인증 서버에 대한 회수 재시도는 동작합니다. 외부 연결 점검은 하지 않습니다. 웹 서버 여러 대가 PostgreSQL을 공유하면 회수 건별로 한 서버가 처리를 맡습니다. 담당 서버가 중단되면 60초 후 다른 서버가 다음 점검 때 이어받을 수 있습니다. 점검 간격은 30초이며 처리 시간만큼 늦어질 수 있습니다.
- 암호화한 인증 정보는 비영속 PostgreSQL 테이블에 저장하고 갈피 백업에서 제외합니다. DB 비정상 종료, 대기 서버 승격 또는 복원 후 다시 로그인하고 자료원에 동의하세요. [복구 후 재개 절차](TOOL-MARKET.md#장애-복구와-재개)에 따라 관리자가 기존 권한을 대조합니다. 복원 전에 포털에서 발급된 토큰은 필요시 포털에서도 회수하세요.
