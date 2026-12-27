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
