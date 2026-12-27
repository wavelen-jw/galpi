# 네이버웍스 일반용 전용 계정 시험

기본 시험 주소는 `https://galpi.localhost:18443`입니다. 갈피 회원 웹과 온편집(`https://editor.galpi.localhost:18443`)을 같은 시험 서버의 루프백 포트에서 제공합니다. 시험 서버를 시작한 동안에만 접속할 수 있습니다.

**Developer Console에 등록할 시험용 Redirect URL**

```text
https://galpi.localhost:18443/work/collections/works/callback
```

[일반용 구성원 인증](https://developers.worksmobile.com/kr/docs/auth-oauth)의 Authorization Code Flow와 [메일 읽기 권한](https://developers.worksmobile.com/kr/docs/mail) `mail.read`만 사용합니다. 앱 등록값과 실제 콜백 주소는 끝 슬래시까지 일치해야 합니다. 로컬 HTTPS 시험은 이 주소로 실시했습니다. 일반용 Developer Console에서 이 로컬 주소 등록이 허용되는지와 실제 앱 인증 성공 여부는 전용 계정으로 확인해야 합니다.

기존에 안내한 `https://chat.govpress.cloud/work/collections/works/callback`은 운영 도메인에 배포했을 때의 주소입니다. 이 시험에서는 운영 도메인이나 운영 DB에 연결하지 않습니다.

## 시험 서버 준비

[갈피 설치](INSTALL.md)와 [온편집 공동편집 키트 준비](../galpi/SHARING.md#공동편집-키트-준비)에 따라 Python 3.12 가상환경, `requirements.lock`, `requirements-link.txt`, Node.js 22, 같은 키트로 만든 웹 빌드와 `onedit-link-workspace.tar.gz`를 준비합니다. Linux에서 PostgreSQL 16, pgvector, pg_trgm, OpenSSL이 필요합니다. 자동 확인은 Chrome을 사용합니다. 전용 시험 서버에는 실사용자 메일함이나 운영 설정을 복사하지 않습니다.

### 1. 앱 등록 전에 확인할 수 있는 항목

공동편집 키트 준비 단계에서 사용한 `KIT`와 `BUILD`를 유지하고 저장소 루트에서 실행합니다. 실행기는 웹 빌드의 온편집 버전·앱·SDK와 공동편집 서버 압축 파일의 SHA-256을 검증합니다. 서로 다른 키트가 섞이면 서버를 시작하지 않습니다. PostgreSQL은 TCP 연결을 만들지 않고 실행할 때마다 임시 디렉터리에서 초기화합니다. 기존 설치의 전환 검사는 [1차부터 필요한 SQL](HWPX-COLLECTION.md#기존-postgresql-설치-전환)을 임시 스키마에 순서대로 실행해 기존 제출 이력이 남는지 확인합니다.

```bash
bash scripts/isolated_postgres.sh .venv/bin/python -m pytest -q \
  tests/galpi/test_collection_works_setup.py tests/galpi/test_collection_works_login.py \
  tests/galpi/test_collection_mail.py::test_upgrade_existing_postgres_with_active_phase_one_collection
bash scripts/isolated_postgres.sh .venv/bin/python -m scripts.galpi_works_trial smoke \
  --dist "$BUILD/dist" --archive "$KIT/onedit-link-workspace.tar.gz"
```

`smoke`는 로컬에서만 합성 인증 서버를 생성합니다. Chrome에서 갈피 가입, 로그인, 네이버웍스 모의 인증, HTTPS 콜백, 연결 해제를 실행하고 자동 종료합니다. 인증 창과 원래 창의 연결이 끊긴 경우와 새 탭에서 재시작한 뒤 이전 창이 늦게 돌아온 경우도 검사합니다. 결과의 `live_provider`는 `NOT_RUN`입니다. 실제 등록정보는 읽지 않습니다. [47개 기관과 합성 HWPX 전체 시연 검사](HWPX-COLLECTION.md#격리-검증-재현)도 별도 계정 없이 실행할 수 있습니다.

### 2. 시험 앱 등록정보 입력

전용 시험 앱의 **Client ID와 Client Secret은 서버의 비공개 대화형 터미널에서만** 입력합니다. 채팅, 셸 명령 인자, 환경변수, 로그, 녹화 세션에 넣지 않습니다. 예시 명령에는 비밀값이 없습니다.

```bash
.venv/bin/python -m scripts.galpi_works_setup configure
.venv/bin/python -m scripts.galpi_works_setup status
```

- 두 입력칸 모두 표시되지 않습니다. 숨김 입력을 지원하지 않는 세션에서는 등록을 중단합니다.
- 사용자 전용 `~/.config/galpi-works-trial/`에 설정 파일 `works.json`을 권한 0600으로 저장합니다. 최초 실행에 토큰 암호화 키를 생성하며 재등록해도 기존 키를 보존합니다. 등록 실패, 손상된 파일 또는 호스트 불일치 시 기존 값을 임의로 교체하지 않습니다. 파일과 백업은 DB와 분리해 보호합니다.
- 시험 실행기는 `GALPI_COLLECTION_WORKS_FILE`을 위 경로로 직접 지정합니다. 별도 시험용 갈피 프로세스에는 같은 셸에서 `source ~/.config/galpi-works-trial/activate.sh`로 경로만 설정할 수 있습니다.
- `status`는 서비스가 실제 사용하는 로더로 경로·권한·주소·암호화 동작을 검사합니다. 앱 ID·Secret·키·토큰은 출력하지 않습니다. 제공사에는 접속하지 않으므로 설정이 정상이어도 실계정 연결은 미확인으로 표시됩니다.

### 3. 실계정 시험용 웹 실행

```bash
bash scripts/isolated_postgres.sh .venv/bin/python -m scripts.galpi_works_trial serve \
  --dist "$BUILD/dist" --archive "$KIT/onedit-link-workspace.tar.gz"
```

`serve`는 등록한 시험 앱을 사용합니다. 사용자가 브라우저에서 직접 연결하기 전에는 네이버웍스에 인증을 시도하지 않습니다. 시험 중에는 다음 절차를 따릅니다.

1. 원격 서버라면 브라우저가 있는 기기에서 별도 터미널로 `ssh -N -L 127.0.0.1:18443:127.0.0.1:18443 SERVER`를 실행합니다. `SERVER`는 접속 가능한 시험 서버의 SSH 이름입니다. SSH 연결은 시험이 끝날 때까지 유지합니다.
2. 시험 서버 터미널에 표시된 **인증서 공개키 핀**으로 이번 실행에서 생성한 시험 인증서만 신뢰하는 별도 Chrome 프로필을 엽니다. Linux에서는 아래처럼 실행합니다. `PIN`은 매번 새로 표시되는 공개키 지문입니다. 개인용 Chrome 프로필을 쓰거나 전체 HTTPS 인증 검증을 끄지 않습니다.

   ```bash
   google-chrome --user-data-dir="$(mktemp -d)" \
     --ignore-certificate-errors-spki-list="PIN" https://galpi.localhost:18443/
   ```

3. 서버 터미널에만 표시된 임시 갈피 가입 코드로 시험용 이름과 가상 이메일을 사용해 가입합니다. **자료 취합 → 보낸 메일에서 회신 모으기**을 누르고 일반용 네이버웍스의 전용 시험 계정으로 직접 로그인합니다. 시험 메일함에는 합성 HWPX 자료만 둡니다. 메일 선택 화면과 첨부 확인은 전용 시험 메일함에서만 실행합니다.
4. 로그인 후 열린 **보낸 요청 메일 선택**에서 준비해 둔 합성 요청을 고릅니다. 제목·기관·기한·HWPX를 확인한 뒤 **취합 시작**을 누르면 기존 회신부터 자동으로 확인합니다. 기존 취합에서는 **요청 메일 연결**을 사용합니다. 이후 도착한 합성 회신은 자동 확인 또는 **메일 확인**으로 반영합니다. 이 도구는 메일을 발송하지 않습니다.
5. **기관 상세 → 작성본으로 보완**에서 원문과 작성본을 확인하고 **작성본에 적용**합니다. 원래 링크로 온편집에 참여해 20명을 25명으로 고치고 **수정 제출**합니다. 현황판의 반영 기관 수가 유지되고 이전 제출본과 새 제출본이 각각 열리는지 확인합니다.
6. **취합 목록 → 네이버웍스 연결됨 · 관리 → 연결 해제**를 누릅니다. 제공사 권한 해제 실패 안내가 나오면 해당 시험 계정의 앱 권한도 확인합니다. 창을 닫고 임시 브라우저 프로필을 정리합니다. 시험 서버 터미널에서 Ctrl+C를 누르면 시험 DB, 작성본 및 임시 서버 인증서를 정리합니다. 입력한 앱 설정과 암호화 키는 재사용할 수 있습니다.

## 감사에 로그인 성공이 보이는데 인증이 반복될 때

네이버웍스 로그인 이후 브라우저가 갈피에 인가 코드를 전달해야 갈피가 메일 읽기 권한을 받을 수 있습니다. 비밀번호 입력을 반복하기 전에 다음을 확인합니다.

1. Developer Console에서 **API → ClientApp → 시험에 사용할 앱**을 엽니다. 그 앱의 구성원 계정 인증 Redirect URL과 OAuth Scopes의 `mail.read`를 확인합니다. 같은 조직 안에서도 앱별로 설정이 다를 수 있습니다.
2. 다음 명령을 별도 비공개 터미널에서 실행하고 그 앱의 Client ID만 숨김 입력합니다. 등록값을 바꾸거나 네이버웍스에 접속하지 않고 일치 여부만 출력합니다.

   ```bash
   .venv/bin/python -m scripts.galpi_works_setup match
   ```

3. 불일치하면 `configure`로 **같은 앱**의 Client ID와 Client Secret을 다시 입력합니다. 암호화 키는 유지됩니다. 시험 서버는 다음 연결 요청에서 설정을 다시 읽습니다. 기존 앱의 연결과 메일 동기화 상태는 새 앱으로 넘어가지 않습니다.
4. 이전 인증 창을 닫고 갈피에서 **인증 다시 시작**을 누릅니다. 새 탭에서 승인을 마친 뒤 **네이버웍스 연결됨**을 확인합니다. 이전 인증 요청은 재사용하지 않습니다.

운영 진단이 켜져 있으면 인증 요청 생성은 `teams.works_connect.POST`, 인가 코드 접수는 `web.works_callback.GET`의 200, 갈피 로그인 확인과 권한 저장 성공은 `web.works_callback.POST`의 204로 남습니다. GET이 없으면 브라우저가 갈피로 돌아왔는지부터 확인합니다. 인증 주소, 코드, 쿠키, 토큰, 네트워크 기록 파일은 공유하지 않습니다.

## 다른 시험 도메인과 정부용 전환

Developer Console에서 로컬 주소를 허용하지 않는 경우에는 공인 HTTPS를 제공하는 별도 시험용 갈피 회원 웹의 실제 호스트가 필요합니다. 그 웹의 `GALPI_ONEDIT_HOST_ORIGIN` 뒤에 `/work/collections/works/callback`을 붙여 등록합니다. 설정 도구의 `configure`와 `status`에 같은 `--origin`과 별도 `--directory`를 지정합니다. 해당 디렉터리의 `activate.sh`를 시험 웹의 실행 셸에서 적용합니다. 콜백 요청의 쿼리·쿠키와 인증 응답이 프록시 로그나 추적 서비스에 남지 않도록 합니다. 로컬 전용 실행기와 다른 호스트의 설정은 분리합니다.

정부용 온AI·행정망과 공공기관용은 별개입니다. 정부용 규격은 미확인입니다. [인증·메일 주소 교체 및 권한 경계](HWPX-COLLECTION.md#조회와-인증-경계)를 참고하세요.
