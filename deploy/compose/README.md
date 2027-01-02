# 갈피 Docker 폐쇄망 반입과 교체

기존 회원 DB는 웹 전환 전에 이관 묶음의 `CONNECTORS.md`에 따라 백업하고 갱신한다. `galpi_connectors_upgrade.sql`과 `connectors.sql`을 같은 디렉터리에 유지하고 `-v flat_bundle=1`을 사용한다. 외부 PostgreSQL도 동일하다.

이 구성은 한 Linux Docker 호스트에 웹 2개, 문서 작업자 2개, 정기 작업 후보 2개와 HAProxy 1개를 둔다. 기존 단일 서버와 Kubernetes 구성은 독립적으로 사용할 수 있다. 호스트 전체 장애, DB 이중화, 볼륨 복제 및 공동편집 서버 장애는 별도 대응이 필요하다.

## 버전별 Trivy 검사 비교

패키지 생성과 독립적으로 `python3 scripts/trivy_compare.py 이전검사폴더 현재검사폴더`를 실행한다.
각 폴더에는 전체 패키지 목록을 포함한 Trivy JSON v2 보고서가 필요하다.
앱·DB·Link·프록시의 이미지 검사 결과는 각각 `app.json`, `db.json`, `link.json`, `proxy.json`으로 둔다.
같은 구성의 npm 잠금 파일과 Python 고정 목록을 모아 개발 의존성까지 검사한 파일시스템 결과는 `deps.json`으로 둔다.
동일한 검사 옵션과 취약점 DB로 양쪽을 비교하고 이미지 ID와 DB 갱신 시각을 함께 기록한다.
이미지 태그나 설치 버전 변경만으로 같은 패키지의 동일 경고를 신규로 집계하지 않는다.
종료 코드 1은 심각·높음 신규 항목, 심각으로 상향 또는 수정 버전 추가를 뜻한다.
2는 보고서 누락이나 검사 범위 축소 등 비교 오류다. 0이어도 기존 경고와 패키지 버전 변동을 검토한다.
경고가 사라졌다면 구성 요소 제거와 보안 수정 여부를 구분한다.

## 준비망에서 DB와 프록시 이미지 갱신

소스 루트에서 빈 디렉터리를 빌드 문맥으로 사용한다. 기반 이미지의 지문은 고정한다. 배포판 저장소의 보안 업데이트는 시점에 따라 달라지므로 매번 결과 이미지 ID를 기록하고 검사한다.

```bash
context=$(mktemp -d)
docker build -f deploy/compose/db.Dockerfile -t galpi-db:review "$context"
docker build -f deploy/compose/proxy.Dockerfile -t galpi-proxy:review "$context"
rmdir "$context"
```

검증할 때 `scripts.galpi_docker_check`에 `--db galpi-db:review --proxy galpi-proxy:review`를 지정한다. 기존 설치의 이미지 참조는 자동으로 변경되지 않는다.

## 반입 범위

- 준비망에서 갈피·온편집 개인 편집기와 HAProxy 이미지를 만든 뒤 tar, 검사기, 설치 절차, 승인 기록을 옮긴다. 아래 예는 갈피 2.8.11, 온편집 2.2.24, Linux amd64, Docker Engine 29와 Compose 2.40 기준이다. 동일한 CPU, 이미지 저장 방식과 Compose 기능(특히 pre_stop과 raw env_file)을 확인한다. Python 3.10 이상이 필요하다.
- 대상 호스트에 Docker와 Compose, Python, 저장소와 HTTPS 종단이 필요하다. 별도 DB 또는 선택 구성의 PostgreSQL 16을 사용한다. 사내 DNS·인증서·내부 모델·공동편집 Link 서버·OCR 및 임베딩 모델은 별도로 승인한다. 앱 이미지에 기존 DB나 사용자 파일, 업무 설정, 비밀값을 넣지 않는다.
- 전용 내부망과 외부 통신 차단 정책을 먼저 구성한다. 아래 예는 그 망에 연결된 DB와 HTTPS 프록시만 사용한다. 앱에서 외부 네트워크를 추가하면 격리 조건이 달라진다. 호스트의 DNS 전달·방화벽·레지스트리 정책도 따로 점검한다.

## 1. 준비망

### 버전별 시험용 ZIP 자동 생성

