SHELL := /bin/bash
.DEFAULT_GOAL := install-quick
TEST_DB ?= bash scripts/isolated_postgres.sh
PY := .venv/bin/python
QA := .venv-qa/bin
SEM := .venv-semgrep/bin/semgrep
TOOLS := output/qa
CHECK := env -i HOME="$(HOME)" PATH="$(CURDIR)/.venv/bin:$(PATH)" LANG=C.UTF-8 PLAYWRIGHT_BROWSERS_PATH="$(if $(PLAYWRIGHT_BROWSERS_PATH),$(PLAYWRIGHT_BROWSERS_PATH),$(HOME)/.cache/ms-playwright)" PYTHONDONTWRITEBYTECODE=1 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2
.PHONY: install-quick test-quick install build lint typecheck test test-e2e security sbom verify offline release-check release-prepare deploy release-finish

RELEASE := python3 scripts/galpi_release.py
BUMP ?= auto
PUBLISH := $(if $(filter 1,$(GALPI_RELEASE_PUSH)),--push,)

release-check:
	$(RELEASE) check

release-prepare:
	$(RELEASE) prepare --bump "$(BUMP)"

deploy:
	$(RELEASE) deploy --script "$(GALPI_DEPLOY_SCRIPT)" --bump "$(BUMP)" $(PUBLISH)

release-finish:
	$(RELEASE) finish $(PUBLISH)

install-quick:
	python3.12 -m venv .venv
	$(PY) -m pip install -r requirements.lock
	$(PY) -m pip check
	python3.12 -m venv .venv-qa
	$(QA)/pip install $$(grep -E '^(ruff|vulture)==' requirements-qa.txt)
	npm ci --ignore-scripts

test-quick:
	$(CHECK) $(TEST_DB) $(PY) -m pytest -q -rs tests/test_galpi_release.py tests/backend/test_operations.py tests/backend/test_scan_jobs.py tests/backend/test_archive_ocr.py tests/core/test_inkling.py tests/galpi/test_models.py tests/galpi/test_accounts.py tests/backend/test_boundary_contracts.py
	node --test scripts/*_check.mjs scripts/reference_markdown.mjs

install:
	python3.12 -m venv .venv
	$(PY) -m pip install -r requirements.lock coverage==7.18.0
	$(PY) -m pip check
	python3.12 -m venv .venv-qa
	$(QA)/pip install -r requirements-qa.txt
	python3.12 -m venv .venv-semgrep
	.venv-semgrep/bin/pip install semgrep==1.189.0
	npm ci --ignore-scripts
	$(PY) -m playwright install chromium --only-shell

build:
	GALPI_ONEDIT_VERSION=2.0.2 npm run build -- --base /work/

lint:
	$(QA)/ruff check galpi scripts tests
	node_modules/.bin/eslint web scripts/*.mjs vite.config.mjs
	$(PY) scripts/inventory.py
	$(QA)/vulture galpi --min-confidence 90

typecheck:
	node_modules/.bin/tsc --noEmit
	$(PY) scripts/typing_check.py

test:
	test -f dist/onedit.json
	mkdir -p $(TOOLS)
	$(CHECK) COVERAGE_FILE=$(TOOLS)/.coverage $(TEST_DB) $(PY) -m coverage run -m pytest -q -rs
	COVERAGE_FILE=$(TOOLS)/.coverage $(PY) -m coverage json -o $(TOOLS)/coverage.json
	COVERAGE_FILE=$(TOOLS)/.coverage $(PY) -m coverage report --format=total --fail-under=89
	node --test scripts/*_check.mjs scripts/reference_markdown.mjs

test-e2e:
	$(CHECK) $(TEST_DB) $(PY) -m scripts.galpi_browser_smoke

security:
	mkdir -p $(TOOLS)
	$(QA)/bandit -r galpi scripts -f json -o $(TOOLS)/bandit.json --exit-zero
	$(PY) scripts/bandit_check.py
	$(SEM) scan --no-git-ignore --disable-version-check --metrics=off --error --config ci/semgrep.yml --json -o $(TOOLS)/semgrep.json galpi scripts web
	gitleaks git --config .gitleaks.toml --no-banner --redact=100 .
	$(QA)/pip-audit --disable-pip --no-deps -r requirements.lock -f json -o $(TOOLS)/pip-audit.json
	npm audit --json > $(TOOLS)/npm-audit.json

sbom:
	mkdir -p $(TOOLS)/sbom
	$(PY) scripts/inventory.py
	cp $(TOOLS)/npm-licenses.json $(TOOLS)/sbom/
	$(QA)/cyclonedx-py environment --output-reproducible --gather-license-texts -o $(TOOLS)/sbom/python.cdx.json $(PY)
	npm sbom --sbom-format cyclonedx > $(TOOLS)/sbom/npm.cdx.json
	cp .onedit/current/runtime/SBOM.cdx.json $(TOOLS)/sbom/onedit.cdx.json

offline: build sbom
	bash scripts/offline.sh

verify: build lint typecheck test test-e2e security sbom
