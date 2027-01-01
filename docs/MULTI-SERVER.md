# 갈피 다중 서버 실행과 교체 시험

[설치 안내](INSTALL.md)의 개발·빌드·단일 서버 실행 명령을 그대로 사용한다. 기본값은 `GALPI_ROLE=all`과 `GALPI_LIVE_SHARED=0`이다. 별도 클러스터나 작업 큐를 설치할 필요가 없다. 이 문서의 분리 구성은 선택 사항이다.

서버를 늘릴 때에는 [회원 대화와 DB 대기 한도 및 단계별 부하 시험](CAPACITY.md)과 [문서 작업 대기열과 동시 처리 수](WORKER-LIMITS.md)를 함께 확인한다.

## 같은 배포본으로 역할 나누기

| GALPI_ROLE | 사용자 요청 | 처리 범위 |
|---|---|---|
| all | 허용 | 웹·작업자·정기 작업 후보 |
| web | 허용 | 로그인, 대화와 스트리밍, 업로드·다운로드, 편집 연동 |
| worker | 차단 | 대기 중 PDF OCR, 주간 비교, 취합본 병합과 보고서 조판 |
| scheduler | 차단 | 정리, 야간 미리보기, 일일 기억 정리, 수집 메일 확인, 주간 취합 예약 |

예를 들어 웹 A와 B에 `web`, 백그라운드 처리용 인스턴스에 `worker`, 정기 작업 후보 두 곳에 각각 `scheduler`를 지정한다. 각 프로세스는 같은 실행 명령을 사용한다. 같은 호스트에서 시험할 때에는 포트와 종료 표시 파일을 각각 다르게 준다.

```bash
# 기존 설치 환경을 갖춘 웹 A의 예
GALPI_ROLE=web GALPI_DRAIN_FILE=/run/galpi-a/draining \
python -m uvicorn galpi.standalone:create_site --factory \
  --host 127.0.0.1 --port 8000 --workers 1 --timeout-graceful-shutdown 30 \
  --proxy-headers --forwarded-allow-ips 127.0.0.1 --no-access-log
```

- 사용자 트래픽은 웹 역할에만 보낸다. 모든 역할에 같은 버전·편집기 키트, 접근 코드 검증·서명 설정, 호스트 및 편집기 Origin, 업무·보관용 DB 식별자와 각 작업에 필요한 권한을 갖춘다. 초기화와 스키마 갱신은 한 번만 수행한다.
- 웹만 늘리려면 역할을 분리하지 않고 `all`을 두 곳에서 써도 된다. 이 경우 동시에 실행할 수 있는 문서 작업량과 메모리도 늘어난다. 웹만 두고 작업자와 정기 작업 후보를 모두 빼면 해당 작업은 대기한다. 조판 불가 노드는 기존 `GALPI_REPORT_WORKER=0`을 유지한다.
- 서버별 실행 감시, 사용량 정산 복구, 자료원 연결 상태 확인은 계속 동작한다. 색인은 기존 옵션과 독립적이다. 웹 내 색인 중복을 줄이려면 모든 앱 프로세스에서 `GALPI_INDEX_MODE=worker`를 적용하고 [별도 색인 작업자](STORAGE.md)를 실행한다. `GALPI_ROLE=worker`만으로 전용 색인 명령이 실행되지는 않는다.

## 저장소와 실행권

- [저장소 설정](STORAGE.md)에 따라 업무 DB와 보관 DB를 구분한다. 모든 웹·작업자가 같은 원본과 임시본을 읽고 쓰도록 한다. 마운트 경로가 노드마다 다를 때 `GALPI_OBJECT_ROOT`로 기존 볼륨을 지정할 수 있다. 로컬에 파일을 복사해 둔 것만으로는 변경이 동기화되지 않는다. 사용량 정산 대기 파일을 포함하는 업무 루트도 교체 후 복구할 수 있게 보존한다.
- `GALPI_PG_PROCESSES`와 `GALPI_PG_BUDGET`은 선택 설정이다. 프로세스당 업무·보관 두 풀을 계산하며 교체 도중 겹치는 프로세스까지 포함한다. 별도 접속과 관리 여유는 따로 확보한다.
- 정기 작업은 같은 업무 스키마에서 전용 PostgreSQL 세션 잠금을 획득한 한 후보가 시작한다. DB에 직접 접속하거나 세션 단위 연결 풀을 사용한다. 트랜잭션 단위 풀은 이 잠금의 수명을 유지하지 못한다. 후보는 약 3초마다 재시도하고 담당 서버는 주 DB 연결을 확인한다. 정상 종료 시 작업을 정리한 뒤 잠금을 반납한다. 강제 종료 시 PostgreSQL이 연결 소실을 확인해야 잠금이 풀린다.
- 처리 중 연결 상실과 담당 변경은 동시에 감지되지 않을 수 있다. 개별 작업의 DB 실행권, 판본 확인과 저장 조건을 함께 유지한다. 승인 결과를 모르는 외부 호출까지 한 번만 실행된다고 보장할 수 없다. [DB 전환](POSTGRES-FAILOVER.md) 시 이전 주 DB의 쓰기·재기동 차단과 복제 확인은 별도 절차다.

## 점검과 종료 순서

점검 주소는 내부 감시에서만 사용한다. GET 또는 HEAD에 빈 응답을 반환하며 정상은 200, 그 밖에는 503이다.

