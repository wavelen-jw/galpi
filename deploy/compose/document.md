# 폐쇄망 문서 기능 사전검사

패키지 생성 시 `--documents`를 선택하면 검사기, Compose 추가 파일과 OCR 검증 목록을 함께 반입할 수 있다. 모델과 실행 라이브러리는 별도로 승인하고 준비한다. 아래 명령은 반입 검사를 마친 패키지의 실행 구성 디렉터리에서 사용한다. 이미지나 모델, 호스트 정책을 바꿀 때마다 대상 노드별로 다시 검사한다.

각 검사는 로컬 Docker에서 네트워크를 끄고 UID 10001로 실행한다. 읽기 전용 이미지, 모든 추가 권한 제거, 권한 상승 방지와 임시 저장소를 유지한다. 실행 중 DB, 사용자 자료, 기관망, 외부 모델은 사용하지 않는다.

## HWPX 취합과 조판

```bash
image=$(sed -n 's/^GALPI_IMAGE=//p' images.env)
python3 galpi_docker_document.py --image "$image" compile
python3 galpi_docker_document.py --image "$image" report
```

- `compile`은 앱의 기본 HWPX 서식을 온편집으로 열고 서로 다른 합성 문서를 두 건 저장한다. 갈피가 두 쪽으로 취합해 다시 열고 본문 순서, 문단 간격, 렌더링과 SHA-256을 대조한다. 입력 서식별 병합 가능 여부는 다를 수 있다.
- `report`는 Chromium으로 합성 원고를 조판해 결과 HWPX의 본문까지 확인한다. 두 검사 모두 성공한 노드에서만 `-f document-report.yaml`을 추가해 작업자 두 대의 조판을 켠다. `report_worker sandbox` 또는 다른 실패가 나오면 해당 파일을 제외하고 기본값 0을 유지한다. 브라우저 보호나 컨테이너 격리 설정을 풀지 않는다.

조판을 선택해도 작업자가 시작할 때마다 합성 원고 검사를 다시 한다. 검사 실패나 90초 제한 초과 시 해당 작업자는 조판을 끄고 일반 큐를 처리한다. 상태 검사 성공만으로 조판 가능 여부를 판단하지 않는다. 로그에서 `report_worker disabled`를 확인한다. 조판이 필요하면 보호 설정을 유지한 채 검사를 통과한 노드에만 배치한다. 호스트의 Chrome 검사 성공은 컨테이너 조판을 보장하지 않는다.

## 보고서 전용 작업자와 대기 감시

기존 단일 서버는 그대로 실행할 수 있다. 조판을 분리할 때는 일반 작업자와 단일 서버의 `GALPI_REPORT_WORKER=0`을 유지하고 `document-report.yaml`을 함께 적용하지 않는다. 별도 노드에는 동일 버전의 갈피·온편집, Chrome, 글꼴과 동일한 기관 설정을 준비한다. 같은 PostgreSQL과 같은 자료 저장소에 접근할 수 있어야 한다. 디렉터리를 복사해 서로 다른 저장소를 만들지 않는다. 연결 예산은 추가 프로세스까지 포함해 확인한다.

기존 설치의 비공개 환경을 사용하는 계정으로 다음 명령을 실행한다. 호스트에서는 서비스 관리자로 종료와 재시작을 관리한다.

```bash
python -m galpi.report_worker serve --port 8012
```

이 명령은 합성 원고와 HWPX 검사를 통과한 뒤에만 보고서 큐를 한 슬롯으로 실행한다. 일반 웹 요청은 받지 않고 상태 검사 주소는 127.0.0.1에만 연다. 컨테이너에서 조판 검사가 성공한 경우 기본 Compose에 전용 프로세스를 추가하는 임시 실행 예는 다음과 같다. `dc`는 기본 설치 문서의 Compose 호출 함수다.

```bash
dc run --rm --no-deps --pull never -T worker-a python -m galpi.report_worker serve
dc exec -T web-a python -m galpi.report_worker status
```

호스트에서는 `python -m galpi.report_worker status`로 같은 상태를 확인한다. 명령은 기관별 사용자 화면과 분리되어 있고 문서명, 사용자, 작업 ID를 출력하지 않는다.

