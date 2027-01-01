# 갈피 부하 제어와 장애 재현

[다중 서버 실행](MULTI-SERVER.md)과 단일 서버 실행에 같은 설정을 사용한다. 별도 설정이 없으면 기존 실행 명령, 대화 접수 방식과 문서 작업 범위를 유지한다.

## 회원 대화 접수

모든 웹에 같은 한도와 기관·모델 설정을 적용한다. 각 값은 0~999999999의 정수이며 생략하거나 0이면 해당 제한을 끈다.

| 변수 | 적용 범위 | 한도에 도달했을 때 |
|---|---|---|
| `GALPI_CHAT_USER_LIMIT` | 회원 한 명의 실행 중 대화 요청 | HTTP 429, 재시도 안내 2초 |
| `GALPI_CHAT_ORG_LIMIT` | 같은 기관에 속한 회원들의 실행 중 요청 합계 | HTTP 429, 재시도 안내 2초 |
| `GALPI_CHAT_MODEL_LIMIT` | 같은 모델을 사용하는 실행 중 요청 합계 | HTTP 429, 재시도 안내 2초 |
| `GALPI_CHAT_MODEL_RPM` | 같은 모델로 접수한 요청 수, 주 DB 시계의 최근 60개 초 단위 구간 | HTTP 429, 재시도 안내 1~60초 |

