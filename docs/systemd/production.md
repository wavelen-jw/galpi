# 갈피 운영 서비스와 개발 작업 분리

운영과 개발이 한 서버를 쓸 때는 웹, 공동편집, PostgreSQL을 시스템 서비스로 등록하고 세 서비스 모두 전용 `galpi.slice`에 둔다. 셸과 자동 시험은 기존 사용자 그룹에 둔다. 이렇게 하면 개발용 사용자 그룹의 메모리 회수 기준과 종료 대상에서 운영 서비스를 분리할 수 있다. 호스트 전체의 메모리 여유도 함께 확인한다.

## 적용 순서

1. cgroup v2와 systemd 사용 여부를 확인한다. [galpi.slice](galpi.slice)의 예시는 메모리 16GiB 서버에서 사용한 값이다. 운영 세 서비스 합계 기준으로 1.5GiB까지 회수 보호를 요청하고 4GiB부터 회수를 유도하며 5GiB에서 제한한다. 스왑 한도는 1GiB다. 실제 서버와 모델 사용량을 확인한 뒤 조정한다.
2. `galpi.slice`를 `/etc/systemd/system/`에 설치한다. 각 시스템 서비스의 `[Service]`에 `Slice=galpi.slice`와 기존 데이터에 접근 가능한 비특권 `User=`를 지정한다. 실행 경로, 데이터 경로, 인증 설정과 권한을 보존한다. 사용자 서비스의 환경 변수가 자동으로 전달되지 않으므로 시작 전에 설정을 대조한다. 비밀값은 저장소 밖에서 관리한다.
3. 진행 중인 요청과 공동편집 참여자가 없는지 확인한다. 쓰기를 중지하고 DB 덤프와 파일, 공동편집 상태를 백업·검증한다. 이전 서비스의 자동 시작을 해제하고 같은 데이터 경로의 DB가 중복 실행되지 않도록 한다.
4. `systemctl daemon-reload` 후 DB, 공동편집, 웹 순으로 시작하고 부팅 시 시작을 설정한다. 웹의 응답과 공동편집 연결, DB의 테이블별 행 수와 내용 지문, 서비스 계정 및 소속 그룹을 대조한다. 실패하면 새 서비스를 중지하고 기존 실행 설정으로 복귀한다. 전환 후 쓰기가 있으면 백업으로 덮어쓰지 않는다.

## 확인

```sh
systemctl show galpi-web.service galpi-link.service galpi-db.service \
  -p ActiveState -p User -p ControlGroup -p NRestarts
cat /sys/fs/cgroup/galpi.slice/memory.{current,peak,events,pressure}
```

세 서비스의 그룹 경로가 모두 `/galpi.slice/`로 시작해야 한다. `memory.events`의 high, max, oom, oom_kill 증가와 대기율을 함께 본다. 일반적인 웹·공동편집 버전 갱신 시에는 DB를 계속 실행한다.

개발용 브라우저 검사는 `python3 scripts/qa_memory.py 명령어 ...`로 실행한다. 임시 PostgreSQL 검사 스크립트는 이 보호 절차를 포함한다. 종료 코드 75는 메모리 여유 또는 시험 실행 조건을 확인한 뒤 재시도할 대상이다.

## 운영 배포와 버전 관리

운영 전환은 저장소 루트의 **`make deploy`** 로 시작한다. 이 명령이 배포할 커밋을 준비하고 서버별 전환 스크립트를 실행한 뒤 검사에 통과한 커밋에만 주석 태그를 붙인다. 개발 빌드와 GitHub 검사에서는 버전을 확인하기만 한다.

1. 배포할 변경을 검토하고 `main`에 커밋한다. 추적 파일의 미커밋 변경이 남아 있으면 배포가 중단된다. 다른 저장소에서 준비했다면 전체 Git 이력과 태그를 동기화한다.
2. `GALPI_DEPLOY_SCRIPT`에 이번 배포를 위해 검증한 서버 측 Bash 스크립트 경로를 지정한다. 이전 배포의 커밋이나 DB 이관 건수가 고정된 스크립트를 재실행하지 않는다.
3. 아래 명령 중 승인받은 범위에 맞는 하나를 실행한다.

