# 갈피 서식 채우기 빌드

[이용 흐름과 권한](../../docs/FORM-AGENT.md)을 참고하세요. 이 디렉터리는 기존 체험실의 PC 작업기를 갈피 회원 화면에 통합한 소스입니다. 독립 공개 서버를 실행하지 않습니다.

1. 갈피 빌드가 사용하는 온편집 배포본과 SDK를 준비합니다. 본 화면과 서식 작업기에 동일한 GALPI_ONEDIT_DEV_KIT 선택을 사용합니다.
2. 격리된 빌드 환경에는 해시 검증된 Pyodide 0.28.3, lxml과 Pillow를 output/form-lab/vendor/pyodide-0.28.3에 복사합니다. 외부 접속이 승인된 준비 환경에서는 아래 첫 명령으로 파일을 확보할 수 있습니다. 빌드는 누락된 파일을 자동으로 가져오지 않습니다.
3. 갈피 빌드 시 dist/forms를 함께 생성합니다. 작업기와 런타임은 서식 화면에서만 로드합니다. 회원 API는 갈피 인증과 모델별 권한을 적용합니다. 초대·체험 경로는 별도 권한과 만료 조건을 확인합니다.
4. 기존 회원 DB의 갈피 스키마에 scripts/galpi_forms_upgrade.sql을 트랜잭션으로 한 번 적용합니다. 신규 설치는 galpi/postgres.sql에 포함됩니다. 기존 개인 서식과 취합 자료를 일괄 복사하지 않습니다. 요청별 연결 정보와 기관 정책은 기존 settings에 저장합니다.

```sh
python3 scripts/form_lab/bundle.py --fetch
node_modules/.bin/tsc --noEmit
node_modules/.bin/tsc -p scripts/form_lab --noEmit
node_modules/.bin/vite build --base /work/
bash scripts/isolated_postgres.sh .venv/bin/python -m pytest -q tests/galpi/test_form_agent.py tests/galpi/test_form_intake.py tests/galpi/test_collection_directory.py scripts/form_lab
node --experimental-strip-types --test tests/galpi/layout_proposal.test.mjs scripts/form_lab/browser/metafile.test.mjs
```

자동 검사는 합성 자료로 수행합니다. 공개 서식과 기관 문서의 일괄 재생은 별도 격리된 로컬 자료를 사용합니다. 실제 모델 검증에는 전송을 허용한 합성 자료만 사용하세요.