기존 개발·단일 서버 실행 절차와 분리했다. 버전 변경을 커밋한 뒤 같은 명령을 실행하면 로컬 HEAD만 추출해 웹과 이미지를 새로 빌드한다. 작업트리의 dist, .onedit, 설정과 데이터는 가져오지 않는다. 추적 파일이 변경됐거나 버전·키트 지문이 맞지 않으면 중단한다. ZIP 파일명은 갈피 버전, 온편집 버전과 커밋을 포함한다. 동일 이름의 결과를 덮어쓰지 않는다. 별도 자동 배포나 Git 훅은 없다.

준비 환경은 Python 3.12, Node 22와 npm 10, Git, Docker, Gitleaks, Syft를 사용한다. KIT는 승인한 단일 온편집 키트 디렉터리, FORMS는 검증된 서식용 Pyodide 파일 디렉터리다. NPM_CACHE에는 잠금 파일에 맞는 패키지를 미리 준비한다. PROXY_ID와 DB_ID는 로컬에서 확인한 HAProxy와 pgvector PostgreSQL 16의 전체 이미지 ID를 쓴다. 준비망의 Docker 빌드는 캐시가 없으면 기반 이미지 및 apt와 pip 저장소 접근이 필요하다. 준비망 접근 권한과 반입 대상의 망 차단은 별개다.

```bash
.venv/bin/python scripts/qa_memory.py .venv/bin/python -m scripts.galpi_docker_release \
  --kit "$KIT" --forms "$FORMS" --npm-cache "$NPM_CACHE" \
  --proxy-image "$PROXY_ID" --db-image "$DB_ID" --output output/docker-test
```

생성기는 이미지 권한 검사, HWPX 취합, 앱·웹·Docker 도구와 증빙의 비밀값 검사, 네 이미지의 구성품 목록 생성, tar와 ZIP 재검증을 수행한다. 승인된 Trivy DB가 있으면 --trivy-cache 경로로 높음·심각 등급 보고서를 추가한다. 결과를 검토해 반입 여부를 따로 결정한다. 생략 시 build.json에 NOT_RUN을 남긴다. 시험 후 정리는 이번에 생성한 고유 태그와 사본만 대상으로 한다.

ZIP과 별도 경로로 전달받은 신뢰할 수 있는 SHA-256을 먼저 대조한다. 새 전용 디렉터리에 풀고 sha256sum -c SHA256SUMS로 구성품을 대조한 뒤 2단계를 따른다. 단순히 매체에 동봉된 해시만으로 출처를 판단할 수 없다. 적재 뒤 추가 구성을 사용할 때는 release의 DB.md, link.md, document.md를 따른다. 모델·기관 설정·DB 백업은 ZIP에 포함하지 않는다.

### 기존 두 이미지 수동 생성

깨끗한 전용 작업트리에서 설치 안내에 따라 버전이 일치하는 온편집 키트와 서식 런타임을 준비하고 웹을 빌드한다. dist와 .onedit은 Git 커밋에 포함되지 않으므로 별도로 출처를 검사한다. 실제 반입본은 패키지 갱신과 이미지 검사를 마친 승인본을 쓴다.

```bash
set -eu
umask 077
test -z "$(git status --porcelain)"
rev=$(git rev-parse HEAD)
kit=2.2.24
cmp dist/onedit.json ".onedit/releases/$kit/release.json"
GALPI_ONEDIT_DEV_KIT=$kit .venv/bin/python -m scripts.form_lab.bundle --check-dist dist/forms
mkdir -p output
docker build --build-arg ONEDIT_VERSION="$kit" --label org.opencontainers.image.revision="$rev" -t "galpi:$rev" .
proxy=haproxy@sha256:8599e41b8a250dbec0e12c70f3a824cd3e447354aacc0083c27cfbec8cd0bcf5
docker pull "$proxy"
python3 scripts/galpi_docker_bundle.py pack --revision "$rev" --image "galpi:$rev" \
  --proxy-image "$proxy" --output "output/galpi-$rev.tar"
sha256sum scripts/galpi_docker_bundle.py "output/galpi-$rev.tar"
```

