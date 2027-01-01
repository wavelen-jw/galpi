# Docker용 PostgreSQL 16과 동시점 복구

기존 단일 서버나 기관이 제공하는 별도 DB에는 이 구성이 필요하지 않다. 이 선택 구성은 전용 내부망에서 PostgreSQL 16 한 대와 pgvector 확장을 사용한다. 물리 복제, 자동 승격, 디스크 이중화는 별도로 준비한다.

## 구동 및 복원 조건

DB는 UID와 GID 999로 실행한다. 기존 볼륨의 소유권과 로컬 소켓 인증을 먼저 확인한다. 상태 검사는 지정한 DB에서 읽기 전용 트랜잭션이 기본이면 실패한다. 이 검사는 복제 지연이나 기존 주 서버의 격리를 판정하지 않는다.

백업과 복원에서 정상 종료 상태를 검사하고 페이지 체크섬이 활성화된 DB에는 `pg_checksums --check`를 수행한다. 비활성 상태인 구형 DB에는 페이지 검사가 적용되지 않는다. 복원 전에 두 자료 영역의 볼륨 표식 형식과 SHA-256 이름으로 저장된 첨부의 내용을 확인한다. 과거 백업은 백업 때 기록한 이미지와 함께 보관한다.

## 최초 설치

[기본 설치](README.md)의 이미지와 환경 파일, 전용 내부망, 앱 데이터 볼륨을 준비한다. DB 데이터 전용 볼륨은 앱·Link 볼륨과 분리한다. 기본 Docker 컨텍스트의 로컬 엔진, 별도 마운트 옵션이 없는 명명된 볼륨만 지원한다.

- GALPI_DB_IMAGE는 승인해 미리 적재한 pgvector/pgvector PostgreSQL 16 이미지의 로컬 참조다. 운영 중 태그를 다른 이미지로 변경하지 않는다.
- GALPI_DB_ENV는 소유자만 읽는 절대 경로 파일이다. POSTGRES_USER, POSTGRES_PASSWORD, POSTGRES_DB를 지정하고 앱에 전달하지 않는다. DB 호스트 포트를 공개하지 않는다. 내부망에서 앱은 PGHOST=db와 전용 실행 계정을 쓴다. 환경 파일은 패키지에 포함하지 않는다.
- 한 호스트에서 일반 연결 96개를 가정해 DB 한도는 140개다. 추가 인스턴스, 전용 연결과 관리자 여유는 실제 구성에서 다시 계산한다. 상태 점검은 TCP 연결 준비를 확인한다. 별도 계정 권한과 스키마는 앱 시작 후 확인한다.

반입본 루트에서 사용하는 예다. 조합에 따라 Link나 문서 처리 설정 파일도 함께 지정한다. 비어 있는 신규 볼륨에서만 초기화를 한 번 허용한다. 기존 설치나 복원 시에는 아래 초기화 단계를 건너뛴다.

```bash
set -eu
umask 077
export GALPI_DB_VOLUME=galpi-pg16
export GALPI_DB_ENV=/etc/galpi/postgres.env
test "$(docker network inspect -f '{{.Internal}}' "$GALPI_NETWORK")" = true
dc_db() {
  docker compose -p galpi --env-file "$PWD/images.env" \
    -f "$PWD/release/compose.yaml" -f "$PWD/release/db.yaml" "$@"
}
dc_db config --quiet
docker volume create "$GALPI_DB_VOLUME"
export GALPI_DB_BOOTSTRAP=1
dc_db up -d --pull never --no-build --wait db
export GALPI_DB_BOOTSTRAP=0
dc_db up -d --pull never --no-build --wait db
dc_db exec -T db sh -ec 'exec psql -X -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' <<'SQL'
CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public;
CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public;
SELECT '[1,2]'::vector <-> '[1,2]'::vector;
SQL
```

거리 0을 확인하고 기본 설치 절차에서 업무·보관 두 스키마와 별도의 권한 제한 계정을 준비한다. 이후 dc_db에 모든 역할을 지정하거나 전체를 기동한다. pgvector 설치만으로 임베딩 모델이 자동으로 실행되지는 않는다. 새 데이터 디렉터리는 페이지 체크섬을 켠다. 비밀번호 파일을 바꿔도 기존 DB 역할 암호는 자동으로 바뀌지 않는다.

## 정지 백업

복원 도구는 원본과 같은 PG16 이미지 ID를 요구한다. DB와 파일이 한 설치에 속하고 모든 쓰기가 멈춘 시점에만 사용한다. 별도 오브젝트 마운트·DB 테이블스페이스·외부 WAL·심볼릭 링크와 특수 파일은 지원하지 않는다. Link를 사용한다면 양쪽 명령에 반드시 --link-volume으로 영구 볼륨을 지정한다. 중계 소켓과 임시 인증 전달용 볼륨은 백업하지 않는다.

이 백업에는 DB 전체의 로그인 세션, 연결 자격증명과 사용자 원문, Link 비공개 설정이 남는다. 이미지 반입본과 분리된 접근 제한·암호화 저장소에서 보관하고 검증 중에도 파일이 바뀌지 않도록 한다. 이관이나 권한 분리가 필요하면 별도 저장본 중심의 galpi.pg_backup 절차를 사용한다.

1. 사용자 접속을 차단하고 진행 중 작업·문서 편집·미결 사용량을 확인한다. 웹, 작업자, 정기 작업과 Link를 먼저 정상 종료한다. 다른 프로세스에서도 DB·파일 쓰기를 막는다.
2. DB를 정상 종료하고 같은 구성으로 dc_db down을 실행한다. 앱·DB·Link 영구 볼륨은 외부 볼륨으로 보존한다. 다른 프로젝트에서 마운트하거나 원본을 재시작하지 않는다.
3. 아래 명령의 BACKUP은 존재하지 않는 새 경로다. 저장소의 스크립트를 직접 실행할 때는 release/galpi_docker_db.py 대신 scripts/galpi_docker_db.py를 사용한다.

```bash
python3 release/galpi_docker_db.py snapshot --image "$GALPI_DB_IMAGE" \
  --db-volume "$GALPI_DB_VOLUME" --data-volume "$GALPI_VOLUME" --out "$BACKUP"
```

성공 시 출력한 SHA256 값을 백업과 다른 신뢰 가능한 승인 기록에 남긴다. 실패하면 불완전한 디렉터리를 격리한다. 복구 가능한 백업으로 간주하지 않는다.

## 새 볼륨에서 검증

```bash
python3 release/galpi_docker_db.py verify --source "$BACKUP" --sha256 "$APPROVED_SHA"
python3 release/galpi_docker_db.py restore --image "$GALPI_DB_IMAGE" \
  --source "$BACKUP" --sha256 "$APPROVED_SHA" \
  --db-volume galpi-pg16-recovered --data-volume galpi-data-recovered
```

복원본은 원래 설치와 분리된 망과 프로젝트에서만 기동한다. 원래 DB나 파일을 덮어쓰지 않는다. 검증한 아카이브와 파일 내용·소유권을 대조하며 중도 실패한 새 볼륨은 격리한다. 출력한 새 볼륨명을 설정하고 GALPI_DB_BOOTSTRAP=0을 유지한다. 먼저 DB를 기동해 체크섬과 벡터 조회, 앱 계정의 두 스키마 접근을 확인한다. 그다음 실제 업무를 재개하기 전에 사용자 원본·세션 무효화·권한 회수와 삭제 내역, 만료 및 재동의, 미결 과금, 공동편집 판본을 대조한다. 원본과 복원본에서 정기 작업이나 외부 호출이 동시에 실행되지 않도록 한다.
