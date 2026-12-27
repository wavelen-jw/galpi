# 갈피 설치와 운영

[사용법으로 돌아가기](../README.md) · [신규 설치](#신규-설치) · [서빙](#서빙) · [기관 로그인](#폐쇄망-기관-로그인-연동) · [공동편집](../galpi/SHARING.md#선택형-온편집-연결) · [업무자료 보존·백업·이관](STORAGE.md) · [검증](#검증) · [오프라인 설치](#오프라인-설치-묶음)

빌드부터 실행까지 아래 명령은 저장소 최상위 폴더에서 실행합니다. 개인 편집에는 갈피 앱과 온편집 런타임이 필요합니다. 실시간 공동편집을 사용하려면 아래 2.0.32 키트로 개인 편집과 공동편집을 함께 설치하세요.

## 저장소 구조

| 경로 | 역할 |
| --- | --- |
| `galpi/` | 회원 웹, 업무 검색·개인화, 작성 스킬, 온편집 연동 |
| `galpi/core/` | 대화 실행기, 모델 입력 구성, Solar 연결, Nemotron 색인 |
| `galpi/backend/` | 공통 문서 파서, PostgreSQL 저장소, 내부 API, 검색과 모델 프로토콜 |
| `tests/backend/`, `tests/core/`, `tests/galpi/` | 백엔드, 대화 실행기, 제품 기능의 Python 회귀검사 |
| `web/` | 갈피 채팅과 편집 패널 |
| `public/` | 기술 안내와 모델 종합평가 페이지 |
| `scripts/`, `ci/` | 빌드, 정적 검사, 브라우저 회귀와 배포 묶음 |

이 저장소는 온편집 SDK와 연결하는 코드를 포함합니다. 편집기 원본은 [온편집 저장소](https://github.com/wavelen-jw/onedit)에 있습니다. 사용자 DB, 원본 파일, API 키, 모델 가중치와 내려받은 SDK·런타임은 Git에서 제외합니다.

기존 평가 열람 환경은 보관된 서버 사본에서 예전 `chatnext/` 경로를 읽습니다. 신규 설치는 `galpi/backend/`에 포함된 열람 기능으로 시작합니다.

## 신규 설치

Linux, Python 3.12, PostgreSQL 16, Node.js 22, npm 10 기준입니다. PDF 텍스트 추출에는 `pdftotext`와 `prlimit`이 필요합니다. 스캔 PDF 변환에는 `pdftoppm`이 필요합니다. 한국어 PaddleOCR과 표 검출기는 [OCR 설치 안내](OCR.md)에 따라 별도로 준비하세요. 주간업무보고 취합에는 실행 시에도 Node.js가 필요합니다. 아래 명령은 Bash에서 저장소 루트를 기준으로 실행합니다.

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
GALPI_ONEDIT_VERSION=2.0.2 npm run build -- --base /work/
```

빌드는 [온편집 2.0.2 릴리스](https://github.com/wavelen-jw/onedit/releases/tag/v2.0.2)의 SDK와 편집기 런타임을 다운로드하고 지문을 확인합니다. 서빙에는 빌드 결과 `dist/`와 같은 릴리스의 `.onedit/releases/2.0.2/`이 필요합니다. 이미 준비된 세트로 오프라인 빌드를 할 수 있습니다.

폐쇄망에서는 같은 릴리스의 SDK, 편집기 런타임과 `SHA256SUMS`를 한 폴더로 옮겨 `python scripts/stage_onedit.py --version 2.0.2 /path/to/assets`로 준비합니다. 위 2.0.2 예시는 개인 편집 전용입니다. 실시간 공동편집에는 Node.js 22.23.1과 [2.0.32 공동편집 서버 및 전환 절차](../galpi/SHARING.md#선택형-온편집-연결)가 필요합니다.

```bash
GALPI_ONEDIT_VERSION=2.0.2 GALPI_ONEDIT_OFFLINE=1 npm run build -- --base /work/
```

### 선택 사항 · 온편집 공동편집과 검토 메모 시험

[온편집 2.0.32 키트 준비](../galpi/SHARING.md#공동편집-키트-준비)에 따라 SDK, 임베드 런타임과 공동 서버를 함께 확인합니다. 기존 기간제 공동편집을 사용했다면 먼저 [기존 서비스 전환 순서](../galpi/SHARING.md#기존-서비스-전환-순서)를 읽고 저장·종료와 데이터베이스 전환을 완료하세요. 이전 SDK나 런타임을 따로 지정할 수 없습니다.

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

### 회원·게스트 데이터베이스 준비

기존 PostgreSQL에서 문서 메모 기능이 포함된 개발본으로 갱신할 때는 백업 후 스키마 소유자 계정으로 대상 갈피 스키마를 확인하고 `search_path`를 해당 스키마로 지정합니다. 새 버전 기동 전에 [메모 이력 추가 SQL](../scripts/galpi_memo_upgrade.sql)을 한 번 실행합니다. 새로 초기화하는 경우 이미 포함되어 있습니다.

개인 스킬 기능을 처음 도입하는 기존 PostgreSQL 설치에서는 백업 후 갈피 스키마 소유자로 대상 `search_path`를 확인하고, 새 웹 프로세스를 시작하기 전에 [개인 스킬 추가 SQL](../scripts/galpi_personal_skills_upgrade.sql)을 한 번 실행합니다. 별도 웹 계정을 사용한다면 아래 3단계에 따라 새 테이블·뷰와 시퀀스 권한도 설정하세요. 신규 PostgreSQL 설치에는 자동으로 포함됩니다.

기존 PostgreSQL은 웹과 색인 작업자를 갱신하기 전에 백업하고 개인 스킬 테이블이 있는지 확인하세요. 스키마 소유자로 `search_path`를 대상 갈피 스키마와 `pg_temp` 순으로 지정하고 같은 연결에서 [첨부 구간 색인 SQL](../scripts/galpi_skill_vectors_upgrade.sql)을 실행하세요. **이전에 스킬 구간 색인을 설치한 경우에도 이번 SQL을 다시 실행하세요.** 일반 첨부 검색과 스킬 검색이 구간 벡터를 함께 쓸 수 있도록 `galpi_block_windows`에 원문 위치와 구간 해시를 기록합니다. 원문이나 벡터를 이 테이블에 복사하지 않습니다.

다시 실행해도 저장된 위치, 벡터와 기존 권한은 유지됩니다. 별도 실행 계정에는 아래 3단계처럼 새 테이블과 시퀀스 권한도 부여하세요. 신규 설치는 자동으로 준비됩니다. 자료를 재업로드할 필요는 없습니다. 원본의 전송 동의를 철회하거나 원본을 삭제하면 해당 원본의 구간 위치와 벡터가 정리됩니다. [구간 재사용 방식과 실측](SKILL-SHARED-INDEX.md)

회원 웹과 색인 작업자, 게스트 대화, 모델 사용량 통계는 PostgreSQL이 필요합니다. 기존 자료의 복원은 [PostgreSQL 백업과 복원](STORAGE.md#postgresql-정기-백업과-복원)을 따르세요. 이전 파일 기반 DB를 읽거나 변환하는 기능은 제공하지 않습니다. 기존 폴더나 백업을 지우지 마세요. 새 설치 명령은 기존 경로를 덮어쓰지 않습니다.

**기존 회원 DB의 모델 사용량 집계 도입**. 먼저 백업하고 진행 중인 답변과 자동 정리 작업을 마친 뒤 모든 웹 인스턴스를 중지합니다. 기관별 매핑을 사용할 경우 [기관과 요금 설정](OPERATIONS-LOG.md#기관과-요금-설정)을 먼저 준비하세요. 기존 설치와 같은 DB 연결 및 설정으로 스키마 소유자가 다음 명령을 실행합니다. 경로가 다르면 기존 회원 저장소 경로를 지정하세요.

```sh
python -m galpi.model_usage --upgrade "$GALPI_HOME/work"
```

이 명령은 저장소 표식을 확인하고 월별 통계 테이블 생성과 보존된 회원 대화의 모델 호출 집계를 한 트랜잭션으로 처리합니다. 테이블이 이미 있으면 재집계하지 않습니다. 웹 계정이 별도라면 `galpi_model_usage`에 SELECT, INSERT, UPDATE 권한을 부여하고 새 버전으로 시작하세요. 새 설치에는 테이블이 포함됩니다. 이전 Solar 원장과 미정산 예약은 보존하며 운영 웹에서 읽거나 쓰지 않습니다.

기존 회원 DB는 새 웹 버전을 시작하기 전에 [API·MCP 커넥터 설치와 보관](CONNECTORS.md#설치와-보관)에 따라 회원 스키마를 갱신하세요. 새 설치에는 기본으로 포함됩니다.

기존 게스트 기록이 있으면 새 저장소로 자동 전환하지 않습니다. 예전 파일을 보존하고 이관 또는 별도 보관 여부를 먼저 결정하세요.

1. PostgreSQL에 갈피 전용 DB를 만들고 해당 DB에서 관리자가 `CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public;`을 실행합니다. 선택 기능인 벡터 후보 검색에는 pgvector도 필요합니다.
2. libpq 서비스 파일이나 `PGHOST`, `PGDATABASE`, `PGUSER`로 전용 DB에 접속합니다. 비밀번호가 필요하면 접근을 제한한 패스워드 파일을 사용합니다. 스키마 생성 권한이 있는 계정으로 한 번만 실행하세요.

```bash
umask 077
python -m galpi.pg_primary "$GALPI_HOME/work" --initialize galpi_work01
python -m galpi.pg_primary "$GALPI_HOME/preview" --initialize galpi_guest01
```

3. 별도 웹 계정을 사용한다면 DB 연결과 임시 테이블 생성 권한을 확인하고 아래 예시의 역할명을 실제 계정으로 바꿔 적용합니다. 웹과 색인 작업자 모두 같은 DB와 파일 경로를 사용해야 합니다. 회원용과 게스트용은 서로 다른 경로와 스키마를 지정하고 각각 백업하세요.

```sql
GRANT USAGE ON SCHEMA galpi_work01, galpi_guest01 TO galpi_web;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA galpi_work01, galpi_guest01 TO galpi_web;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA galpi_work01, galpi_guest01 TO galpi_web;
REVOKE INSERT, UPDATE, DELETE ON galpi_work01._galpi_primary, galpi_guest01._galpi_primary FROM galpi_web;
```

4. 웹과 작업자 실행 환경에 같은 접속 설정을 유지하세요. `GALPI_WORK_DB`를 지정한다면 값은 `postgres`입니다. 표식 파일이 없거나 DB와 일치하지 않으면 시작이 중단됩니다. 관리자용 [모델 사용량과 예상 비용](OPERATIONS-LOG.md#모델-사용량과-예상-비용)은 회원 DB의 월별 합계를 사용합니다.

## 서빙

[신규 설치용 진입점](../galpi/standalone.py)이 기존 갈피 웹 앱에 두 모델을 연결합니다. 외부 모델 사용 권한이 있는 계정이 필요합니다. 대화·자료 중 전송이 허용된 부분은 공급자 API로 전달됩니다. 실제 업무자료를 사용하기 전에 전송 범위를 확인하세요.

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
| `GALPI_HOME` | 가입 코드 검증값, 회원·게스트 저장소 표식 및 파일. 서비스 실행 계정만 접근 가능하도록 권한 0700 유지 |
| `CHATNEXT_EMBEDDING` | 위 예시는 가중치 없이 키워드 검색으로 시작. 의미 검색은 아래 별도 설정 필요 |

키를 명령행 인자나 프런트엔드 환경변수에 넣지 마세요. 상시 운영 시에는 서버의 비밀 관리 기능으로 주입하세요. 운영 웹의 Solar 호출에는 갈피의 별도 누적 예산 제한이 없습니다. 공급자 계정의 사용 한도와 결제 설정은 그대로 적용됩니다.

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

GPT-6 Luna는 대화 도중 필요하면 웹을 검색합니다. 폐쇄망에서는 서버에 `GALPI_WEB_SEARCH_URL`과 필요 시 `GALPI_WEB_SEARCH_TOKEN`을 설정하면 두 모델이 설정된 API로 웹을 검색합니다. [요청·응답 형식과 사용 범위](../galpi/README.md#폐쇄망-웹-검색-연결)

### 계정별 선택 모델

Inkling 2 Small은 OpenRouter의 PrimeIntellect 경로(`primeintellect/fp4`)로 선택적으로 연계합니다. 서버에서 `GALPI_INKLING_ACCOUNTS`에 사용을 허용할 계정의 이메일을 쉼표로 구분해 설정하고 `OPENROUTER_API_KEY` 또는 `GALPI_INKLING_KEY_FILE`로 기존 공급자 키를 지정합니다. 허용 계정에서만 모델이 표시되며, 서버도 매 요청에서 선택 권한을 검사합니다. 허용 목록이 비어 있거나 키가 없으면 모델은 등록되지 않습니다. 이메일 및 키는 서버의 비공개 설정에서 관리합니다. 기존 Solar·Luna 계정의 자료는 같은 계정에서 허용된 모델의 기존 자료 사용 설정을 따릅니다.

### 의미 검색 설정

[Nemotron 가중치](https://huggingface.co/nvidia/Nemotron-3-Embed-1B-BF16/tree/0cdc5d16d358570653f9cbc2cff1f15cdf47cbdb)를 해당 리비전으로 준비합니다. [검증 목록](../galpi/core/nemotron.json)의 파일과 하위 경로가 일치해야 합니다. CPU 환경에서 다음을 추가 설정한 후 앱을 시작합니다.

```bash
python -m pip install torch==2.11.0 --index-url https://download.pytorch.org/whl/cpu
python -m pip install transformers==5.8.0
export ASTRA_NEMOTRON_DIR="$HOME/models/nemotron-3-embed-1b-bf16"
export CHATNEXT_EMBED_DEVICE=cpu
unset CHATNEXT_EMBEDDING
```

`ASTRA_NEMOTRON_DIR`는 기존 서버 설정과 호환되는 환경 변수 이름입니다.

### 첨부 직후의 검색과 색인

파일을 저장할 때 본문과 키워드 색인을 함께 등록합니다. 현재 첨부의 원문, 목차, 표와 미열람 구간은 의미 색인이 끝나기 전에도 조회할 수 있습니다. 추출되지 않은 그림·개체 등은 별도로 확인해야 합니다. 전체 검토 요청에서도 실제로 모델에 전달된 구간만 읽은 것으로 집계합니다.

갈피는 시작할 때 로컬 모델을 백그라운드에서 불러옵니다. 저장소별 작업자 한 개가 질문 검색에 먼저 양보하고, 현재 참조한 파일의 첫 묶음, 새 업로드, 최근 대화·확정 기억, 재시작 때 발견한 미완료 구간 순으로 처리합니다. 같은 순위에서는 계정과 문서를 순환합니다. 작업 중단 후에는 기존 원문과 저장된 구간을 기준으로 이어갑니다.

| 설정 | 기본 동작 |
|---|---|
| `GALPI_INDEX_CPUS` | Linux에서 작업자에 허용할 논리 CPU 번호 목록입니다. 예를 들어 `2,3`을 지정합니다. 생략하면 허용된 4개 중 2개, 16개 중 4개를 사용합니다. 웹 전체의 CPU를 예약하거나 다른 프로세스를 제한하지 않습니다. |
| `GALPI_INDEX_BATCH` | 한 번의 추론에 넣을 최대 입력 수입니다. CPU는 기본 2개이며 작업자에 4코어 이상 배정하고 부하가 낮으면 파일 처리에 4개까지 사용합니다. CUDA는 기본 8개입니다. 직접 지정한 값과 `CHATNEXT_EMBED_BATCH` 상한을 넘지 않습니다. |
| `CHATNEXT_EMBED_DEVICE` | CPU 서버는 `cpu`를 명시합니다. GPU 전환 전에는 아래 호환성 검사를 진행합니다. |

기존 저장소를 처음 열 때 `blocks`에 본문 지문과 표 등 표시용 본문과 다른 경우의 입력값을 추가합니다. 이전 버전은 필요할 때 원본 해시와 추출 위치를 확인합니다. 같은 소유자에게 허용된 파일에서 모델 규격·원문·파일명이 일치할 때 두 벡터를 모두 재사용하고, 파일명이 바뀌면 본문 벡터만 재사용합니다. 원본 삭제 시 별도 재사용 저장소가 남지 않습니다. 기존 자료를 이관하기 전에는 DB와 원본을 함께 백업하세요.

인증된 `/api/embedding-index`에서 본인의 완료·남은 구간 수를 확인합니다. `warming`은 모델 준비 중이며 `embedding_worker_unavailable`은 작업자 초기화 실패입니다. 실패 시 CPU 번호, 가중치와 실행 환경을 점검하고 재시작하세요. 웹 프로세스를 늘리면 모델과 작업자가 중복될 수 있어 저장소당 한 프로세스를 권장합니다.

**GPU 전환 전 검사**는 CUDA와 BF16을 지원하는 대상 장비의 별도 프로세스에서 `python -m scripts.check_embedding_device`로 실행합니다. 로컬 합성 문구로 CPU·GPU의 질문과 두 본문 표현을 대조합니다. 종료 코드 0은 최소 코사인 유사도 0.995 이상 및 1위 일치, 1은 불일치, 2는 장치 미지원입니다. 이 검사는 운영 데이터를 수정하지 않습니다. 통과 후 대표 업무 원문 검색 결과도 검증하고 기존 벡터를 유지한 채 `CHATNEXT_EMBED_DEVICE=cuda`로 전환하세요. 호환성이 확인되지 않으면 CPU 설정을 유지하세요. 이 절차는 운영자 확인 사항이며 `auto`는 GPU가 있으면 자동 선택합니다.

### 별도 GPU 서버의 Nemotron API로 전환

현재 장비에서 추론하는 `cpu`·`cuda`와 기관 내부 서버를 사용하는 `api` 중에서 관리자가 선택합니다. `auto`는 로컬 장치만 선택합니다. URL을 지정해도 장치 설정이 `api`일 때만 전송합니다.

1. **전송 범위를 먼저 확인합니다.** 스킬을 비롯해 갈피에서 같은 임베딩 모델을 쓰는 모든 검색과 색인이 이 경로를 사용합니다. 질문, 스킬 이름과 설명, 색인 대상 파일명·본문, 권한이 있는 대화·확정 기억의 텍스트가 서버로 전달될 수 있습니다. 같은 기관의 승인된 처리 환경에서만 사용합니다. 접근을 갈피 서버로 제한하고 요청 본문·인증 헤더 기록을 끄세요. 인터넷에 공개하지 마세요.
2. **추론 서버를 분리합니다.** 이 저장소의 서버 의존성, GPU에 맞는 CUDA용 PyTorch와 기존 Transformers·모델을 준비합니다. BF16을 지원하는 장비에서 먼저 위의 CPU·CUDA 호환성 검사를 실행합니다. 양쪽 호스트에 동일한 임의의 긴 Bearer 토큰을 소유자만 읽을 수 있는 절대 경로의 파일로 준비합니다. 예시에서는 같은 호스트의 기관 HTTPS 프록시 뒤에서 하나의 프로세스를 실행합니다.

```sh
# 추론 서버
unset CHATNEXT_EMBEDDING
export ASTRA_NEMOTRON_DIR="$HOME/models/nemotron-3-embed-1b-bf16"
export CHATNEXT_EMBED_DEVICE=cuda
export GALPI_EMBED_API_TOKEN_FILE=/run/secrets/galpi-embedding
python -m uvicorn galpi.embedding_service:create_app --factory --host 127.0.0.1 --port 8041 --no-access-log
```

3. **전환 전 CPU 기준과 비교합니다.** 아래 명령은 로컬 CPU 모델을 실행할 수 있는 별도 검증 환경에서 합성 문구만 사용합니다. 사설 인증기관을 사용하는 경우 `GALPI_EMBED_API_CA_FILE`에 신뢰할 CA 인증서 경로를 지정합니다.

```sh
unset CHATNEXT_EMBEDDING
export GALPI_EMBED_API_URL=https://embedding.example.org/v1/encode
export GALPI_EMBED_API_TOKEN_FILE=/run/secrets/galpi-embedding
python -m scripts.check_embedding_device --target api
```

4. **검사를 통과한 후 전환합니다.** 기존 색인과 같은 계약, 문장별 최소 코사인 유사도 0.995 이상, 본문·파일명 포함 검색의 1위 일치를 확인합니다. 대표 업무 검색과 지연도 확인합니다. 웹 및 별도 색인 작업자 모두에 위 URL·토큰·필요 시 CA 설정을 적용하고 `CHATNEXT_EMBEDDING=lexical`을 해제한 뒤 `CHATNEXT_EMBED_DEVICE=api`로 재시작합니다. API 전용 클라이언트에는 PyTorch·Transformers·모델 파일이 필요 없습니다. 오류가 발생하면 기존 CPU 환경에서 장치를 `cpu`로 되돌리고 재시작합니다. 호환되지 않는 벡터를 기존 색인에 혼합하지 마세요.

전용 경로는 `POST /v1/encode`입니다. 요청에는 모델과 전처리 규격을 식별하는 `contract`, `role`(query 또는 passage), 접두사 없는 `input` 문자열 배열이 들어갑니다. 서버가 기존 모델로 접두사와 풀링을 적용하고 같은 순서로 `contract`와 `embeddings`를 반환합니다. 규격 불일치, 잘못된 응답 개수·차원·정규화, 비유한 값은 거부합니다. 요청 상한은 512개·32 MiB이며 기본 전송 묶음은 8개입니다. 키워드 검색이 가능한 경로는 장애 시 계속 동작할 수 있으므로 웹과 색인 처리 상태를 모두 점검하세요.

### 채팅 지연 확인

색인 작업자를 따로 실행하는 `GALPI_INDEX_MODE=worker` 구성에서는 웹 프로세스도 질문 검색용 Nemotron을 백그라운드에서 미리 불러옵니다. 웹 시작은 이를 기다리지 않습니다. 준비 중에 의미 검색이 필요한 첫 요청은 기다릴 수 있습니다. 프로세스마다 모델 메모리를 별도로 사용하므로 용량을 확인하세요. `GALPI_QUERY_PRELOAD=0`이면 첫 검색까지 로딩을 미룹니다. 키워드 전용 모드에는 적용되지 않습니다.

갈피는 동일한 검색 입력의 Nemotron 벡터만 웹 프로세스별로 최대 64개, 계산 후 120초 동안 재사용합니다. 계정·업무공간·전송 대상·개인화 세대와 대화 및 기억 이용 설정이 일치해야 합니다. 키에는 검색 입력의 해시를 쓰며 만료한 항목은 다음 조회 때 정리합니다. 같은 요청에서 도구가 같은 검색어를 쓰면 이미 계산한 값을 사용합니다. 문서·대화·검색 순위·답변을 이 캐시에 넣지 않습니다. 접근 가능한 원문과 판본은 매번 새로 확인합니다. 파일을 올린 직후의 색인 작업도 계속 진행합니다.

처리 대상으로 접수된 채팅마다 표준 오류에 `galpi.chat.timing` JSON 한 줄을 남깁니다. 이 로그에는 질문, 답변, 파일명, 기억 내용, 계정·대화 식별자, 공급자의 요청 번호를 넣지 않습니다. `GALPI_CHAT_TIMING=0`이면 이 별도 로그를 끕니다. 보관 기간과 접근 권한은 웹 프로세스의 로그 설정을 따릅니다.

표준 오류를 저장한 파일이나 서비스의 메시지만 출력한 로그를 사용합니다. 다음 명령은 모델별 표본 수와 각 시간의 중앙값 및 95백분위를 밀리초로 집계합니다.

```sh
python scripts/chat_latency.py < web-stderr.log
```

- `firstTextMs`는 서버의 전송 처리 시작부터 첫 답변 본문 이벤트까지입니다. `totalMs`는 결과 저장 후 완료 이벤트까지입니다. 브라우저·네트워크와 앞단 인증 시간은 제외됩니다.
- `admissionMs`는 접수 검사와 대화 등록, `prepMs`는 실행 시작부터 첫 답변 모델 호출 직전까지입니다. `setupMs`와 `contextMs`가 후자에 포함됩니다.
- `contextMs` 안에서 `memoryReadMs`는 기억 조회, `profileMs`는 선호·관련 사실 선별, `vectorMs`는 질문 벡터 준비, `searchMs`는 문서와 대화 검색입니다. `documentsMs`와 `historyMs`는 검색의 세부 항목입니다. 포함 관계가 있는 시간을 다시 더하지 마세요.
- `vectorReused`가 참이면 기존 벡터를 사용했습니다. 새 계산의 편차는 이 항목이 거짓인 요청끼리 비교하세요. `vectorQueueMs`는 색인 작업과 다른 계산을 기다린 시간, `vectorEncodeMs`는 실제 계산 시간으로 필요시 초기 로딩을 포함합니다. `vectorCold`는 대기 시작 시 모델 로딩 미완료 여부입니다. 지원하는 운영체제에서 `vectorMajorFaults`는 계산을 요청한 스레드에서 메모리 페이지를 디스크 등에서 다시 읽은 횟수입니다. 이 값만으로 지연 원인을 단정할 수 없습니다.
- `calls`와 `interruptedCalls`는 답변 모델의 호출과 중단 횟수입니다. `modelFirstTextMs`는 첫 호출에서 텍스트 조각이 도착하기까지, `modelMs`는 여러 호출을 합한 시간입니다. 도구 사용이나 두 단계 작성에서는 첫 호출의 문안이 곧바로 사용자에게 보이지 않을 수 있습니다. `toolsMs`, `postMs`, `commitMs`는 각각 도구, 후처리, 저장에 걸린 시간입니다.
- 마지막 모델 호출에서 `terminalWaitMs`는 마지막 본문 조각부터 공급자의 최종 결과까지, `streamCloseMs`는 그 뒤 스트림과 연결을 정리하는 시간입니다. 두 시간은 `modelMs`에 포함됩니다. 루나는 완료·미완료 정보를 수신한 시점에 연결을 정리합니다. 도구 응답과 본문 마지막 조각만으로 답변 완료를 판정하지 않습니다.
- `search`와 `no_search`는 과거 자료를 사전에 자동 검색한 경로와 나머지 경로입니다. 모델이 나중에 직접 호출한 도구는 여기에 포함되지 않습니다. 연결 종료, 미완료, 본문 이벤트 없음은 분리해 집계합니다. 측정되지 않은 항목은 `null`이며 시간 통계에서 제외합니다.

## Gmail 이메일 인증

인터넷에 연결된 시험 서비스에서 사용합니다. 폐쇄망은 아래 기관 로그인 설정을 사용하세요. Gmail로 수신 주소와 인증번호 또는 초대 안내가 전송됩니다. 업무 문서나 대화는 메일에 넣지 않습니다.

1. 발신 전용 Google 계정에서 2단계 인증을 켜고 [앱 비밀번호](https://support.google.com/accounts/answer/185833?hl=ko)를 발급합니다. 조직 정책에 따라 발급이 제한될 수 있습니다.
2. 서비스 실행 계정만 읽을 수 있는 파일에 앱 비밀번호 한 줄을 저장합니다. 권한은 0600 또는 0400으로 지정합니다. 비밀번호를 채팅·저장소·명령행에 넣지 마세요.
3. 서버에서 `smtp.gmail.com`으로 나가는 TCP 465 연결과 인증서 검증을 확인합니다. 아래는 설정 예시입니다. 관리자 설정은 기존 내부 계정 ID를 유지합니다.

```ini
GALPI_ACCOUNT_DELIVERY=gmail
GALPI_SMTP_USER=sender@gmail.com
GALPI_SMTP_PASSWORD_FILE=/etc/galpi/gmail-app-password
GALPI_OPS_ADMINS=<기존 관리자 workspace ID>
```

4. 기존 회원에게 등록한 이메일 수신 여부와 발급 비밀번호 또는 로그인된 브라우저 보유 여부를 확인합니다. 수신할 수 없는 주소는 전환 전 별도 본인 확인이 필요합니다. 브라우저 쿠키를 지우지 마세요. 데이터베이스와 파일을 백업하고 시험 환경에서 발송과 수신을 확인하세요.
5. 기존 서버를 모두 중지한 후 동일한 설정으로 시작합니다. 이전 세션은 최초 전환 증명용으로만 남습니다. Gmail 모드를 한 번 시작하면 설정을 지워도 기존 비밀번호 방식으로 돌아가지 않습니다. 설정 오류 시 앱 비밀번호 파일과 설정을 복구하고 다시 시작하세요. 구버전과 동시 운영하지 마세요.
6. 기존 관리자가 이메일 인증 후 **계정 → 회원 관리**에서 가입 정책과 모델 권한을 확인합니다. 가입코드 방식이 기본이며, 초대받은 이메일은 24시간 동안 가입코드 없이 인증할 수 있습니다. 초대 전용·허용 도메인·자유 가입에서도 이메일 인증은 필수입니다. 관리자 지정은 서버 설정으로만 관리합니다.

기본 설치의 `screen`과 구형 `smtp`에는 인증번호 로그인이 적용되지 않습니다. Google 계정의 일반 비밀번호를 사용하지 마세요.

운영 검증에 사용하는 기존 합성 시험 계정은 `GALPI_TRIAL_EMAILS`에 최대 두 개까지 지정할 수 있습니다. `GALPI_TRIAL_FROM`과 `GALPI_TRIAL_UNTIL`은 초 단위 Unix 시각으로 지정하며 기간은 최대 7일입니다. 시작 시각을 생략하면 종료 전 24시간에만 허용됩니다. 비밀번호 로그인 세션은 최대 8시간이며 지정한 종료 시각을 넘기지 않습니다. 관리자와 일반 회원은 대상에서 제외됩니다.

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

깨끗한 Git 복제본에서 GNU Make와 Gitleaks 8.30.1을 준비합니다. 검사 도구 버전과 설치 절차는 [GitHub Actions](../.github/workflows/verify.yml)에 있습니다.

```bash
make install
.venv/bin/python -m playwright install-deps chromium
make verify
```

개별 검사는 `make build`, `make lint`, `make typecheck`, `make test`, `make test-e2e`, `make security`, `make sbom`으로 실행합니다. 웹 빌드를 먼저 준비하세요. 회귀검사는 임시 저장소와 모의 공급자를 사용합니다. 운영 데이터와 API 키가 필요 없습니다. 공개 HWP 표본을 설치하지 않은 환경에는 건너뛰는 테스트가 있습니다. 검사 결과는 `output/qa/`에 기록됩니다.

PostgreSQL 16 실행 파일과 pg_trgm, pgvector가 필요합니다. `make test`와 `make test-e2e`는 테스트가 끝나면 폐기하는 PostgreSQL 서버를 직접 준비합니다. 개별 검사는 아래에서 경로를 `tests/backend`, `tests/core`, `tests/galpi` 중 하나로 바꿔 실행하세요.

```bash
bash scripts/isolated_postgres.sh .venv/bin/python -m pytest tests/galpi
```

**개발·평가 전용 Solar 예산**. 기존에 집행한 예산은 원래의 영속 원장과 한도를 이어서 사용합니다. 새 평가 예산을 준비할 때만 위 초기화 절차로 별도 PostgreSQL 저장소를 만든 뒤 해당 스키마로 `search_path`를 지정하고 [평가 원장 SQL](../scripts/galpi_solar_budget_upgrade.sql)을 실행하세요. 별도 실행 계정에는 이 두 테이블과 시퀀스 권한도 부여합니다. 이전 한도, 누적 지출과 미정산 예약을 확인하세요.

- 개발용 어댑터에는 `GALPI_SOLAR_STORE`로 전용 저장소 경로를 명시합니다. 별도 DB를 사용한다면 `GALPI_SOLAR_SERVICE`로 libpq 서비스를 지정합니다. 누적 한도는 최대 15달러이며 이미 낮춘 한도는 유지합니다.
- 실모델 스킬 평가 도구는 `GALPI_EVAL_SOLAR_STORE`와 `GALPI_EVAL_SOLAR_SERVICE`가 모두 필요합니다. 현재 세 평가 도구는 누적 한도를 5달러로 요청합니다. 임시 평가 데이터와 비용 원장을 분리하세요. 원장이 준비되지 않았거나 예산이 모자라면 전송 전에 중단합니다.

| 증상 | 확인할 내용 |
| --- | --- |
| 화면이 비거나 JS 요청이 404 | 빌드의 `--base /work/`, 실행 위치와 `dist/index.html` |
| HTTP 403 또는 로그인 실패 | 두 HTTPS Origin, 프록시 Host와 전달 프로토콜, 가입 코드 |
| 온편집을 열 수 없음 | `dist/onedit.json`과 같은 버전의 SDK·런타임 및 편집기 호스트 TLS |
| 의미 검색 초기화 실패 | 가중치 경로·리비전 또는 `CHATNEXT_EMBEDDING=lexical` |
| 공급자가 요청을 거부 | 모델 ID와 사용 권한, 서버의 키, 사용량 장부 및 계정 상태 |

업데이트 전에 사용자 저장소를 백업합니다. 이전 코드, 웹 빌드, 해당 온편집 세트도 함께 보관합니다.

### 업무도구 마켓

스킬·플러그인·커넥터는 개별 도구로 이용합니다. **업무도구 묶음은 기본으로 꺼져 있습니다.** [마켓 DB 준비 사항](TOOL-MARKET.md#데이터베이스-적용)을 확인한 뒤 회원 웹 서비스에 `GALPI_TOOL_BUNDLES=1`을 설정하면 활성화됩니다. 설정을 지우면 다시 꺼집니다. 변경 후 회원 웹 서비스를 재시작하고 화면을 새로고침하세요. [묶음 사용 안내](TOOL-MARKET.md#업무도구-묶음)

### 폐쇄망 API·MCP 커넥터

[다중 입력 예시](connectors.mapped.example.json) 또는 [폐쇄망 설정 예시](connectors.closed.example.json)에서 허용할 내부 주소, 사설 IP, 기관 인증서, 도구와 이용 대상을 설정합니다. 최초 설치부터 회원 웹 서비스에 `GALPI_CONNECTORS_MODE=closed`와 `GALPI_CONNECTORS_FILE=/etc/galpi/connectors.json`을 별도로 지정하고 `allow_public`을 `false`로 둡니다. 모든 환경에서 기본값은 외부 연결 차단입니다. 경로 변수가 누락되면 내부 경로도 사용할 수 없습니다. 지정된 파일이 없으면 서버가 시작되지 않습니다. 공개 연결이 필요한 경우 [외부 연결과 자동 복구](CONNECTORS.md#외부-연결과-자동-복구)를 참고하세요. 폐쇄망과 기관 인증 모드는 공개 허용을 거부합니다. [설정 파일로 등록하고 연결 시험하기](CONNECTORS.md#폐쇄망에서-설정-파일로-등록하기)에 따라 기관의 인증 파일을 별도로 배치한 뒤 재시작합니다.

### 오프라인 설치 묶음

배포본 루트의 [갈피 이용허락서](../LICENSE.md)를 함께 보관하세요. 이용기관이 다른 이용기관에 원본이나 수정본을 전달할 때는 이 파일과 저작권·제3자 고지를 함께 제공합니다. 동봉한 온편집 SDK와 런타임에는 해당 릴리스에 포함된 조건이 적용됩니다.

인터넷 연결이 있는 동일한 플랫폼의 깨끗한 복제본에서 `make install` 후 `make offline`을 실행합니다. `output/galpi-offline.tar.gz`와 출력된 SHA-256을 함께 확인하고 대상 서버에서 다음 절차를 따르세요.

```bash
tar xzf galpi-offline.tar.gz
cd galpi
sha256sum --quiet -c SHA256SUMS
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --no-index --find-links wheels -r requirements.lock
python -m pip check
python scripts/stage_onedit.py --offline --version 2.0.2
```

위 설치 묶음은 개인 편집용입니다. 공동편집용은 2.0.32 빌드를 dist에 준비한 다음 GALPI_LINK_ARCHIVE에 키트의 원본 onedit-link-workspace.tar.gz 경로를 지정해 scripts/offline.sh를 실행합니다. 이 묶음은 위 2.0.2 설치 명령을 생략하고 동봉된 wheels에서 requirements-link.txt도 설치합니다. .onedit에 포함된 서버 압축 파일은 별도 경로에서 시작하세요.

빌드된 웹과 온편집 세트가 포함됩니다. 신규 설치라면 위 저장소 초기화와 서빙 단계로 이어가세요. OS 패키지, Node 런타임, 모델 가중치와 공급자 연결은 별도 준비가 필요합니다. 이 묶음만으로 외부 API 모델이 오프라인에서 실행되지는 않습니다.


### 기존 탭을 유지하는 웹 배포

새 경로에서 빌드할 때 `GALPI_PREVIOUS_DIST`를 신뢰할 수 있는 직전 배포본의 dist 절대 경로로 지정하세요. 이전 탭의 지연 로딩에 필요한 파일명에 해시가 붙은 JS·CSS·SVG를 한 세대 함께 제공합니다. 현재 빌드의 목록은 `galpi-current-assets.json`에 기록합니다. HTML과 온편집 런타임 정보는 새 빌드 기준입니다. 이미 모듈 로딩에 실패한 탭은 작업본을 보존한 뒤 새로고침하세요.

기존 Cloudflare에 등록한 Inkling 계정은 서버에 `GALPI_INKLING_ROUTE=cloudflare`를 명시해 기존 전송 대상을 유지한다. 신규 설치 기본값은 `primeintellect/fp4`다. 기존 계정의 공급자 변경은 별도 이관이 필요하다. 가격 상한은 두 경로에 동일하게 적용한다.

### 웹 서버 이미지 만들기

위 절차로 생성한 깨끗한 `dist/`와 동일한 버전의 `.onedit/releases/` 키트를 사용합니다. 공개판 2.0.2 예시는 다음과 같습니다.

```bash
docker build --pull --no-cache --build-arg ONEDIT_VERSION=2.0.2 -t galpi:web .
```

공동편집 키트 2.0.32로 빌드한 경우 인자도 2.0.32로 맞춥니다. 빌드 중 온편집 지문 파일이 일치하는지 확인합니다. 배포 전에 이미지 검사 결과와 이미지 ID를 보관하세요. 새 보안 업데이트를 받으려면 기반 이미지와 패키지 설치 단계를 캐시 없이 다시 빌드합니다.

웹 프로세스는 UID/GID 10001로 실행합니다. 해당 계정이 쓸 수 있는 영속 볼륨을 `/data`에 연결하고 신규 설치에 한해 같은 볼륨에서 `python -m galpi.standalone`으로 초기화하세요. 발급 정보는 비공개로 관리합니다. 기존 설치에서는 원래 데이터와 PostgreSQL 연결 설정을 유지합니다. 기본 경로는 `GALPI_HOME=/data/galpi`입니다. 본문의 origin, DB 및 모델 인증 설정은 실행 시 주입하세요. 포트 8000 앞에 HTTPS 프록시를 두고 실제 프록시 주소만 신뢰하도록 Uvicorn의 `FORWARDED_ALLOW_IPS`를 설정하세요. HTTPS 응답은 하위 도메인을 포함해 1년간 HSTS를 적용합니다.

이 이미지는 웹 실행용입니다. PostgreSQL, 공동편집 서버와 선택형 OCR·임베딩 모델 환경은 별도 준비합니다. OCR 사용 시 컨테이너와 호환되는 Python 환경 및 가중치를 읽기 전용으로 연결하고 `GALPI_OCR_PYTHON`과 `GALPI_OCR_MODEL`을 지정하세요. 설치 시 `requirements-ocr.txt`를 사용하고 OCR 환경에서 `python -m pip check` 및 Pillow 버전을 확인합니다.
