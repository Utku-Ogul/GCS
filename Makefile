# GCS — tüm proje için tek komut noktası.
#   QGC masaüstü uygulaması: CMake (sürümler config/versions.env)
#   Web GCS / Parça Yapılandırıcı: uv + configurator/pyproject.toml (kesin sürümler configurator/uv.lock)
# `make` ya da `make help` hedefleri listeler.

SHELL := /bin/bash
CFG   := configurator
UV    := $(shell command -v uv 2>/dev/null)
PY    := $(CFG)/.venv/bin/python

.DEFAULT_GOAL := help
.PHONY: version version-check release-patch release-minor release-major help setup setup-dev test test-fast run sitl lock lock-check audit qgc qgc-debug qgc-clean qgc-run ardupilot clean

help:  ## Bu yardım
	@grep -hE '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  \033[1m%-12s\033[0m %s\n", $$1, $$2}'

# ------------------------------------------------------------------ web GCS (Python)
setup:  ## Python ortamını uv.lock'taki KESİN sürümlerle kur (configurator/.venv)
ifdef UV
	cd $(CFG) && uv sync --frozen
else
	@echo "uv yok -> pip ile requirements-dev.txt kuruluyor (öneri: curl -LsSf https://astral.sh/uv/install.sh | sh)"
	python3 -m venv $(CFG)/.venv && $(CFG)/.venv/bin/pip install -q -r $(CFG)/requirements-dev.txt
endif

setup-dev:  ## setup + güvenlik tarama araçları (pip-audit, bandit)
	cd $(CFG) && uv sync --frozen --group dev

test: setup  ## Tüm testler (SITL gerektirenler SITL yoksa atlanır)
	cd $(CFG) && .venv/bin/python -m pytest -q

test-fast: setup  ## Fuzz testi hariç hızlı testler
	cd $(CFG) && .venv/bin/python -m pytest -q --ignore=tests/test_fuzz_api.py

run: setup  ## Web GCS'yi başlat: http://127.0.0.1:8080
	./scripts/configurator.sh

sitl:  ## ArduPilot SITL (copter) başlat
	./scripts/sitl.sh copter

lock:  ## Bağımlılıkları aralıklar içinde yeniden çöz, uv.lock + requirements*.txt üret
	cd $(CFG) && uv lock --upgrade && $(MAKE) -C .. requirements

lock-check:  ## uv.lock pyproject.toml ile uyumlu mu? (CI)
	cd $(CFG) && uv lock --check

.PHONY: requirements
requirements:
	cd $(CFG) && { echo '# uv.lock dosyasından üretildi — elle değiştirmeyin; `make lock` ile yenileyin.'; \
	  echo '# Kurulum (uv yoksa):  python3 -m venv .venv && .venv/bin/pip install -r requirements.txt'; \
	  uv export --frozen --no-hashes --no-header --no-default-groups --no-emit-project; } > requirements.txt
	cd $(CFG) && { echo '# uv.lock dosyasından üretildi — elle değiştirmeyin; `make lock` ile yenileyin.'; \
	  echo '# Testler için (uv yoksa):  .venv/bin/pip install -r requirements-dev.txt'; echo '-r requirements.txt'; \
	  uv export --frozen --no-hashes --no-header --only-group test --no-emit-project; } > requirements-dev.txt

audit: setup-dev  ## Bilinen açık taraması (pip-audit) + kod taraması (bandit)
	cd $(CFG) && .venv/bin/pip-audit -r requirements.txt && .venv/bin/bandit -q -ll -r app -c pyproject.toml

# ------------------------------------------------------------------ versioning (VERSION, CHANGELOG.md, git tags)
version:  ## Show the version and git build string
	@python3 scripts/version.py show

version-check:  ## Check VERSION / pyproject.toml / uv.lock / CHANGELOG.md agree
	@python3 scripts/version.py check

release-patch: test  ## Bug-fix release: x.y.Z+1 (tests, commit, tag; push yourself)
	python3 scripts/version.py bump patch

release-minor: test  ## Feature release: x.Y+1.0
	python3 scripts/version.py bump minor

release-major: test  ## Breaking release: X+1.0.0
	python3 scripts/version.py bump major

# ------------------------------------------------------------------ QGC masaüstü (C++/CMake)
qgc:  ## QGC tabanlı masaüstü GCS'yi derle (Release)
	./scripts/build.sh

qgc-debug:  ## Debug derleme
	./scripts/build.sh --debug

qgc-clean:  ## build/ temizleyip baştan derle
	./scripts/build.sh --clean

qgc-run:  ## Masaüstü GCS'yi çalıştır
	./scripts/run.sh

ardupilot:  ## ArduPilot indir + SITL derle (sürüm: config/versions.env)
	./scripts/setup_ardupilot.sh copter

clean:  ## Python önbellekleri (ortam ve derleme çıktısı korunur)
	find . -path ./external -prune -o -name __pycache__ -type d -exec rm -rf {} + ; rm -rf $(CFG)/.hypothesis $(CFG)/.pytest_cache
