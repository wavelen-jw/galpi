SHELL := /bin/bash
.DEFAULT_GOAL := install-quick
TEST_DB ?= bash scripts/isolated_postgres.sh
PY := .venv/bin/python
QA := .venv-qa/bin
SEM := .venv-semgrep/bin/semgrep
TOOLS := output/qa
CHECK := env -i HOME="$(HOME)" PATH="$(CURDIR)/.venv/bin:$(PATH)" LANG=C.UTF-8 PLAYWRIGHT_BROWSERS_PATH="$(if $(PLAYWRIGHT_BROWSERS_PATH),$(PLAYWRIGHT_BROWSERS_PATH),$(HOME)/.cache/ms-playwright)" PYTHONDONTWRITEBYTECODE=1 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2
.PHONY: install-python install-security security-audits bandit semgrep audit-python audit-node typecheck-python inventory secrets test-python-quick test-js install-quick test-quick install build lint typecheck test test-e2e security sbom verify offline release-check release-prepare deploy release-finish image-security wheel-locks

RELEASE := python3 scripts/galpi_release.py
BUMP ?= auto
PUBLISH := $(if $(filter 1,$(GALPI_RELEASE_PUSH)),--push,)

release-check:
	$(RELEASE) check

release-prepare:
	$(RELEASE) prepare --bump "$(BUMP)"

GALPI_CANDIDATE ?= $(dir $(GALPI_DEPLOY_SCRIPT))
.PHONY: release-preflight
release-preflight:
	$(PY) -m scripts.release_preflight "$(GALPI_CANDIDATE)"

deploy:
	$(RELEASE) deploy --candidate "$(GALPI_CANDIDATE)" --script "$(GALPI_DEPLOY_SCRIPT)" --bump "$(BUMP)" $(PUBLISH)

release-finish:
	$(RELEASE) finish $(PUBLISH)

install-python:
	python3.12 -m venv .venv
	$(PY) -m pip install --only-binary=:all: --require-hashes -r ci/wheels/host.txt
	$(PY) -m pip check

install-quick: install-python
	python3.12 -m venv .venv-qa
	$(QA)/pip install $$(grep -E '^(ruff|vulture)==' requirements-qa.txt)
	npm ci --ignore-scripts

test-quick: test-python-quick test-js

test-python-quick: test-accounts test-boundaries

.PHONY: test-accounts test-boundaries
test-accounts:
	$(CHECK) $(TEST_DB) $(PY) -m pytest -q -rs tests/galpi/test_models.py tests/galpi/test_accounts.py

test-boundaries:
	$(CHECK) $(TEST_DB) $(PY) -m pytest -q -rs tests/test_galpi_release.py tests/backend/test_operations.py tests/backend/test_scan_jobs.py tests/backend/test_archive_ocr.py tests/core/test_inkling.py tests/backend/test_boundary_contracts.py tests/test_security_limits.py tests/test_bandit_check.py tests/test_security_reports.py tests/test_weekly_safety.py

test-js:
	node --test scripts/*_check.mjs scripts/reference_markdown.mjs scripts/form_lab/*.test.mjs scripts/form_lab/browser/*.test.mjs tests/galpi/layout_proposal.test.mjs

install-security:
	python3.12 -m venv .venv
	$(PY) -m pip install --only-binary=:all: --require-hashes -r ci/wheels/host.txt
	$(PY) -m pip install coverage==7.18.0
	$(PY) -m pip check
	python3.12 -m venv .venv-qa
	$(QA)/pip install -r requirements-qa.txt
	python3.12 -m venv .venv-semgrep
	.venv-semgrep/bin/pip install semgrep==1.189.0
	npm ci --ignore-scripts

install: install-security
	$(PY) -m playwright install chromium --only-shell

.PHONY: forms-runtime-check forms-runtime-install forms-runtime-fetch test-forms-runtime
FORMS_RUNTIME := python3 -B scripts/form_lab/bundle.py

forms-runtime-check:
	$(FORMS_RUNTIME) --check

forms-runtime-install:
	@test -n "$$FORMS_RUNTIME_DIR" || { echo "Specify FORMS_RUNTIME_DIR=/path/to/pyodide-0.28.3" >&2; exit 2; }
	$(FORMS_RUNTIME) --install "$$FORMS_RUNTIME_DIR"

forms-runtime-fetch:
	$(FORMS_RUNTIME) --prepare

test-forms-runtime:
	python3 -B -m unittest tests.test_form_runtime

build:
	GALPI_ONEDIT_VERSION=2.0.2 npm run build -- --base /work/

inventory:
	$(PY) scripts/inventory.py

lint: inventory
	$(QA)/ruff check galpi scripts tests
	node_modules/.bin/eslint web scripts/form_lab scripts/*.mjs vite.config.mjs
	$(QA)/vulture galpi --min-confidence 90

typecheck: typecheck-python
	node_modules/.bin/tsc --noEmit
	node_modules/.bin/tsc -p scripts/form_lab --noEmit

typecheck-python:
	$(PY) scripts/typing_check.py

test:
	test -f dist/onedit.json
	mkdir -p $(TOOLS)
	$(CHECK) COVERAGE_FILE=$(TOOLS)/.coverage $(TEST_DB) $(PY) -m coverage run -m pytest -q -rs
	COVERAGE_FILE=$(TOOLS)/.coverage $(PY) -m coverage json -o $(TOOLS)/coverage.json
	COVERAGE_FILE=$(TOOLS)/.coverage $(PY) -m coverage report --format=total --fail-under=89
	$(MAKE) test-js

test-e2e:
	$(CHECK) $(TEST_DB) $(PY) -m scripts.galpi_browser_smoke

secrets:
	gitleaks git --config .gitleaks.toml --no-banner --redact=100 .

security: secrets security-audits

security-audits: wheel-locks bandit semgrep audit-python audit-node

bandit:
	mkdir -p $(TOOLS)
	$(QA)/bandit -r galpi scripts -f json -o $(TOOLS)/bandit.json --exit-zero
	$(PY) scripts/bandit_check.py

wheel-locks:
	$(PY) scripts/security_reports.py locks

image-security:
	$(PY) scripts/security_reports.py images "$(PREVIOUS_REPORT)" "$(CANDIDATE_REPORT)"

semgrep:
	mkdir -p $(TOOLS)
	$(PY) scripts/security_reports.py sources > $(TOOLS)/policy-files
	mapfile -d '' -t files < $(TOOLS)/policy-files && \
	  $(SEM) scan --no-git-ignore --disable-version-check --metrics=off --error --config ci/semgrep.yml --json -o $(TOOLS)/semgrep.json "$${files[@]}"
	$(PY) scripts/security_reports.py policy $(TOOLS)/semgrep.json

audit-python:
	mkdir -p $(TOOLS)
	$(QA)/pip-audit --disable-pip --no-deps -r requirements.lock -f json -o $(TOOLS)/pip-audit.json

audit-node:
	mkdir -p $(TOOLS)
	npm audit --json > $(TOOLS)/npm-audit.json

sbom: inventory
	mkdir -p $(TOOLS)/sbom
	cp $(TOOLS)/npm-licenses.json $(TOOLS)/sbom/
	$(QA)/cyclonedx-py environment --output-reproducible --gather-license-texts -o $(TOOLS)/sbom/python.cdx.json $(PY)
	npm sbom --sbom-format cyclonedx > $(TOOLS)/sbom/npm.cdx.json
	cp .onedit/current/runtime/SBOM.cdx.json $(TOOLS)/sbom/onedit.cdx.json

offline: build sbom
	bash scripts/offline.sh

verify: build lint typecheck-python test test-e2e security sbom