| 주소 | 확인하는 내용 |
|---|---|
| /health/startup | 앱 수명 주기의 시작 절차 완료 |
| /health/live | 프로세스가 HTTP 요청에 응답함 |
| /health/ready | 실행 준비, 종료 표시 없음, 회원용 주 DB와 파일 볼륨·디렉터리 접근 가능 |
| /health/scheduler | 정기 작업 담당 상태. 대기 후보는 503이 정상 |

준비 점검은 결과를 1초간 재사용하고 한 번에 한 검사만 수행한다. 2초 안에 검사 결과를 얻지 못하면 503으로 응답한다. 실제 파일 쓰기나 외부 모델 호출은 하지 않는다. 저장 공간 소진과 장시간 지연은 별도로 감시한다. 대기 후보를 재시작하지 않도록 담당 상태는 후보 전체에서 한 곳이 정상인지 확인한다.

1. 교체 대상 한 곳의 로컬 전용 경로에 `GALPI_DRAIN_FILE`로 지정한 파일을 만든다. 경로는 절대 경로이며 다른 프로세스와 공유하지 않는다. 파일을 감지하면 새 일반 요청과 새 WebSocket 연결을 거부한다. 프로세스가 종료 상태로 전환된 뒤에는 표시를 지워도 다시 열리지 않는다.
2. 준비 점검 503과 부하 분산기 제외를 확인하고 진행 중인 스트리밍·업로드에 시간을 준 후 SIGTERM을 보낸다. 재시작할 때에는 이전 프로세스가 종료된 뒤 표시 파일을 제거한다.
3. Uvicorn의 요청 종료 대기와 별도로 연결이 끊긴 회원 대화의 진행 중 생성에 `GALPI_SHUTDOWN_GRACE`초를 준다. 기본 15초이며 허용 범위는 0~300이다. 서비스 관리자의 강제 종료 시한에는 부하 분산기 전파와 요청·생성 대기, 작업자 종료 시간까지 포함한다. 강제 종료 시에는 저장된 구간까지만 복구할 수 있다. 같은 접수의 응답 재조회와 사용자가 선택하는 새 이어쓰기 요청을 구분한다.

## 공동편집 HTTPS

기본 모드는 같은 채널의 요청을 입장한 웹으로 보낸다. 웹 간 인계가 필요하면 모든 참여 웹에 `GALPI_LIVE_SHARED=1`을 설정한다. 방별 담당 온편집 서버와 인증 정보가 같고 각 웹의 로컬 중계 경로로 그 서버에 도달할 수 있어야 한다. 전환 시 기존 채널은 재입장한다.

입장 이후의 HTTPS 요청은 채널과 브라우저를 묶은 짧은 수명의 DB 기록을 확인한다. 계정·게스트 세션과 방 권한을 다시 확인하고 취소·회수된 응답을 차단한다. 30초 유휴 만료 또는 비영속 기록 소실 후에는 다시 입장한다. WebSocket 연결도 끊어지면 다시 입장해야 한다. 담당 편집기 자체의 장애 복구는 별도로 준비한다.

## 격리 검증

개발 환경의 PostgreSQL 16·pgvector, 빌드한 dist, Playwright와 실제 Google Chrome이 필요하다. 운영 환경 파일을 불러오지 않고 다음 명령을 각각 실행한다.

```bash
bash scripts/isolated_postgres.sh .venv/bin/python -m pytest -q \
  tests/galpi/test_node.py tests/galpi/test_background_turn.py \
  tests/galpi/test_first_send_recovery.py tests/galpi/test_multi_storage.py \
  tests/galpi/test_live_channels.py tests/galpi/test_live_proxy.py \
  tests/galpi/test_live_renewal.py \
  tests/galpi/test_collection_report.py::test_competing_report_workers_publish_one_edition
bash scripts/isolated_postgres.sh .venv/bin/python -m scripts.galpi_multi_browser
bash scripts/isolated_postgres.sh .venv/bin/python -m scripts.galpi_pg_failover_check
```

브라우저 시험은 루프백 TLS 중계 뒤에 웹 프로세스 두 개를 두고 합성 계정·모의 모델만 사용한다. 웹 A가 첫 답변을 생성하는 도중과 DB에 저장한 직후에 같은 접수를 웹 B로 보낸다. 각 요청의 실행 상태와 대화·답변 식별자를 비교한다. 이후 응답을 보내기 전에 A를 강제 종료하고 Chrome이 B로 재시도하는 동안 호출 수와 저장 건수를 센다. 화면의 답변, 첨부 원본과 다른 계정의 차단을 확인한다. 복구 시간은 중계 대상 전환과 A 종료 직전부터 저장된 답변이 화면에 보일 때까지 잰다.

별도 DB 전환 시험에서는 두 PostgreSQL 인스턴스 사이의 복제 지연과 격리 확인 실패 시 승격 거부, 승격 후 준비 상태와 정기 작업 선출, 재합류와 재전환을 확인한다. 실제 기관망, 여러 물리 호스트, 외부 모델, 운영 부하 분산기와 공유 스토리지의 가용성은 이 시험에서 측정하지 않는다.

[5단계 운영 준비와 Kubernetes 선택 구성](../deploy/kubernetes/README.md)에서 배포 파일 생성, 관리자 경보, 복원 검증과 증설 기준을 확인한다.