- `online`은 같은 DB에서 최근 15초 이내에 보고서 작업자가 하나 이상 응답했는지 나타낸다. 5초 주기로 갱신한다. 개별 인스턴스 생존이나 조판 성공을 보증하지 않는다.
- `heartbeatAgeSeconds`는 마지막 응답 이후 초, `pending`은 처리 중과 재시도 대기를 포함한 미완료 수, `leased`는 그중 유효한 작업 점유 수, `oldestSeconds`는 가장 오래된 미완료 요청의 경과 초다.
- 종료 코드 0은 정상, 1은 작업자 미응답 또는 300초 이상 지연, 2는 조회 실패다. 조판을 끈 설치에서 1이 나올 수 있으므로 웹 재시작 조건으로 사용하지 않는다. 장애가 해소되면 기존 점유 만료와 재시도 일정을 지켜 작업을 이어간다. 사용자에게 재제출을 요구하지 않는다.
- 격리 시험은 `scripts.galpi_docker_check`에 `--report-monitor --chrome`을 추가해 기본 Compose의 보고서 비활성 상태와 일반 웹 동작을 함께 확인한다.

## 선택 모델

기능별 전용 디렉터리를 준비하고 다음 환경변수에 물리적 절대 경로를 지정해 내보낸다. 승인된 매체에서 별도 반입한 파일의 라이선스와 SHA-256을 독립 기록과 대조한다. 앱이 읽고 실행할 수 있도록 준비한 복사본을 읽기 전용으로 연결한다. 일반 개발 환경, 사용자 홈, 캐시, 비밀값이 있는 디렉터리는 연결하지 않는다. 경로에 따옴표나 쉼표를 쓰지 않는다.

| 기능 | 환경변수 | 필요한 내용 |
|---|---|---|
| 한글 OCR | `GALPI_OCR_RUNTIME` | 이미지와 같은 Linux·CPU·Python 3.12 환경에서 준비한 전용 가상환경. 이미지 안의 `/opt/ocr/bin/python`으로 실행돼야 한다. 저장소의 `ci/wheels/ocr.txt`와 해시가 일치하는 오프라인 휠을 사용한다. |
| 한글 OCR | `GALPI_OCR_WEIGHTS` | `ocr-models.sha256`의 파일 이름 세 개를 바로 아래에 둔다. RapidOCR의 탐지 모델은 가상환경에 포함한다. |
| CPU 임베딩 | `GALPI_EMBED_RUNTIME` | 이미지와 호환되는 전용 Python 패키지 디렉터리. Torch 2.11.0 CPU, Transformers 5.8.0과 호환 의존성을 포함한다. 이 경로가 앱의 Python 패키지 검색 순서에 추가되므로 전체 내용을 코드로 승인한다. |
| CPU 임베딩 | `GALPI_EMBED_WEIGHTS` | 앱의 `galpi/core/nemotron.json`에 고정된 Nemotron 3 Embed 1B BF16 파일과 하위 경로를 보존한다. |

```bash
python3 galpi_docker_document.py --image "$image" ocr
python3 galpi_docker_document.py --image "$image" embed
```

- `ocr`은 모델 해시와 한글 합성 PNG 및 스캔 PDF의 인식 결과를 검사한다. 표 셀 추출 품질은 별도 시험 대상이다.
- `embed`는 웹 모듈 로딩, 모델 해시, 2,048차원 정규화 벡터와 두 합성 질의의 첫 검색 결과를 확인한다. 검색 품질과 여러 프로세스의 총 메모리는 별도 측정한다. 검사 한도는 컨테이너당 CPU 2개와 메모리 3,600 MiB다. 다른 검사는 1,500 MiB를 사용한다.

검사에 성공한 기능만 기존 Compose 명령에 추가한다. 예를 들어 두 모델을 함께 사용하려면 실행 환경 파일의 `CHATNEXT_EMBEDDING=lexical`을 제거하고 다음처럼 구성을 검사한다. OCR만 사용한다면 키워드 검색 설정을 그대로 두고 임베딩 파일을 제외한다.

```bash
docker compose --env-file images.env -f compose.yaml \
  -f document-ocr.yaml -f document-embed.yaml config --quiet
```

실행과 교체 시에도 같은 추가 파일을 사용한다. 모델 변경 후에는 기존 자료의 색인 상태와 검색 결과를 확인한다. 임베딩을 해제하려면 임베딩 파일을 제외하고 키워드 검색 설정을 복원한다. 옵션 변경 후 관련 컨테이너를 다시 생성한다.
