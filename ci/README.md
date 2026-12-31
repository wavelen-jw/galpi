# 갈피 자동검사

검사 대상은 GitHub에 게시한 코드와 합성 시험 자료다. 운영 데이터와 외부 모델 키를 사용하지 않는다.

- PR과 main 변경은 전체 이력 비밀값 검사와 버전 검사를 수행한다. 지정된 안내 문서만 바뀌면 빌드와 DB 검사를 생략한다. 기준 커밋이나 변경 범위가 불분명하면 모두 검사한다.
- 일반 변경은 앱 빌드·정적 검사·JS 시험과 격리 PostgreSQL 두 묶음을 병렬 실행한다. 필수 상태는 verify로 확인한다.
- 주간 및 수동 실행은 전체 회귀·OCR·브라우저·SBOM과 보안 감사를 분리한다. 보안 검사는 하나가 실패해도 나머지를 수행하며 실패 상태를 유지한다.
- 실제 온편집은 배포 후보 조립 후 make release-preflight GALPI_CANDIDATE=/path/to/candidate 로 확인한다. 배포 준비 시 먼저 make release-prepare로 버전을 확정한다. Chrome 경로는 CHROME_BIN으로 지정할 수 있다.

## Bandit SQL 경고 검토

원시 결과와 기준선 비교를 함께 확인한다. B608은 문자열을 조합한 SQL을 표시한다. 동적 값이 매개변수로 분리되는지, 식별자와 SQL 조각이 어디에서 만들어지는지 먼저 확인한다. 같은 경고가 추가되거나 SQL을 조립하는 함수 또는 모듈의 대입문이 바뀌면 다시 검토한다. 다른 모듈에서 가져온 함수와 상수의 변경까지 자동으로 추적하지는 않는다.

|검토한 코드|확인할 경계|
|---|---|
|_market_admin, _market_catalog, _market_publication|review_column의 고정 열 세 개와 고정된 판본·검토 절 선택. 종류와 자료 식별자는 매개변수로 전달한다.|
|backend/materials, shared|검색 종류에 따라 고정 조건을 고른다. 반복하는 조각은 자리표시자이며 검색어·파일 목록·소유자는 분리한다.|
|backend/runs, daily, model_usage, sidebar, team_panel|중단·선택·집계·접근 조건은 내부 상수다. 계정과 실행 식별자는 바인딩한다.|
|core/tools|가져올 열과 검색 범위는 정해진 조각이다. 대화 식별자를 직접 삽입하지 않는다.|
|editions|스키마 이름은 pg_transfer.ident에서 형식과 길이를 확인하고 인용한다.|
|market_diff, plugin_store, writing/market_editions, writing/personal, writing/semantic|고정된 공통 테이블 식과 조인·버전 조건을 조합한다. 소유자·요청·검색어 등 런타임 값은 분리한다. writing/personal의 게시자 표시용 workspace 열은 고정된 SELECT 목록에만 추가했다.|

원시 경고의 개수는 기준선에 포함해도 줄어들지 않는다. 검사 실패, 높은 등급 및 기준선에 없는 중간 등급은 계속 실패 처리한다. B615의 기존 두 건은 로컬 모델 파일을 검증하고 원격 코드를 끈 로더 경로다.

### 고정 설치 파일과 검사 범위

- Linux x86-64, CPython 3.12의 호스트, Docker 런타임과 OCR은 `ci/wheels`의 SHA-256을 사용한다. 별도 QA 도구와 다른 아키텍처에는 그대로 적용하지 않는다. 이미지 기반을 갱신할 때는 공식 저장소의 다이제스트를 확인하고 두 FROM 행을 검토한다. Debian 저장소 업데이트는 별도이므로 같은 기반에서도 빌드 결과가 달라질 수 있다.
- 버전을 변경할 때는 빈 가상환경에서 필요한 전이 의존성까지 버전을 확정한다. 공급처의 배포 파일명과 SHA-256, 철회 여부를 대조하고 승인한 wheel만 잠금 파일에 기록한다. `make wheel-locks`로 원본 목록과 일치하는지 확인한다. 준비한 각 환경에서 `python -m pip install --no-index --find-links=output/wheels --only-binary=:all: --require-hashes -r ci/wheels/runtime.txt` 또는 OCR의 `ocr.txt`로 설치하고 `python -m pip check`를 실행한다. Docker 설치용 pip 자체는 bootstrap.txt로 검증한다.
- `make semgrep`은 galpi, scripts, web, tests의 Python 및 JS·TS 소스를 파일 단위로 지정한다. 정책 위반, 누락, 파싱 오류가 있으면 실패한다. 저장소의 네 가지 규칙을 검사하는 절차이며 커뮤니티 기본 규칙 검토와 구분한다.
- 시험 이미지와 승인된 이전 이미지를 동일한 Trivy 버전과 DB로 검사해 JSON으로 저장한다. `make image-security PREVIOUS_REPORT=이전.json CANDIDATE_REPORT=후보.json`은 등급이 높은 신규 항목과 심각도 상승, 동일 경고 수 증가를 차단한다. 기준 보고서는 별도로 검증하고 후보 결과로 임의 교체하지 않는다. 검사 대상은 Debian과 Python 인벤토리가 있는 이미지다. 이 비교는 명시적으로 실행하며 기존 경고의 해결 여부는 별도로 검토한다.

### 이미지에서 실행 조건이 없는 경고의 재검증

2.6.13의 Debian trixie 기준 13개 CVE가 설치 패키지별로 30행에 나타났다. 실행 파일, 데몬, IPP 백엔드 또는 언어 바인딩이 없는 경우의 판정이다. `scripts/image_guard.py`의 REVIEW에 해당 조건과 CVE를 연결했다. 빌드가 최종 파일에서 이 이름을 발견하면 해당 패키지의 버전, Debian 판정과 실제 사용 경로를 다시 대조한다. 프로그램이 생겨도 이미 수정된 버전일 수 있다. 스캐너 결과를 자동 제외하지 않는다.

- TPM 도우미 7행, Kerberos 서버 8행, systemd-homed 6행, CUPS 서버 및 백엔드 3행, sqlite3 CLI·curl CLI·tiffcrop·dpkg-source·Perl Archive::Tar·libxml2 Python 바인딩 각 1행이다.
- 파일명 검사는 설치 경로가 바뀌어도 알려진 이름을 찾는다. 이름을 바꿔 재배포한 파일, 동적 코드, 실행 후 마운트된 파일까지 보증하지 않는다. 빌드 단계에서만 실행하고 실제 운영 데이터 디렉터리를 검사하지 않는다.
- `make image-security`로 이전 이미지와 새 이미지의 보고서를 비교한다. Python pyexpat과 lxml에 내장된 XML 라이브러리는 OS 패키지 목록과 별개로 확인한다.