갈피와 프록시를 로컬 이미지 ID로 저장하고 실행 구성과 LICENSE.md 등 허용한 파일만 묶는다. tar와 독립 검사기 두 파일의 SHA-256은 **반입 매체와 별도의 승인 기록**에 남긴다. 두 이미지의 구성품 목록(SBOM), 온편집 runtime/SBOM.cdx.json, SDK 및 런타임 고지, 웹 의존성 목록과 필요한 라이선스·검사 결과를 별도 반입 목록에 포함한다. 검사기는 비밀값 검사나 출처 승인 자체를 대체하지 않는다.

## 2. 폐쇄망에서 검사와 적재

개인 전용 새 작업 디렉터리에서 실행한다. 아래 CHECKER_SHA와 BUNDLE_SHA는 별도 승인 기록에서, BUNDLE은 수신한 tar 경로에서 지정한다. 신뢰할 수 있는 로컬 Docker 엔진을 사용한다. 반입 작업을 동시에 실행하지 않는다.

```bash
set -eu
umask 077
printf '%s  galpi_docker_bundle.py\n' "${CHECKER_SHA:?}" | sha256sum -c -
python3 galpi_docker_bundle.py verify --bundle "${BUNDLE:?}" --sha256 "${BUNDLE_SHA:?}"
python3 galpi_docker_bundle.py load --bundle "$BUNDLE" --sha256 "$BUNDLE_SHA" \
  --dest release > images.env
```

verify는 Docker 없이 외부 해시, 구성 파일과 이미지별 해시, 파일 종류와 태그를 확인한다. load는 다시 검증한 뒤 이미지 ID와 갈피 커밋을 대조하고 이미지별 로컬 전용 태그를 images.env에 쓴다. 기존 release 경로를 덮어쓰지 않는다. 실패하면 기동하지 말고 남은 이미지·디스크 공간을 확인한다. Docker의 이미지 적재는 트랜잭션이 아니다. 작업 중 임시 파일과 이미지 저장 공간을 별도로 확보한다.

## 3. 기존 데이터 연결 또는 신규 초기화

- 전용 내부 브리지와 초기화된 외부 볼륨을 준비한다. 아래 주소는 예시이며 실제 망과 겹치지 않게 정한다. 다른 프로젝트의 볼륨을 재사용하지 않는다. DB와 신뢰할 HTTPS 프록시도 같은 망에 연결한다. 호스트 포트를 발행하지 않는다. 프록시는 두 HTTPS Origin의 원래 Host를 유지하며 gateway:8080으로 전달하고 WebSocket과 스트리밍을 허용한다. 이 경로는 TLS 종료 뒤의 전용 HTTP 구간이다. 접근 통제된 신뢰망에서만 사용한다.
- runtime.env는 절대 경로의 별도 파일로, 권한은 0600이다. 따옴표 없이 한 줄에 한 KEY=value를 쓴다. GALPI_ONEDIT_HOST_ORIGIN과 GALPI_ONEDIT_EDITOR_ORIGIN은 서로 다른 HTTPS 주소다. PGHOST, PGDATABASE, PGUSER 및 DB 인증을 준비한다. 실제 접속에는 전용 저권한 계정과 보호된 패스워드 파일을 사용한다. 파일 기반 비밀값이나 CA는 별도 읽기 전용 마운트가 필요하다. DB 초기화 계정은 앱에 주지 않는다.
- CHATNEXT_EMBEDDING=lexical은 키워드 검색용이다. 초기에는 외부 API 키·검색 URL과 내부 모델 설정을 모두 제외하고 GALPI_REPORT_WORKER=0으로 둔다. 기본 Compose는 조판을 끈다. Chromium 보호 환경과 한글 문서 취합을 해당 환경에서 확인한 뒤 document-report.yaml로 작업자의 조판을 활성화한다. 내부 인증과 메일 전달을 검증하기 전 일반 사용자에게 개방하지 않는다.
- 업무도구 묶음은 꺼져 있고, DB 풀 4 × 저장소 2 × 신구 최대 12개 프로세스로 일반 연결 96개를 예약한다. 전용 세션 잠금과 관리 연결은 별도로 남긴다. DB 승격 시 세션 잠금과 이전 주 DB의 격리 절차를 먼저 확인한다.

