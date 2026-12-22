# GCS — single entry point for the whole project.
#   QGC desktop application: CMake (versions in config/versions.env)
#   Web GCS / Parts Configurator: uv + configurator/pyproject.toml (exact versions in configurator/uv.lock)
# `make` or `make help` lists the targets.

SHELL := /bin/bash
CFG   := configurator
UV    := $(shell command -v uv 2>/dev/null)
PY    := $(CFG)/.venv/bin/python

.DEFAULT_GOAL := help
.PHONY: version version-check release-patch release-minor release-major help setup setup-dev test test-fast test-unit test-web coverage private-check hooks run sitl lock lock-check audit package measure qgc qgc-debug qgc-clean qgc-run ardupilot clean

help:  ## This help
	@grep -hE '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  \033[1m%-12s\033[0m %s\n", $$1, $$2}'

# ------------------------------------------------------------------ web GCS (Python)
setup:  ## Install the Python environment with the EXACT versions from uv.lock (configurator/.venv)
ifdef UV
	cd $(CFG) && uv sync --frozen
else
	@echo "no uv -> installing requirements-dev.txt with pip (recommended: curl -LsSf https://astral.sh/uv/install.sh | sh)"
	python3 -m venv $(CFG)/.venv && $(CFG)/.venv/bin/pip install -q -r $(CFG)/requirements-dev.txt
endif

setup-dev:  ## setup + security scanners (pip-audit, bandit)
	cd $(CFG) && uv sync --frozen --group dev

test: setup  ## All tests (those that need SITL are skipped without it)
	cd $(CFG) && .venv/bin/python -m pytest -q

test-fast: setup  ## Fast tests, without the fuzz test
	cd $(CFG) && .venv/bin/python -m pytest -q --ignore=tests/test_fuzz_api.py

test-unit: setup  ## Unit tests only (no simulator, network or hardware)
	cd $(CFG) && .venv/bin/python -m pytest -q tests/unit

test-web:  ## Unit tests of the browser code (needs Node.js 22.15 or newer)
	cd $(CFG)/tests/web && npm ci --silent --no-audit --no-fund && npm test

coverage: setup  ## All Python tests with a line and branch coverage report
	cd $(CFG) && .venv/bin/python -m pytest -q --cov --cov-report=term-missing

private-check:  ## Look for keys, e-mail addresses, recordings... in the files and the commits not yet on main
	python3 scripts/check_private.py origin/main..HEAD

hooks:  ## Check for private data and run the unit and browser tests before every git push (this clone only)
	git config core.hooksPath .githooks

run: setup  ## Start the web GCS: http://127.0.0.1:8080
	./scripts/configurator.sh

sitl:  ## Start ArduPilot SITL (copter)
	./scripts/sitl.sh copter

lock:  ## Re-resolve dependencies within their ranges, write uv.lock + requirements*.txt
	cd $(CFG) && uv lock --upgrade && $(MAKE) -C .. requirements

lock-check:  ## Does uv.lock match pyproject.toml? (CI)
	cd $(CFG) && uv lock --check

.PHONY: requirements
requirements:
	cd $(CFG) && { echo '# Generated from uv.lock — do not edit by hand; refresh with `make lock`.'; \
	  echo '# Install (without uv):  python3 -m venv .venv && .venv/bin/pip install -r requirements.txt'; \
	  uv export --frozen --no-hashes --no-header --no-default-groups --no-emit-project; } > requirements.txt
	cd $(CFG) && { echo '# Generated from uv.lock — do not edit by hand; refresh with `make lock`.'; \
	  echo '# For the tests (without uv):  .venv/bin/pip install -r requirements-dev.txt'; echo '-r requirements.txt'; \
	  uv export --frozen --no-hashes --no-header --only-group test --no-emit-project; } > requirements-dev.txt

audit: setup-dev  ## Known vulnerability scan (pip-audit) + code scan (bandit)
	cd $(CFG) && .venv/bin/pip-audit -r requirements.txt && .venv/bin/bandit -q -ll -r app -c pyproject.toml

# ------------------------------------------------------------------ end-user package (Windows: scripts/package.ps1)
package:  ## Build the package that needs no Python: configurator/dist/GCS-<version>-linux-x86_64.tar.gz
	cd $(CFG) && export UV_PROJECT_ENVIRONMENT=dist/venv && \
	  uv sync --frozen --no-default-groups --group package --python 3.13 --managed-python && dist/venv/bin/python tools/build_package.py

measure:  ## Start-up time, memory, threads and CPU of the built package
	cd $(CFG) && dist/venv/bin/python tools/measure.py dist/GCS-$$(cat ../VERSION)-linux-x86_64/gcs --package dist/GCS-$$(cat ../VERSION)-linux-x86_64.tar.gz

# ------------------------------------------------------------------ versioning (VERSION, CHANGELOG.md, git tags)
version:  ## Show the version and git build string
	@python3 scripts/version.py show

version-check:  ## Check VERSION / pyproject.toml / uv.lock / CHANGELOG.md agree
	@python3 scripts/version.py check

release-patch: test  ## Bug-fix release: x.y.Z+1 (tests, commit on a release branch; then open a pull request)
	python3 scripts/version.py bump patch

release-minor: test  ## Feature release: x.Y+1.0
	python3 scripts/version.py bump minor

release-major: test  ## Breaking release: X+1.0.0
	python3 scripts/version.py bump major

# ------------------------------------------------------------------ QGC desktop (C++/CMake)
qgc:  ## Build the QGC-based desktop GCS (Release)
	./scripts/build.sh

qgc-debug:  ## Debug build
	./scripts/build.sh --debug

qgc-clean:  ## Clean build/ and build from scratch
	./scripts/build.sh --clean

qgc-run:  ## Run the desktop GCS
	./scripts/run.sh

ardupilot:  ## Download ArduPilot + build SITL (version: config/versions.env)
	./scripts/setup_ardupilot.sh copter

clean:  ## Python caches (environment and build output are kept)
	find . -path ./external -prune -o -name __pycache__ -type d -exec rm -rf {} + ; rm -rf $(CFG)/.hypothesis $(CFG)/.pytest_cache
