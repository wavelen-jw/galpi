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
|backend/materials, shared, sources|검색 종류에 따라 고정 조건을 고른다. 반복하는 조각은 자리표시자이며 검색어·파일 목록·소유자는 분리한다.|
|backend/runs, daily, model_usage, sidebar, team_panel|중단·선택·집계·접근 조건은 내부 상수다. 계정과 실행 식별자는 바인딩한다.|
|core/tools, onedit/checkpoints|가져올 열, 검색 범위, 최신 항목 제한은 정해진 조각이다. 저장본과 대화 식별자를 직접 삽입하지 않는다.|
|editions|스키마 이름은 pg_transfer.ident에서 형식과 길이를 확인하고 인용한다.|
|market_diff, plugin_store, writing/market_editions, writing/personal, writing/semantic|고정된 공통 테이블 식과 조인·버전 조건을 조합한다. 소유자·요청·검색어 등 런타임 값은 분리한다. writing/personal의 게시자 표시용 workspace 열은 고정된 SELECT 목록에만 추가했다.|

원시 경고의 개수는 기준선에 포함해도 줄어들지 않는다. 검사 실패, 높은 등급 및 기준선에 없는 중간 등급은 계속 실패 처리한다. B615의 기존 두 건은 로컬 모델 파일을 검증하고 원격 코드를 끈 로더 경로다.