```bash
export GALPI_NETWORK=galpi-internal GALPI_VOLUME=galpi-data
export GALPI_GATEWAY_IP=172.30.47.250 GALPI_POOL_BUDGET=96
export GALPI_RUNTIME_ENV=/etc/galpi/runtime.env
# 아래 두 생성 명령은 새 환경에서만 실행한다.
docker network create --internal --subnet 172.30.47.0/24 "$GALPI_NETWORK"
docker volume create "$GALPI_VOLUME"
```

신규 설치에 한해 DB 관리자가 pg_trgm을 public 스키마에 설치한다. UID 10001 전용 /data에서 초기화하고 발급 코드는 터미널에서만 확인한다. 기존 설치라면 생성과 초기화를 건너뛰고 백업·복원, DB 스키마, 파일과 볼륨 표식을 대조한다.

```bash
test "$(docker network inspect -f '{{.Internal}}' "$GALPI_NETWORK")" = true
docker volume inspect "$GALPI_VOLUME" >/dev/null
image=$(sed -n 's/^GALPI_IMAGE=//p' images.env)
init_galpi() {
  docker run --rm -it --pull never --network "$GALPI_NETWORK" \
    --mount "type=volume,source=$GALPI_VOLUME,target=/data" --env-file /etc/galpi/owner.env \
    --cap-drop ALL --security-opt no-new-privileges "$image" python -m "$@"
}
init_galpi galpi.standalone
init_galpi galpi.pg_primary /data/galpi/work --initialize galpi_work01
init_galpi galpi.pg_primary /data/galpi/preview --initialize galpi_guest01
```

소유자 설정은 초기화에만 쓴다. 별도 실행 계정에 DB 연결과 임시 테이블, 두 스키마 사용, 해당 테이블 읽기·쓰기와 시퀀스 사용·조회 권한을 부여한다. 운영 기록을 사용할 경우 galpi_work01_ops 스키마를 실행 계정 소유로 미리 만든다. 계정에 DB 전체 생성 권한을 주지 않는다.

## 4. 시작과 점검

```bash
# 매번 네트워크, 볼륨, 이미지 ID와 환경 파일을 대조한 후 실행한다.
test "$(docker network inspect -f '{{.Internal}}' "$GALPI_NETWORK")" = true
docker volume inspect "$GALPI_VOLUME" >/dev/null
unset GALPI_IMAGE GALPI_PROXY_IMAGE GALPI_LINK_IMAGE GALPI_DB_IMAGE
dc() { docker compose -p galpi --env-file "$PWD/images.env" -f "$PWD/release/compose.yaml" "$@"; }
dc config --quiet
dc up -d --no-build --pull never --wait
dc ps
```

문서 작업자와 정기 작업 후보는 자기 컨테이너의 127.0.0.1에서만 상태 확인 요청을 받는다. 웹이 중단된 직후 Docker가 그 주소를 다른 컨테이너에 할당하면 HAProxy가 이전 주소를 계속 확인할 수 있다. 작업자가 같은 포트에서 외부의 준비 상태 요청에 성공을 반환하면 사용자 요청도 그 주소로 전달된다. 작업자 점검은 해당 컨테이너 내부에서 실행한다. 기존 설치에서는 기본 Compose와 선택한 조판 구성을 함께 갱신한 후 작업자와 정기 작업 후보를 한 대씩 교체한다.

격리된 개발 시험은 `python -m scripts.galpi_docker_check`의 이미지 지정 옵션과 함께 `--persistent --chrome --reuse-web-ip`를 사용한다. 임시 내부망에서 중단한 웹 주소를 작업자에게 넘겨 로컬 준비 상태와 외부 연결 거부를 구분하고 기존 세션을 연속 네 번 확인한다. 첫 실패 시 검증을 중단한다. 배포 환경의 주소를 고정할 필요는 없다.

전체 환경과 비밀값이 출력되는 config 출력은 보관하지 않는다. 모든 역할의 /health/ready가 정상이고 scheduler 두 곳 중 정확히 한 곳에서만 /health/scheduler가 200이어야 한다. 대기 후보는 503이다. DB·저장소 불통 시 준비 점검이 실패한다. unhealthy 표시 자체로 Compose가 컨테이너를 재시작하지는 않는다. HAProxy는 준비된 웹에만 전달하며 요청을 자동 재전송하지 않는다. 급작스러운 중단은 연결 오류가 발생할 수 있다. 로그인, 세션, 업로드, 다운로드 해시, 익명 접근 거부, 내부 AI 비활성 상태와 외부 통신 차단을 확인한다.

