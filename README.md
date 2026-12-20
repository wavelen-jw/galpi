# 갈피 2.1.0

갈피 프로젝트의 웹서비스 이름은 **모두의 행정AI**입니다. 채팅으로 업무자료를 찾고 작성한 답변을 온편집에서 한글 문서로 열어 편집할 수 있습니다. 좌측 로고에 전체 명칭을 표시하고, 답변 작성자 표시 등 좁은 영역에서는 **모행AI**로 표시합니다. [운영 웹](https://chat.govpress.cloud/)

- **대화와 자료**　GPT-6 Luna와 Solar Mini 4.5를 대화 중에 전환할 수 있습니다. 허용된 자료·이전 대화·판본을 검색하고, 답변의 출처에서 원문을 확인할 수 있습니다. 섹션은 대화목록 정리에 사용합니다.
- **여러 문서 검토**　첨부의 목차와 표를 참고해 여러 파일에 입력을 배분합니다. 전체 검토 요청에서는 추가 자료를 우선 확보하며, 들어가지 않은 파일이나 구간을 답변 아래에서 확인할 수 있습니다.
- **업무공간 버전 관리**　같은 공간에 같은 이름으로 다시 올리면 바뀐 파일은 새 버전으로, 같은 내용은 기존 파일로 연결합니다. 이름이 비슷한 파일은 묶을지 먼저 확인합니다. **버전 N개**를 누르면 이전 파일을 열거나 본문을 비교할 수 있습니다. **⋯**에서 확정본 지정, 새 버전 추가, 묶기·분리, 이전 버전 복원을 할 수 있습니다. 복원은 이전 내용을 새 버전으로 추가하며 확정본과 기존 인용은 유지합니다.
  - 계정의 업무공간에는 문서별 최신 파일을 40개씩 표시합니다. 이전 버전의 본문도 검색할 수 있습니다. 파일을 등록할 때는 같은 공간에서 연도·부서·대상이 남은 파일명으로 묶기 후보를 찾습니다. 본문 차이는 **변경 내용 비교**를 열었을 때 선택한 두 버전만 계산합니다. 추천되지 않은 파일은 **다른 문서와 묶기**로 직접 연결할 수 있습니다.
- **기획보고서**　같은 모델이 초안을 쓴 다음, 관련 내용을 논점별로 묶어 중복을 줄이고 공공보고서 형식으로 정리합니다. 항목당 두 줄을 권장합니다. 세 줄 이상은 미리보기에서 안내하고 원고 그대로 열고 저장할 수 있습니다.
- **온편집**　채팅 답변의 **한글 문서로 열기**를 누르면 새 문서가 열립니다. 기존 문서의 부분 수정은 미리보기에서 검토합니다. PC에서는 채팅과 온편집 사이의 경계를 움직여 너비를 조절합니다. 주간업무보고 취합에서는 부서별 제출본을 이어 붙입니다.
- **개인화**　자동 기억을 켜면 직접 밝힌 업무 배경과 결정, 반복한 작성 선호를 근거와 함께 정리합니다. 개인화 메뉴에서 근거 확인·정정·삭제가 가능합니다.
- **공유 업무공간 개발본**　선택한 저장본을 동료와 공유하고 버전별 의견을 남깁니다. 온편집 1.7.23 공동편집 키트를 연결하면 채팅 우측에서 HWPX를 함께 편집하고, 선택한 부분의 AI 수정안을 검토해 적용할 수 있습니다. [사용법과 연동 조건](galpi/SHARING.md)

[신규 설치](#신규-설치) · [서빙](#서빙) · [저장소 구조](#저장소-구조) · [검증](#검증) · [기능과 설정](galpi/README.md) · [온편집 연동](galpi/onedit/README.md)

## 저장소 구조

| 경로 | 역할 |
| --- | --- |
| `galpi/` | 회원 웹, 업무 검색·개인화, 작성 스킬, 온편집 연동 |
| `galpi/core/` | 대화 실행기, 모델 입력 구성, Solar 연결, Nemotron 색인 |
| `galpi/backend/` | 공통 문서 파서, SQLite 저장소, 내부 API, 검색과 모델 프로토콜 |
| `tests/backend/`, `tests/core/`, `tests/galpi/` | 백엔드, 대화 실행기, 제품 기능의 Python 회귀검사 |
| `web/` | 갈피 채팅과 편집 패널 |
| `public/` | 기술 안내와 모델 종합평가 페이지 |
| `scripts/`, `ci/` | 빌드, 정적 검사, 브라우저 회귀와 배포 묶음 |

이 저장소는 온편집 SDK와 연결하는 코드를 포함합니다. 편집기 원본은 [온편집 저장소](https://github.com/wavelen-jw/onedit)에 있습니다. 사용자 DB, 원본 파일, API 키, 모델 가중치와 내려받은 SDK·런타임은 Git에서 제외합니다.

기존 평가 열람 환경은 보관된 서버 사본에서 예전 `chatnext/` 경로를 읽습니다. 신규 설치는 `galpi/backend/`에 포함된 열람 기능으로 시작합니다.

## 신규 설치

Linux, Python 3.12, Node.js 22, npm 10 기준입니다. PDF 텍스트 추출에는 `pdftotext`와 `prlimit`이 필요합니다. 주간업무보고 취합에는 실행 시에도 Node.js가 필요합니다. 아래 명령은 Bash에서 저장소 루트를 기준으로 실행합니다.

```bash
# Ubuntu에서 필요한 경우
sudo apt-get install python3.12-venv poppler-utils util-linux

git clone https://github.com/wavelen-jw/galpi.git
cd galpi
umask 077
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.lock
npm ci --ignore-scripts
GALPI_ONEDIT_VERSION=1.7.0 npm run build -- --base /work/
```

빌드는 [온편집 1.7.0 릴리스](https://github.com/wavelen-jw/onedit/releases/tag/v1.7.0)의 SDK와 편집기 런타임을 다운로드하고 지문을 확인합니다. 서빙에는 빌드 결과 `dist/`와 같은 릴리스의 `.onedit/releases/1.7.0/`이 필요합니다. 이미 준비된 세트로 오프라인 빌드를 할 수 있습니다.

모바일 열기 버튼 겹침을 수정한 온편집 1.7.0 연계 개발 키트는 별도로 검증했다. SDK SHA-256은 `3dc8da8c1a43a4739e72f371e75cadd468d8bad8ecd19d2013e633b5fba295a5`, 런타임 SHA-256은 `639fe434d37262caa34773f243a6f8ce368267fc0dc6c1866226e043a414cd5e`이다. 해당 키트를 적용할 때는 공개 1.7.0 세트와 별개의 검증된 릴리스 디렉터리에서 빌드하고, `dist/onedit.json`과 SDK·런타임의 지문이 일치하는지 확인한다.

```bash
GALPI_ONEDIT_VERSION=1.7.0 GALPI_ONEDIT_OFFLINE=1 npm run build -- --base /work/
```

### 첫 실행에만 저장소 초기화

```bash
export GALPI_HOME="$HOME/.local/share/galpi"
python -m galpi.standalone
```

초기화는 회원가입 코드와 보관 대화 열람 코드를 각각 생성해 현재 터미널에 한 번 표시합니다. 서버에는 검증값과 서명 키가 저장됩니다. 초기화 대상은 저장소 바깥의 **아직 존재하지 않는 디렉터리**여야 합니다.

기존에 코드 하나를 공유하던 설치는 같은 코드를 계속 사용할 수 있습니다. 이 경우 회원가입과 보관 대화 열람에 공통 검증 횟수 제한을 적용합니다. 코드를 분리할 때는 아래 명령으로 접근 코드 파일만 교체하세요. 교체 후 서버를 재시작하면 이전 보관 대화 열람 쿠키가 만료됩니다. 기존 계정의 이메일과 비밀번호는 계속 사용할 수 있습니다.

```bash
python -m galpi.standalone --rotate-access "$CHATNEXT_ARCHIVE_ACCESS_FILE"
```

신규 설치에는 빈 평가 자료 목록이 들어갑니다. 운영 DB, 기존 계정, 첨부, 비공개 평가 원문, 모델 가중치, API 키는 Git에 포함하지 않습니다. 기존 운영 환경은 기존 저장소를 연결해서 사용하세요.

## 서빙

[신규 설치용 진입점](galpi/standalone.py)이 기존 갈피 웹 앱에 두 모델을 연결합니다. 외부 모델 사용 권한이 있는 계정이 필요합니다. 대화·자료 중 전송이 허용된 부분은 공급자 API로 전달됩니다. 실제 업무자료를 사용하기 전에 전송 범위를 확인하세요.

### 1. 서버 환경 설정

아래 두 호스트를 소유한 도메인의 서로 다른 HTTPS 호스트로 바꾸세요. 같은 상위 도메인을 권장합니다. 경로와 끝 슬래시 없이 입력합니다. 별도 터미널이나 서버 재시작 시에도 환경값이 필요합니다.

```bash
source .venv/bin/activate
umask 077
export GALPI_HOME="$HOME/.local/share/galpi"
export GALPI_ONEDIT_HOST_ORIGIN=https://chat.example.org
export GALPI_ONEDIT_EDITOR_ORIGIN=https://editor.example.org
export CHATNEXT_EMBEDDING=lexical

read -rsp 'OpenAI API key: ' OPENAI_API_KEY && echo
read -rsp 'Upstage API key: ' UPSTAGE_API_KEY && echo
export OPENAI_API_KEY UPSTAGE_API_KEY
```

| 서버 변수 | 쓰임 |
|---|---|
| `OPENAI_API_KEY` | GPT-6 Luna · `gpt-6-luna` |
| `UPSTAGE_API_KEY` | Solar Mini 4.5 · `solar-mini-4-5-261203` |
| `GALPI_HOME` | 가입 코드 검증값, 사용자 저장소, Solar 사용량 장부. 서비스 실행 계정만 접근 가능하도록 권한 0700 유지 |
| `CHATNEXT_EMBEDDING` | 위 예시는 가중치 없이 키워드 검색으로 시작. 의미 검색은 아래 별도 설정 필요 |

키를 명령행 인자나 프런트엔드 환경변수에 넣지 마세요. 상시 운영 시에는 서버의 비밀 관리 기능으로 주입하세요. 신규 설치용 Solar 어댑터에는 기존 누적 사용액 보호 한도 15달러가 적용됩니다. Luna 비용은 별도입니다.

### 2. 앱 시작

```bash
python -m uvicorn galpi.standalone:create_site --factory \
  --host 127.0.0.1 --port 8000 --workers 1 \
  --proxy-headers --forwarded-allow-ips 127.0.0.1 --no-access-log
```

로그인, 대화 스트리밍, 온편집 임베드를 한 프로세스에서 처리합니다. 자동 기억 정리도 앱 수명 주기에 연결됩니다. 터미널에서 실행하면 Ctrl+C로 종료할 수 있습니다.

### 3. HTTPS 프록시 연결

두 DNS 레코드를 프록시 서버로 연결합니다. Caddy가 같은 서버에 있고 두 호스트에 TLS 인증서를 발급할 수 있을 때의 Caddyfile 예시입니다. 사내망에서는 해당 기기가 신뢰하는 인증서를 사용하세요.

```caddyfile
chat.example.org, editor.example.org {
    reverse_proxy 127.0.0.1:8000 {
        flush_interval -1
    }
}
```

브라우저에서 **https://chat.example.org/** 를 엽니다. HTTP 주소로 직접 접속하면 Origin과 보안 쿠키 검증 때문에 로그인할 수 없습니다. 다른 프록시를 쓰는 경우 원래 Host와 HTTPS 정보를 유지하고 SSE 버퍼링을 끄세요. 편집기 호스트에는 동일 서버를 연결하고 `.onedit/`나 사용자 저장소를 정적 파일로 공개하지 마세요.

1. 회원가입 화면에서 이름과 이메일, 초기화 때 정한 가입 코드를 입력합니다. 이름은 로그인한 계정 메뉴에 표시됩니다. 기존 회원은 이름을 다시 입력할 필요가 없습니다.
2. 한 번 표시되는 비밀번호를 보관합니다. 가입한 브라우저는 자동 로그인되며 다른 기기에서는 이메일과 발급 비밀번호를 입력합니다. 기본 설정에서는 이메일을 발송하지 않습니다.
3. 선택한 모델에 비민감 질문을 보내고 답변을 한글 문서로 열어 저장·재열기를 확인합니다. 실제 모델 호출에는 비용이 발생합니다.

### 웹 검색 설정

GPT-6 Luna는 대화 도중 필요하면 웹을 검색합니다. 폐쇄망에서는 서버에 `GALPI_WEB_SEARCH_URL`과 필요 시 `GALPI_WEB_SEARCH_TOKEN`을 설정하면 두 모델이 설정된 API로 웹을 검색합니다. [요청·응답 형식과 사용 범위](galpi/README.md#폐쇄망-웹-검색-연결)

### 계정별 선택 모델

Inkling 2 Small은 OpenRouter의 Cloudflare 경로로 선택적으로 연계합니다. 서버에서 `GALPI_INKLING_ACCOUNTS`에 사용을 허용할 계정의 이메일을 쉼표로 구분해 설정하고 `OPENROUTER_API_KEY` 또는 `GALPI_INKLING_KEY_FILE`로 기존 공급자 키를 지정합니다. 허용 계정에서만 모델이 표시되며, 서버도 매 요청에서 선택 권한을 검사합니다. 허용 목록이 비어 있거나 키가 없으면 모델은 등록되지 않습니다. 이메일 및 키는 서버의 비공개 설정에서 관리합니다. 기존 Solar·Luna 계정의 자료는 같은 계정에서 허용된 모델의 기존 자료 사용 설정을 따릅니다.

### 의미 검색 설정

[Nemotron 가중치](https://huggingface.co/nvidia/Nemotron-3-Embed-1B-BF16/tree/0cdc5d16d358570653f9cbc2cff1f15cdf47cbdb)를 해당 리비전으로 준비합니다. [검증 목록](galpi/core/nemotron.json)의 파일과 하위 경로가 일치해야 합니다. CPU 환경에서 다음을 추가 설정한 후 앱을 시작합니다.

```bash
python -m pip install torch==2.11.0 --index-url https://download.pytorch.org/whl/cpu
python -m pip install transformers==5.8.0
export ASTRA_NEMOTRON_DIR="$HOME/models/nemotron-3-embed-1b-bf16"
export CHATNEXT_EMBED_DEVICE=cpu
unset CHATNEXT_EMBEDDING
```

`ASTRA_NEMOTRON_DIR`는 기존 서버 설정과 호환되는 환경 변수 이름입니다.

## 폐쇄망 기관 로그인 연동

기본값은 기존 회원가입과 비밀번호 로그인입니다. 기관 전용 모드는 기관 인증을 완료한 이용자를 기존 갈피 계정에 연결합니다. 실제 인증 서버 규격에 맞춘 로그인 처리와 세션 검증은 기관 측 연동 모듈에서 구현해야 합니다. 이 설정만으로 GPKI·OIDC·SAML 인증이 수행되지는 않습니다.

1. 이관할 업무 DB와 파일을 백업하고, 관리자가 기존 계정의 `galpi_accounts.workspace`와 기관의 변경되지 않는 개인 식별자를 대조합니다. workspace는 계정 내부 ID입니다. 화면에서 만드는 섹션·업무공간 이름과 구분합니다. 이메일·이름을 이용한 자동 연결과 자동 가입은 지원하지 않습니다.
2. 아래와 같은 JSON을 저장소와 웹 공개 경로 밖에 두고 서비스 계정만 읽도록 설정합니다. 실제 연결 정보는 Git에 넣지 않습니다. 연결은 일대일이며 중복·미등록 계정은 시작 단계에서 거부됩니다.

```json
{
  "issuer": "https://login.example.org",
  "links": [
    {"subject": "example-member-01", "workspace": "0123456789abcdef0123456789abcdef"}
  ]
}
```

3. 기관 인증 모듈이 기존 앱을 감싸도록 구성합니다. 요청별 인증을 검증한 뒤 ASGI 요청 범위의 사본에 아래 객체를 넣습니다. 브라우저가 보낸 사용자명·헤더·JSON을 신뢰하지 않습니다. 로그인 세션 ID는 인증 때마다 달라지는 불투명한 식별자를 사용하며 비밀번호나 원본 토큰을 넣지 않습니다.

```python
from galpi.institution import VerifiedIdentity

# 기관 인증 모듈이 검증을 마친 요청에만 설정
scope = dict(scope)
scope["galpi.verified_identity"] = VerifiedIdentity(
    issuer=verified.issuer,
    subject=verified.subject,
    session_id=verified.session_id,
    expires_at=verified.expires_at,  # Unix 초, 정수
)
await app(scope, receive, send)
```

4. 이관본에서만 아래 설정으로 기관 인증 모듈을 포함한 앱을 시작합니다. 연결표를 수정하면 재시작합니다.

```bash
export GALPI_AUTH_MODE=institution
export GALPI_INSTITUTION_LINKS=/etc/galpi/institution-links.json
```

기관 포털 로그인 후 **기관 계정으로 계속**을 누르면 기존 갈피 세션과 같은 방식으로 쿠키가 발급됩니다. 기관 세션 잔여 시간과 8시간 중 짧은 시간을 적용합니다. 기관 전용 모드에서는 기존 회원가입·비밀번호 로그인·복구 API를 차단합니다. 기관 세션이 달라지거나 인증 확인이 없으면 기존 쿠키로 업무자료를 열 수 없습니다. 갈피 로그아웃은 해당 갈피 세션만 종료합니다. 기관 통합 로그아웃과 퇴직·전보 시 권한 회수는 기관 인증 모듈과 연계해야 합니다.

실제 전환 전에는 승인된 계정 두 개로 본인 대화·첨부·기억·섹션 복원, 다른 계정 차단, 기관 로그아웃과 만료를 확인하세요. 기존 모드로 되돌릴 때는 두 환경 변수를 모두 해제하고 기존 앱으로 재시작합니다. 이전 로그인 세션이 아직 유효할 수 있으므로 이관 때는 기존 세션을 정리하세요. 모델·메일·온편집·보관 대화 접근 코드는 별도 설정입니다.

## 검증

깨끗한 Git 복제본에서 GNU Make와 Gitleaks 8.30.1을 준비합니다. 검사 도구 버전과 설치 절차는 [GitHub Actions](.github/workflows/verify.yml)에 있습니다.

```bash
make install
.venv/bin/python -m playwright install-deps chromium
make verify
```

개별 검사는 `make build`, `make lint`, `make typecheck`, `make test`, `make test-e2e`, `make security`, `make sbom`으로 실행합니다. 웹 빌드를 먼저 준비하세요. 회귀검사는 임시 저장소와 모의 공급자를 사용합니다. 운영 데이터와 API 키가 필요 없습니다. 공개 HWP 표본을 설치하지 않은 환경에는 건너뛰는 테스트가 있습니다. 검사 결과는 `output/qa/`에 기록됩니다.

파일 파싱과 검색은 `.venv/bin/python -m pytest tests/backend`, 대화 실행은 `.venv/bin/python -m pytest tests/core`, 가입·개인화·온편집 연계는 `.venv/bin/python -m pytest tests/galpi`로 따로 검사할 수 있습니다.

| 증상 | 확인할 내용 |
| --- | --- |
| 화면이 비거나 JS 요청이 404 | 빌드의 `--base /work/`, 실행 위치와 `dist/index.html` |
| HTTP 403 또는 로그인 실패 | 두 HTTPS Origin, 프록시 Host와 전달 프로토콜, 가입 코드 |
| 온편집을 열 수 없음 | `dist/onedit.json`과 같은 버전의 SDK·런타임 및 편집기 호스트 TLS |
| 의미 검색 초기화 실패 | 가중치 경로·리비전 또는 `CHATNEXT_EMBEDDING=lexical` |
| 공급자가 요청을 거부 | 모델 ID와 사용 권한, 서버의 키, 사용량 장부 및 계정 상태 |

업데이트 전에 사용자 저장소를 백업합니다. 이전 코드, 웹 빌드, 해당 온편집 세트도 함께 보관합니다.

### 오프라인 설치 묶음

인터넷 연결이 있는 동일한 플랫폼의 깨끗한 복제본에서 `make install` 후 `make offline`을 실행합니다. `output/galpi-offline.tar.gz`와 출력된 SHA-256을 함께 확인하고 대상 서버에서 다음 절차를 따르세요.

```bash
tar xzf galpi-offline.tar.gz
cd galpi
sha256sum --quiet -c SHA256SUMS
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --no-index --find-links wheels -r requirements.lock
python -m pip check
python scripts/stage_onedit.py --offline --version 1.7.0
```

빌드된 웹과 온편집 세트가 포함됩니다. 신규 설치라면 위 저장소 초기화와 서빙 단계로 이어가세요. OS 패키지, Node 런타임, 모델 가중치와 공급자 연결은 별도 준비가 필요합니다. 이 묶음만으로 외부 API 모델이 오프라인에서 실행되지는 않습니다.