```bash
# 운영 전환과 로컬 태그 생성
make deploy GALPI_DEPLOY_SCRIPT=/path/to/rollout.sh

# GitHub main과 태그 게시까지 승인된 경우
make deploy GALPI_DEPLOY_SCRIPT=/path/to/rollout.sh GALPI_RELEASE_PUSH=1
```

`GALPI_RELEASE_PUSH=1`이면 먼저 원격 태그를 가져오고 준비한 커밋을 `origin/main`에 푸시한다. 운영 검사에 성공하면 이번 태그 하나를 푸시한다. 기존 태그를 이동하거나 강제로 덮어쓰지 않는다. GitHub 검사 완료를 기다려야 하면 먼저 `make release-prepare`로 배포 커밋을 준비하고 해당 커밋을 푸시해 검사를 마친 뒤 위 명령을 실행한다.

### 번호와 변경 이력

첫 배포는 [갈피 2.5.0](../../CHANGELOG.md)으로 시작한다. 이후에는 직전 `vX.Y.Z` 태그 이후 `main`의 커밋 제목에서 가장 큰 변경을 선택한다. 병합은 병합 커밋 제목을 사용한다.

| 커밋 제목 예시 | 자동 적용 | 2.5.0에서 다음 번호 |
| --- | --- | --- |
| `fix: 회신 중복 집계 수정` 등 일반 변경 | patch | 2.5.1 |
| `feat: 제출 현황 추가`, `feat(mail): 회신 필터 추가` | minor | 2.6.0 |
| `feat!:`, `fix(api)!:` 등 호환성이 깨지는 변경 | major | 3.0.0 |

최초 준비 시 `BUMP=major`, `BUMP=minor`, `BUMP=patch`로 직접 지정할 수도 있다. 준비 단계에서 서버, npm 패키지와 잠금 파일의 갈피 번호를 맞추고 `CHANGELOG.md`에 커밋별 제목과 식별자를 기록해 함께 커밋한다. `make release-check`로 일치 여부만 검사할 수 있다.

온편집 키트는 별도로 선택한다. 갈피 버전 갱신으로 온편집 SDK, 런타임, 공동 서버나 핀을 변경하지 않는다. 태그의 생성일과 설명에서 운영 검증 시점, 커밋, 사용한 온편집 버전과 매니페스트 SHA-256을 조회할 수 있다.

```bash
git for-each-ref --sort=-version:refname --count=1 --format='%(refname:short) %(taggerdate:iso8601) %(contents)' 'refs/tags/v*'
```

### 서버 측 전환과 복구

전환 스크립트는 저장소 루트에서 실행된다. `ROOT`는 저장소, `PROD`는 `.chatnext-preview/galpi-production`, `REV`는 준비된 전체 커밋 SHA, `GALPI_VERSION`은 갈피 버전이다. 스크립트는 이 `REV`로 빌드·사전 검증·백업·필요한 DB 이관·전환과 내부 상태 검사를 수행한다. 서버 설정, 인증정보와 백업은 Git에 넣지 않는다.

전환에 성공하면 `$PROD/current`가 새 배포 디렉터리를 가리켜야 한다. 공통 명령은 전환 잠금 `deploy.lock`을 다시 획득하고 다음 항목을 확인한다.

- `revision`이 `REV`와 일치하고 `live-checked`, `verified`가 존재한다.
- `app/galpi/__init__.py`와 저장소의 내용, `app/dist/onedit.json`과 `app/.onedit/current/release.json`이 각각 일치한다. 빌드된 안내 페이지에도 두 버전이 일치한다.
- 배포 디렉터리의 `check_public.py`가 공개 주소, 정적 자산, 인증 및 편집기 접근 검사를 통과한다. 이후 현재 커밋과 배포 대상 및 키트를 다시 확인한다.

전환 전에 실패하면 같은 명령으로 재시도한다. 준비된 버전은 유지한다. 전환 후 외부 검사나 태그 게시에 실패하면 운영 상태를 점검한 뒤 같은 커밋에서 `make release-finish`를 실행한다. 원격 게시도 승인된 경우 `GALPI_RELEASE_PUSH=1`을 붙인다. 이때 전환과 DB 이관을 반복하지 않는다. 이미 태그가 있으면 커밋과 온편집 지문까지 동일한 경우에만 재사용한다.