- 기관은 서버가 보유한 회원 소속으로 정한다. 소속 미지정 회원 전체에 한 개의 공통 한도를 적용한다. 모델은 선택한 제공자에 대응하는 서버의 모델 식별자로 묶는다. 실행 중 모델·기관 매핑을 바꾸면 분류가 달라질 수 있다.
- 같은 DB와 스키마를 쓰는 웹은 새 요청을 등록하는 트랜잭션 안에서 한도를 검사한다. 이미 접수한 첫 질문은 접수 기록부터 조회한다. 거절하면 새 대화나 실행 기록을 남기지 않는다. 브라우저는 입력을 남기고 사용자가 다시 보낼 때까지 기다린다. `Retry-After`는 재시도 시점의 안내이며 성공을 보장하지 않는다.
- 동시 실행 수에는 취소·장애 후 아직 실행 중으로 기록된 요청이 포함된다. 분당 요청 수에는 접수 후 중단된 요청도 포함된다. 한도를 끄고 접수한 요청은 분당 집계에 소급하지 않는다. 도구 후속 호출, 토큰 수와 외부 공급자의 과금 한도는 별도로 관리한다.
- [DB 풀과 대기열](STORAGE.md#db-연결-예산)은 저장소 인스턴스별로, [문서 작업 동시 실행 수](WORKER-LIMITS.md)는 작업자 프로세스별로 정한다. 웹 증설 시 교체 중에 겹치는 서버와 DB 여유분을 포함한다. 대기 시간 초과가 잦으면 먼저 DB 지연과 요청 분포를 확인한다.

## 단계별 실측

운영 설정을 읽지 않는 개발용 셸에서 PostgreSQL 16과 pgvector, Playwright, Google Chrome, 빌드한 dist를 준비한다. 시험은 임시 DB와 디렉터리, 합성 계정과 모의 공급자를 사용한다. 각 단계는 독립적으로 실행하고, 메모리 보호로 중단된 실행은 결과에서 제외하고 다시 실행한다.

```bash
bash scripts/isolated_postgres.sh .venv/bin/python -m scripts.galpi_single_browser
bash scripts/isolated_postgres.sh .venv/bin/python -m scripts.galpi_single_browser --limited
for users in 1 2 3 4; do
  bash scripts/isolated_postgres.sh .venv/bin/python -m scripts.galpi_capacity_check \
    --users "$users" --seconds 601 || break
done
bash scripts/isolated_postgres.sh .venv/bin/python -m scripts.galpi_multi_browser
```

- 단일 서버 대조군은 역할을 지정하지 않고 OCR 작업 함수만 대기시킨 상태에서 화면으로 질문을 보낸다. 기본값에서는 정상 전송을, `--limited`에서는 풀의 세 자리를 모두 점유하고 대기 수를 0으로 둔 뒤 503이 반환되면 자리를 비워 같은 접수 번호가 재사용되는지 확인한다. 실제 OCR 연산 성능은 측정하지 않는다.
- 계정별로 실제 Chrome의 별도 컨텍스트에서 제품의 파일 다운로드와 첫 질문 전송·응답 처리 코드를 실행한다. 완료 후 각각 200밀리초, 5초를 쉬고 반복한다. 모의 응답에는 120밀리초를 추가한다. 회원·기관·모델의 동시 한도는 각각 1·4·4, 풀 크기는 6, 대기 수는 12, 대기 시간은 1500밀리초다. 분당 한도는 끈다.
- 시간의 22% 지점에서 첫 질문 저장 직후 응답을 보류하고, 각 계정의 Chrome에서 파일 앞 4바이트를 읽은 것을 확인한 뒤 웹 A를 강제 종료한다. 파일 루트를 분리하고 주 DB를 중단한 뒤 준비 불가와 생존 응답을 확인한다. 대기 DB를 승격하고 파일 루트를 복원한다. 65% 지점에서는 같은 방식으로 일부 수신을 확인한 다운로드와 접수 전 질문을 동시에 끊고 웹 B에서 C로 넘긴다.
- 성공 기준은 모든 계정이 지정한 시간 이상 동작하고 두 차례씩 복구하며, 모든 파일 내용과 질문·답변·대화 ID·모의 호출·사용량이 일치하는 것이다. 각 전환마다 파일을 다시 받아 내용이 같은지 확인한다. 질문은 두 웹이 같은 접수 번호를 받았는지 메모리에서 지문을 대조하고 최종 성공을 확인한다. 페이지의 fetch 호출 수는 실제 서버 도착 횟수와 별도로 집계한다. 서버 준비 복귀, 모든 브라우저의 답변 수신과 해당 파일 수신 완료를 따로 잰다. 지연은 재시도를 포함한 작업별 95백분위다. 첫 글자 지연은 텍스트 이벤트가 있는 요청만 집계한다.
- 실제 화면 입력과 표시, 같은 요청의 동시 접수, 동시·분당 한도 초과 시 입력 보존은 별도 `galpi_multi_browser` 시험에서 확인한다. 한 호스트에서 짧은 파일과 합성 응답으로 얻은 값이다. 실제 동시 이용자 상한, 기관망 지연, 대형 문서 처리량과 물리 장비의 이중화 수준은 별도 측정한다.

## 복합 장애와 공동편집

```bash
bash scripts/isolated_postgres.sh .venv/bin/python -m tests.galpi.ha_browser
bash scripts/isolated_postgres.sh .venv/bin/python -m tests.galpi.ha_browser --delivery
bash scripts/isolated_postgres.sh .venv/bin/python -m tests.galpi.ha_browser --members 3
bash scripts/isolated_postgres.sh .venv/bin/python -m tests.galpi.ha_browser --outage 60
bash scripts/isolated_postgres.sh .venv/bin/python -m tests.galpi.ha_browser --storage deferred
bash scripts/isolated_postgres.sh .venv/bin/python -m tests.galpi.ha_browser --storage checkout
PYTHONPATH="$PWD" GALPI_QA_OUT="$PWD" GALPI_LINK_FIXTURE="$TEST_HWPX" bash scripts/isolated_postgres.sh .venv/bin/python \
  scripts/galpi_teams_browser.py "$TEST_KIT" --open --coauthor --https-only --web-switch
```

`TEST_KIT`에는 현재 빌드와 일치하는 로컬 온편집 키트, `TEST_HWPX`에는 시험기가 지문을 확인하는 합성 team-v1.hwpx의 절대 경로를 지정한다. 공동편집은 같은 온편집 서버에 연결된 두 갈피 웹을 차례로 기동한다. 소유자와 참여자의 편집 전달, 교체 전후 판본의 저장 내용과 링크 해제 후 접근을 확인한다. 편집기 서버의 장애나 WebSocket 연결 이전은 이 시험에 포함하지 않는다.

- 기본 시험은 두 번 끊어 이어 쓴 세 구간과 각 인용의 원문 권한을 대조한다. `--delivery`는 웹을 교체해 최초 다운로드 응답 22건을 끊고, 복구된 파일과 첫 질문의 중복 여부를 확인한다.
- 동시 회원 시험은 같은 접수를 두 웹에 함께 전달하고 실행 중·완료 후·권한 회수 후의 결과를 비교한다. 다른 계정으로 대화·첨부·원문에 접근할 수 없어야 한다.
- DB 전환 시험에서는 복제 지연 또는 기존 주 DB 정지 확인 실패 시 승격을 거부하고, 장기 중단 후 사용자가 명시적으로 재전송한 요청의 접수 정보를 대조한다. 이전 서버를 다시 복제해 재전환한 뒤 대화·사용량을 비교한다. 기존 초안의 자료 범위 복원은 브라우저에 저장한 합성 초안에 이전 버전의 범위 값만 지정해 재현한다.
- 저장소 시험은 미완료 업로드, 저장 후 응답 유실, 본문·도구 응답 중단, 다운로드 단절을 조합한다. 같은 길이의 잘못된 파일도 검사하고, 사용량 보고 도중 DB 연결 확보 전후에 웹을 종료한다. 파일 경로는 일시적으로 분리하고 정산 대기 파일을 담는 업무 루트는 유지한다.
