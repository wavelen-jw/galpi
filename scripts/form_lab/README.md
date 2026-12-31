# 갈피 서식 채우기 빌드

[이용 흐름과 권한](../../docs/FORM-AGENT.md) · [갈피 설치](../../docs/INSTALL.md)

갈피에 포함된 브라우저 작업기는 서식 화면에서만 불러옵니다. Pyodide 0.28.3, lxml 6.0.0, Pillow 11.3.0의 파일 7개는 Git에 포함하지 않습니다. 저장소 루트에서 일반 빌드 전에 한 번 준비합니다.

## 인터넷 연결이 승인된 빌드 환경

```sh
make forms-runtime-fetch
```

고정된 jsDelivr 주소에서 누락·손상된 파일만 가져옵니다. `runtime.lock.json`의 SHA-256과 Pyodide의 패키지 목록을 대조한 뒤 `output/form-lab/vendor/pyodide-0.28.3/`에 설치합니다. GitHub 검사도 이 명령을 사용합니다.

## 폐쇄망 빌드 환경

준비된 위 디렉터리 전체를 옮기고 아래 명령에 그 경로를 지정합니다.

```sh
make forms-runtime-install FORMS_RUNTIME_DIR=/media/transfer/pyodide-0.28.3
make forms-runtime-check
```

준비·검사에는 Python 3.12 표준 라이브러리만 필요합니다. 일반 빌드는 서식 실행 파일을 자동으로 내려받지 않습니다. 서버에 이미 빌드한 `dist/`를 옮길 때는 `dist/forms/`도 포함합니다. 서버에서 별도로 내려받을 필요가 없습니다.

## 웹 빌드 및 DB

갈피 의존성과 온편집 키트를 준비합니다. 공개 개인 편집기 빌드는 `make build`를 사용합니다. 이미 준비한 공개 키트로 외부 접속 없이 빌드하려면 `GALPI_ONEDIT_OFFLINE=1 make build`를 실행합니다. 공동편집용 개발 키트는 갈피와 작업기에 같은 `GALPI_ONEDIT_DEV_KIT`을 지정한 상태에서 아래 명령을 사용합니다.

```sh
node_modules/.bin/tsc --noEmit
node_modules/.bin/tsc -p scripts/form_lab --noEmit
node_modules/.bin/vite build --base /work/
python3 -B scripts/form_lab/bundle.py --check-dist dist/forms
make test-forms-runtime
```

신규 설치 시 `galpi/postgres.sql`에 서식 테이블이 포함됩니다. 기존 DB는 백업 후 서비스 전환 전에 **갈피 업무 스키마**를 지정하고 해당 스키마 소유자가 `scripts/galpi_forms_upgrade.sql`을 한 번 실행합니다. 기존 개인 서식과 취합 자료는 그대로 유지합니다.

## 대량 제출 회귀검사

공동편집 키트와 Chrome, PostgreSQL을 준비한 개발 환경에서만 실행합니다. 서비스 DB 대신 임시 PostgreSQL을 사용합니다. 기본 검사에서는 실행하지 않습니다.

```sh
GALPI_FORM_VOLUME=5 CHROME_BIN="$(command -v google-chrome)" \
  bash scripts/isolated_postgres.sh .venv/bin/python -m pytest -qs tests/galpi/test_form_volume.py
```

기관 수는 5·100·300·500 중 하나로 지정합니다. 네 개의 모의 클라이언트로 한 쪽짜리 합성 HWPX를 제출한 뒤 한 기관이 정정합니다. 집계·한 쪽 보고서·전체취합본과 분할 다운로드를 검사합니다. 전체취합본은 기관 순서와 본문·표 구조를 대조하고, ZIP은 파일별 SHA-256으로 확인합니다. 기관 수와 동시 접속 수를 구별하세요.

## 기존 서버 전환과 복구

1. 현행 앱과 데이터베이스, 문서 저장소를 같은 시점에 백업하고 기존 회원 업무 스키마와 웹 역할을 확인합니다. 이 절차는 기존 회원 DB용입니다. 신규 설치는 기본 스키마를 먼저 구성합니다.
2. 격리된 빌드 환경에서 `make release-preflight GALPI_CANDIDATE=/절대/후보/경로`를 실행합니다. 후보에는 `app/scripts/` 아래의 `check_form_schema.py`와 `galpi_forms_upgrade.sql`이 포함돼야 합니다. 서식 작업기와 온편집 파일, 정적 의존성 7개, 압축본과 연결된 화면을 검사합니다. 임시 PostgreSQL에서 권한, 두 번 적용, 실패 시 롤백과 합성 자료 보존을 확인합니다.
3. 변경 승인 후 스키마 소유자 권한으로 접속합니다. 현재 검색 경로의 첫 스키마를 기존 회원 업무 스키마로 지정하고 `SELECT current_schema();`로 확인합니다. 같은 접속에서 `psql`의 오류 시 중단을 켜고 `scripts/galpi_forms_upgrade.sql`을 실행합니다. 잠금 대기 또는 대상 확인 실패 시 전환을 중단합니다. 세 테이블에 웹 역할의 조회·추가·삭제, galpi_form_packets에 갱신 권한도 부여합니다. 새 소유권이나 전역 권한은 필요하지 않습니다.
4. 웹 역할의 기존 libpq 서비스와 절대 경로인 GALPI_WORK_DATA를 지정합니다. 저장소 루트에서 `.venv/bin/python -m scripts.check_form_schema "$GALPI_WORK_DATA"`를 실행합니다. 앱 전환 명령도 이 읽기 전용 검사를 실행합니다. 실제 DB 변경을 자동 실행하지 않습니다. 검사 실패 시 원인을 해소하고 다시 검사합니다.
5. 앱 전환 실패 시 신규 제출을 잠시 멈추고 직전 앱으로 복귀합니다. 추가한 테이블과 접수 이력은 삭제하지 않습니다. 미확인 접수는 같은 제출 링크로 상태를 재확인하고 확인증과 접수번호를 대조한 뒤 정정 여부를 결정합니다. 장애 전 백업을 이후 제출 위에 덮어쓰지 않습니다.

## 동시 접수 확인

```sh
GALPI_FORM_BURST=1 bash scripts/isolated_postgres.sh .venv/bin/python -m pytest -qs tests/galpi/test_form_burst.py
```

격리 PostgreSQL에서 요청별 작성 링크와 서로 다른 합성 HWPX를 사용합니다. 로컬 HTTPS로 10·30·50개 요청을 동시에 시작해 실제 처리 중이던 최대 요청 수, 응답 시간 중앙값과 95백분위, 응답 코드와 접수 건수를 기록합니다. 429로 접수 전 거절된 건만 대기 후 재시도합니다. 접수 이력과 원본 해시, 인원 합계와 예산 합계를 각각 확인합니다. 수치는 이 시험 환경과 표본에 한정합니다.
