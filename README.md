# 갈피 · Galpi 1.9.2

갈피는 대화 중 업무자료를 찾고, 답변을 한글 문서로 열어 수정할 수 있는 개인 업무용 AI 채팅 서비스입니다. 계정으로 로그인하면 기기나 모델을 바꿔도 대화와 자료, 개인 설정을 이어 쓸 수 있습니다.

- **대화와 검색**　Solar Mini 4.5와 GPT-6 Luna를 같은 대화에서 전환합니다. 첨부 문서와 이전 대화를 검색하고 인용한 원문으로 돌아갈 수 있습니다.
- **문서 작업**　기획보고서 등 작성 스킬을 선택하거나 모델이 필요할 때 조회합니다. 온편집에서 현재 선택 영역의 수정안을 확인하고 승인한 뒤 HWPX로 저장합니다.
- **개인화**　자동 기억을 켜면 직접 알려 준 선호와 결정에 더해 매일 한국 시간 새벽 3시에 새 대화의 반복 요청을 정리합니다. 근거 확인·수정·삭제를 지원합니다. 정리에도 모델 사용료가 발생할 수 있습니다.

[신규 설치](#신규-설치) · [서빙](#서빙) · [검증](#검증) · [기능과 설정](galpi/README.md) · [온편집 연동](galpi/onedit/README.md)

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
npm ci
GALPI_ONEDIT_VERSION=1.7.0 npm run build -- --base /work/
```

빌드 과정에서 [온편집 1.7.0](https://github.com/wavelen-jw/onedit/releases/tag/v1.7.0)의 SDK와 편집기 런타임을 받아 지문을 검증합니다. 서버에는 `dist/`와 같은 버전의 `.onedit/releases/1.7.0/`이 모두 필요합니다. 프런트엔드 자산 주소는 `/work/`를 사용합니다. 같은 버전을 다시 빌드할 때는 이미 내려받은 세트로 다음과 같이 실행할 수 있습니다.

```bash
GALPI_ONEDIT_VERSION=1.7.0 GALPI_ONEDIT_OFFLINE=1 npm run build -- --base /work/
```

### 첫 실행에만 저장소 초기화

```bash
export GALPI_HOME="$HOME/.local/share/galpi"
python -m galpi.standalone
```

처음에만 새 회원가입 코드를 직접 입력합니다. 입력값은 화면에 표시되지 않습니다. 사용자에게 전달할 코드는 따로 보관하세요. 서버에는 검증값과 서명 키가 저장됩니다. 초기화 대상은 저장소 바깥의 **아직 존재하지 않는 디렉터리**여야 합니다. 기존 경로를 덮어쓰지 않습니다.

신규 설치에는 빈 평가 자료 목록이 들어갑니다. 운영 DB, 기존 계정, 첨부, 비공개 평가 원문, 모델 가중치, API 키는 Git에 포함하지 않습니다. 기존 운영 환경을 새로 초기화하지 마세요.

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

1. 회원가입 화면에서 이메일과 초기화 때 정한 가입 코드를 입력합니다.
2. 한 번 표시되는 비밀번호를 보관합니다. 가입한 브라우저는 자동 로그인되며 다른 기기에서는 이메일과 발급 비밀번호를 입력합니다.
3. 개인화에서 일회용 복구 코드를 발급해 보관합니다. 기본 설정에서는 이메일을 발송하지 않습니다.
4. 선택한 모델에 비민감 질문을 보내고 답변을 한글 문서로 열어 저장·재열기를 확인합니다. 실제 모델 호출에는 비용이 발생합니다.

### 의미 검색 선택 설정

[Nemotron 가중치](https://huggingface.co/nvidia/Nemotron-3-Embed-1B-BF16/tree/0cdc5d16d358570653f9cbc2cff1f15cdf47cbdb)를 해당 리비전으로 준비합니다. [검증 목록](astra_agent/nemotron.json)의 파일과 하위 경로가 일치해야 합니다. CPU 환경에서 다음을 추가 설정한 후 앱을 시작합니다.

```bash
python -m pip install torch==2.11.0 --index-url https://download.pytorch.org/whl/cpu
python -m pip install transformers==5.8.0
export ASTRA_NEMOTRON_DIR="$HOME/models/nemotron-3-embed-1b-bf16"
export CHATNEXT_EMBED_DEVICE=cpu
unset CHATNEXT_EMBEDDING
```

## 검증

빌드 후 아래 검사는 임시 계정과 격리된 데이터를 사용합니다. 공급자 API 키와 운영 DB가 필요 없습니다.

```bash
python -m pip check
python -m pytest -q --import-mode=importlib -o "pythonpath=. tests" \
  galpi/tests/test_standalone.py galpi/tests/test_daily.py galpi/tests/test_onedit_release.py
```

| 증상 | 확인할 내용 |
|---|---|
| 화면이 비거나 JS 요청이 404 | 빌드의 `--base /work/`, 실행 위치와 `dist/index.html` |
| HTTP 403 또는 로그인 실패 | 두 HTTPS Origin, 프록시 Host 및 전달 프로토콜, 가입 코드 |
| 온편집이 열리지 않음 | `dist/onedit.json`과 동일한 비공개 런타임, 편집기 호스트 TLS |
| 검색 초기화 실패 | 가중치 경로·리비전 또는 `CHATNEXT_EMBEDDING=lexical` 설정 |
| 모델 요청 거부 | 공급자별 스냅샷 사용 권한, 키, 계정 잔액 및 Solar 사용량 장부 |

업데이트 전에 앱을 멈추고 `GALPI_HOME` 전체를 안전하게 백업하세요. 이전 코드, 빌드 결과와 해당 온편집 세트를 함께 보존하면 이전 버전으로 복귀할 때 사용할 수 있습니다.

### 1.9.2 검사 결과

2026-12-17 Linux x86-64, Python 3.12.3, Node 22.23.1, npm 10.9.8, 온편집 1.7.0에서 검사했습니다. 기준은 1.9.1 커밋 `ddb3c83`입니다. 운영 DB와 실사용자 대화는 사용하지 않았습니다.

| 단계 | 실행 결과 |
|---|---|
| P0 기준본 | 추적 파일 196개를 별도 디렉터리에 복원해 지문 확인. Python 813개 통과, 외부 공개 HWP 표본이 필요한 10개 생략 |
| P1 정적 검사 | Ruff 설정 규칙, ESLint, TypeScript 엄격 검사 통과. Pyright basic 진단 504건에서 424건으로 감소. 아래 잔여 항목 참조 |
| P2 동적 검사 | 공개 HWP 표본을 연결하고 신규 테스트 5개를 포함해 Python **828개 통과**, 생략 0개. 제품 모듈 구문 커버리지 9,980/11,016줄(90.60%). Node 문서 검사 4개 파일 통과 |
| P3 구조 정리 | 계정 이메일 검증·발송은 `galpi/account_mail.py`, 채팅 데이터 타입은 `web/chatTypes.ts`로 분리. 메일 발송 기본값과 모델 호출 흐름 유지. 앱의 Python import 목록과 미사용 코드 후보 검사 |
| P4 배포 준비 | Python 잠금 패키지 58개를 로컬 휠로 설치하고 pip check 통과. CycloneDX 구성요소는 검사 환경 Python 60개, 설치된 npm 210개, 온편집 런타임 150개. 각 목록의 라이선스 필드 확인 |
| P5 자동화 | GitHub Actions에서 main 푸시와 PR마다 빌드, 정적 검사, 의존성 감사, 회귀 및 Chromium 검사 실행. 배포 단계 없음 |

**수정한 문제**　브라우저에서 입력하면 잘리거나 달라지는 가입 코드를 처음부터 저장하지 않도록 했습니다. 앞뒤 공백·줄바꿈을 거부하고 브라우저와 동일한 UTF-16 길이 기준을 적용합니다. 기존 코드와 계정은 유지합니다. 문서 XML 파싱에는 기존 크기·깊이 검사와 함께 defusedxml의 DTD 차단을 적용했습니다. 온편집 오류를 안내 메시지로 바꿀 때 내부 오류 원인을 보존합니다. npm 패키지 버전 누락으로 SBOM 생성이 실패하던 문제도 수정했습니다. GitHub에서 주간보고 취합 검사가 시스템 기본 경로에 없는 Node를 찾지 못해, 검사 시작 때 확인한 실행 파일의 절대경로를 사용하도록 수정했습니다.

**브라우저 검사**　실제 Chromium과 온편집 SDK·WASM에서 회원가입·자동 로그인, GPT-6 Luna 답변 열기, 문장 선택 후 Solar Mini 전환, 미리보기·승인·저장·재열기, 비수정 문단 유지, 별도 모바일 화면 로그인과 자동 기억 끄기를 확인했습니다. Playwright가 브라우저 요청을 임시 ASGI 앱으로 연결하며 모델 응답은 모의입니다. 취소·분기·권한 격리·인용·자료 검색·기억 삭제·일일 정리는 Python 회귀 범위입니다. 실모델 품질, SMTP 발송, 실제 기기와 운영 프록시는 이번 검사 범위에서 제외했습니다.

**정적 검사 해석**

- Pyright 진단이 남아 있습니다. 동적 도구·저장소의 타입 추론, 선택적 의존성, Optional 접근 등이 포함됩니다. CI는 `ci/typing-baseline.json`과 비교해 파일·규칙별 건수 증가를 차단합니다. 같은 분류에서 한 건이 없어지고 다른 한 건이 생기면 놓칠 수 있습니다. 전체 진단은 `output/qa/pyright.json`에서 확인하세요.
- Ruff는 E9·F 규칙을 적용합니다. 테스트 모듈은 이름으로 불러오는 pytest fixture 때문에 F401·F811을 제외합니다. Vulture는 제품 코드에서 신뢰도 90% 이상을 검사합니다.
- 로컬 Semgrep 규칙 3개로 96개 파일을 검사해 탐지 0건. Bandit은 높음 0건, 중간 21건, 낮음 15건입니다. 중간 항목은 SQL 조합 17건, 로컬 모델 로딩 3건, 해시 검증된 선택형 임베딩 코드 실행 1건입니다. CI는 Bandit 실행 오류와 높음 등급을 차단합니다. 나머지는 검토 대상으로 남깁니다.
- Gitleaks가 표시한 토크나이저 해시 5건은 지정된 세 파일의 해당 키와 SHA-256 형식만 예외 처리했습니다. pip-audit과 npm audit에서는 검사 시점의 잠금 의존성에 알려진 취약점이 보고되지 않았습니다. 선택형 GPU 환경과 별도 검사 도구 환경은 이 집계에서 제외됩니다.

### 검사 재실행

깨끗한 Git 복제본에서 GNU Make와 Gitleaks 8.30.1을 준비하세요. Linux용 도구 설치와 지문 확인은 [.github/workflows/verify.yml](.github/workflows/verify.yml)에 있습니다.

```bash
make install
.venv/bin/python -m playwright install-deps chromium
make verify
```

개별 실행은 `make build`, `make lint`, `make typecheck`, `make test`, `make test-e2e`, `make security`, `make sbom`을 사용합니다. 빌드가 먼저 필요합니다. 설치와 공개 의존성 감사에 인터넷 연결이 필요합니다. Gitleaks는 Git 커밋 이력을 검사합니다. 결과는 `output/qa/`에 저장합니다. 공개 HWP 표본은 Git에 포함하지 않습니다. `tests/test_hangul_attachments.py`의 HWP_FIXTURES 경로에 표본이 없으면 10개를 건너뜁니다.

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