## 5. 교체와 복귀

승인된 직전 이미지와 설정, 정합성이 맞는 DB·파일 백업을 유지한다. 변경 중 쓰기와 공동편집을 통제한다. 새 디렉터리에서 2단계를 반복한다. 같은 프로젝트명·망·볼륨과 호환되는 스키마인지 확인하고 다음과 같이 한쪽씩 교체한다.

```bash
dc up -d --no-build --pull never --wait web-a worker-a scheduler-a
# 정상 웹 양쪽과 단일 담당을 확인한 다음 진행한다.
dc up -d --no-build --pull never --wait web-b worker-b scheduler-b
```

이미지 태그를 바꾸기만 해서는 실행 중인 컨테이너가 교체되지 않는다. HAProxy는 주소 변경을 DNS로 재확인한다. 프록시 이미지·구성·마운트 경로가 바뀌면 별도 점검 시간에 gateway도 교체한다. 단일 프록시 교체 중 연결이 끊길 수 있다. 계획 종료 시에는 먼저 새 요청을 막고 진행 중인 작업을 확인한다. Compose의 종료 훅은 강제 종료 때 실행되지 않는다.

호환되는 코드만 복귀할 경우 직전 디렉터리의 images.env와 구성을 사용해 같은 순서로 실행한다. 스키마·권한이 달라졌으면 자동 복귀하지 않는다. 전환 이후 쓰기와 회수·삭제 내역을 대조하고 별도 환경에서 복원한다. 볼륨 삭제와 전체 Docker 정리를 하지 않는다.

## 격리 인수 시험

저장소 루트에서 테스트 전용 로컬 이미지, PostgreSQL 16 pgvector 이미지와 기존 Chrome 시험 환경을 사용한다. 실제 수신한 compose.yaml을 지정할 수 있다. 두 빌드는 같은 스키마와 설정 계약을 지원해야 한다.

```bash
.venv/bin/python scripts/qa_memory.py .venv/bin/python -m scripts.galpi_docker_check \
  --image "$NEW_IMAGE" --previous "$OLD_IMAGE" --proxy "$PROXY_IMAGE" \
  --compose "$RECEIVED/compose.yaml" --chrome
```

검사는 새 내부 브리지, 임시 DB와 전용 볼륨에서만 합성 계정·파일을 생성한다. 모델을 호출하지 않는다. 시험용 초기화 코드는 실행 이미지에 포함되지 않는다. 기본 Docker 컨텍스트의 Linux 브리지 주소에 호스트가 직접 접근할 수 있어야 Chrome 검사도 가능하다.


### 네 이미지 복합 장애와 정지 복구

자동 생성한 ZIP에서 적재한 images.env와 release를 사용한다. 아래 명령은 소스 저장소에서 실행한다. 안내서의 설치용 볼륨이나 환경 파일은 참조하지 않는다.

```bash
(
  set -a
  . "$RECEIVED/images.env"
  set +a
  .venv/bin/python scripts/qa_memory.py .venv/bin/python -m scripts.galpi_docker_check \
    --compose "$RECEIVED/release/compose.yaml" --image "$GALPI_IMAGE" \
    --proxy "$GALPI_PROXY_IMAGE" --db "$GALPI_DB_IMAGE" --link-image "$GALPI_LINK_IMAGE" \
    --persistent --restore --chrome
)
```

실제 Chrome에서 소유자와 초대 사용자가 편집하고 v2를 저장한다. 첨부 볼륨 표식을 숨겨 준비 점검이 거부되는지 확인하고 웹 한 곳, 작업자 한 곳, 정기 작업 담당, DB와 Link를 강제 종료한다. DB와 Link를 재기동하고 원래 표식을 복원한 뒤 남은 웹을 통한 읽기, 저장본 두 버전의 ID와 해시, 초대 링크 재접속을 대조한다. 전체 정지 백업을 새 볼륨에 복원해 같은 검사를 반복하고 마지막으로 단일 서버 기본 명령으로 확인한다. 실제 디스크 손상, 연속 쓰기 중 무손실, DB 자동 승격이나 독립 호스트 장애를 입증하는 시험은 아니다.
