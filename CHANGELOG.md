# 갈피 변경 이력

버전별 주요 변경 사항을 기록합니다. 운영 검증을 마친 커밋에는 `vX.Y.Z` 태그를 붙입니다. 태그에서 해당 배포의 시점과 온편집 버전을 확인할 수 있습니다.

## 2.5.3

- `7f42ce7bb815` `Isolate editor asset assertions from PostgreSQL fixture activity`
- `44c01245b1bb` `Verify collection upgrades and editor access against the integrated PostgreSQL store`
- `1faf12558684` `Release completed browser profiles during integrated editor regressions`
- `a08cdade76b9` `Merge PLUGIN tools, skill authoring and connectors into Galpi main`

## 2.5.2

- `a771fac2ae84` `perf: 온편집 2.1.12 연동으로 로컬 글꼴 중복 조회와 취소 후 읽기 방지`
- `dd4181de8fc1` `ci: 최초 등록한 토크나이저 파일 지문 두 건의 오탐 구분`
- `8f37c703b5be` `fix: 온편집 2.1.11 연동으로 공동작성 입력 위치와 글꼴 감지 개선`
- `3c494c3251cb` `refactor: 카나나 임베딩 제거 및 단독 실행용 E5 기본값 적용`
- `e92d20ccd90a` `fix: 취합 요청 메일의 첨부 만료·누락 시 다른 대화 서식 자동 선택 방지`
- `20b86fabe62b` `Merge feature/agent-collection-9: 자료 취합 9·10차 전체 통합`

## 2.5.1

- `adc3d85e1e8f` `fix: 온편집 판본 충돌 시 작업본 보존과 임시본 복구, 표·그림·서식 비교 개선`

## 2.5.0

- 자료 취합에서 기관별 한글 서식을 배부하고 회신과 보완 현황을 확인할 수 있습니다. 반영한 제출본으로 전체취합본과 한 쪽 종합보고서를 만듭니다.
- 자신에게 보낸 취합 요청이 받은편지함에도 있을 때 그 요청을 제출 회신으로 잘못 집계하던 문제를 수정했습니다.
- 업무공간에 대화와 문서를 모으고 업무 메모를 자동 저장합니다. 함께쓰기를 시작한 뒤 초대 링크로 회원과 게스트가 참여할 수 있습니다.
- 문서 원문과 정정 내역의 출처 확인, 임시본 복구, 선택 영역 수정과 공동편집 첫 접속을 개선했습니다.
- 운영 배포 시 버전과 변경 이력을 준비하고 검증이 끝난 커밋에 태그를 붙입니다. 서비스 소개에서 갈피와 온편집 버전을 각각 확인할 수 있습니다.
