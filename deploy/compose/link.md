# 온편집 Link 추가 구성

공동편집을 사용할 때만 이 구성을 적용한다. 개인 편집기와 Docker 단일 서버에는 필요 없다. 같은 Linux 호스트에서 웹 두 곳이 Link 한 곳의 방을 사용한다. Link 자체와 호스트 전체 장애는 독립된 이중화 대상이다.

## 준비망 빌드

승인된 온편집 작업공간 원본 `onedit-link-workspace.tar.gz`가 들어 있는 디렉터리를 KIT로 지정한다. 실행 중인 작업공간을 이미지에 복사하지 않는다. 갈피 웹과 개인 편집기가 같은 온편집 버전으로 이미 빌드돼 있어야 한다. 아래 예는 소스 저장소 루트 기준이다.

```bash
python3 -m scripts.galpi_docker_link --kit "${KIT:?}" --version 2.2.24 \
  --base "${GALPI_IMAGE:?}" --image "${GALPI_LINK_IMAGE:?}"
```

빌드 도구는 저장소에서 해당 버전의 서버와 런타임 목록 지문을 확인하고 압축을 푼 뒤 내부 파일을 다시 검사한다. Docker 빌드도 웹의 SDK 지문과 개인 편집기 버전을 확인한다. 갈피 이미지에서 버전과 지문만 읽는다. 빌드 전에 link.Dockerfile이 지정한 Node 기반 이미지를 같은 호스트에 준비한다. 실행 이미지에는 갈피 앱과 문서 처리기를 복사하지 않는다. Link 이미지와 구성 파일은 동일 반입본으로 관리한다.

## 반입 후 실행

검사를 마친 반입 디렉터리 안에 `compose.yaml`, `link.yaml`, `link-web.py`가 나란히 있어야 한다. `link-web.py`는 UID 10001에서 읽을 수 있고 운영 관리자만 수정할 수 있어야 한다. 아래 예는 images.env와 release 디렉터리를 둔 설치 안내 기준이다.

1. 기존 갈피의 전용 내부망, DB, 원본 파일 볼륨, HTTPS와 두 Origin 설정을 유지한다. 별도 서버용 GALPI_LINK_PRIVATE, GALPI_LINK_RUNTIME, GALPI_LINK_PEERS를 환경 파일에 주입하지 않는다.
2. images.env의 GALPI_LINK_IMAGE에 승인된 반입 이미지가 지정되었는지 확인한다. 저장 볼륨은 최초 신규 설치에서만 별도 생성한다. 기존 설치에서는 이전 실행에 사용한 볼륨의 이름과 `workspace/private.json` 존재 여부를 먼저 확인한다. 기존 서버에 빈 볼륨을 연결하면 저장한 방의 인증 정보가 일치하지 않는다.
3. 아래 명령에서 선택한 구성 파일과 프로젝트명을 시작·교체·정지 시 모두 유지한다. DB 구성도 사용한다면 `-f "$PWD/release/db.yaml"`을 추가하고 먼저 DB를 준비한다.

```bash
export GALPI_LINK_VOLUME=galpi-link-data
# 최초 신규 설치 전용
docker volume create "$GALPI_LINK_VOLUME"

unset GALPI_LINK_IMAGE
dc_link() {
  docker compose -p galpi --env-file "$PWD/images.env" \
    -f "$PWD/release/compose.yaml" -f "$PWD/release/link.yaml" "$@"
}
export GALPI_LINK_BOOTSTRAP=0
dc_link config --quiet
# 새로 만든 빈 볼륨에서만 다음 한 줄 실행. 기존 설치와 복원에서는 생략한다.
GALPI_LINK_BOOTSTRAP=1 dc_link up -d --no-build --pull never --wait link
# 초기화 허용을 해제한 상태로 다시 기동한다.
dc_link up -d --no-build --pull never --wait link
dc_link up -d --no-build --pull never --wait
dc_link exec -T link node serve.mjs --probe
```

Link는 사용자 네트워크에 연결하지 않는다. 가장 안쪽 서버는 127.0.0.1에만 바인딩한다. 전용 Unix 소켓을 이용해 각 웹 컨테이너 내부의 127.0.0.1로 전달한다. 웹 컨테이너는 Link 방 저장소에 접근하지 않는다. 두 웹의 사용자 인증과 방별 권한 확인은 기존 갈피 경로를 유지한다. 내부 포트 23866은 호스트로 공개하지 않는다.

## 복구 시 확인 사항

- Link의 /data와 /data/workspace, 중계 볼륨 /bridge는 UID 10001, 모드 0700을 사용한다. workspace/private.json은 0600이다. 같은 저장 볼륨에서 한 서버만 실행한다. 로컬 파일 잠금이 지원되는 볼륨이 필요하다.
- 새 요청을 막고 웹·작업자·Link를 모두 정지한 뒤 DB와 갈피 파일, Link 영속 볼륨을 함께 백업한다. 방과 사용자 권한, 폐기·회수 기록을 대조한다. 동일 버전으로 복원하고 담당자와 참가자가 남긴 편집을 다시 연다. 실행 도중 미전송 상태 복구는 보장하지 않는다.
- 프로젝트의 link-bridge 볼륨에는 소켓, 런타임 목록과 비공개 인증 정보의 사본이 있다. 별도 백업에 넣지 않는다. Compose down 뒤에도 남을 수 있다. 사용 종료 시 관련 웹·Link가 모두 중지되었음을 확인하고 해당 프로젝트의 중계 볼륨만 정리한다. 영속 Link 볼륨은 보존한다.
- 버전이 달라지면 기존 작업공간 호환성을 확인할 때까지 새 서버에 쓰기를 허용하지 않는다. 일치하지 않는 지문을 임의로 다시 쓰거나 private.json을 지우지 않는다. 새 프록시와 녹화·로그 설비에 접속 토큰이나 원문이 남지 않도록 한다.
