# 갈피 자동검사

검사 대상은 GitHub에 게시한 코드와 합성 시험 자료다. 운영 데이터와 외부 모델 키를 사용하지 않는다.

- PR과 main 변경은 전체 이력 비밀값 검사와 버전 검사를 수행한다. 지정된 안내 문서만 바뀌면 빌드와 DB 검사를 생략한다. 기준 커밋이나 변경 범위가 불분명하면 모두 검사한다.
- 일반 변경은 앱 빌드·정적 검사·JS 시험과 격리 PostgreSQL 두 묶음을 병렬 실행한다. 필수 상태는 verify로 확인한다.
- 주간 및 수동 실행은 전체 회귀·OCR·브라우저·SBOM과 보안 감사를 분리한다. 보안 검사는 하나가 실패해도 나머지를 수행하며 실패 상태를 유지한다.
- 실제 온편집은 배포 후보 조립 후 make release-preflight GALPI_CANDIDATE=/path/to/candidate 로 확인한다. 배포 준비 시 먼저 make release-prepare로 버전을 확정한다. Chrome 경로는 CHROME_BIN으로 지정할 수 있다.
