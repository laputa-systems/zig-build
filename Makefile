export TMPDIR := $(CURDIR)/.work/tmp
export BUILDLIB_CACHE := $(TMPDIR)/buildlib
PYTHON := env -u BUILDLIB_SRC -u PYTHONPATH sh bootstrap/buildlib-run -- -B
OWNERSHIP_SCORE_OUT ?= .work/tmp/ownership-score
QUALIFIED_LOCK ?= $(CURDIR)/qualified.lock.json
OUT_DIR ?= $(CURDIR)/dist/release
TARGET ?= $(shell uname -m)-linux-musl

.PHONY: build build-stage1 clean fetch lint package qualify qualify-extracted repro test ownership-test ownership-checker-test ownership-score verify release-check
.DEFAULT_GOAL := build

build:
	mkdir -p "$(TMPDIR)"
	$(PYTHON) scripts/build.py "$(LLVM_RELEASE_DIR)" "$(LLVM_PRODUCER_REVISION)" "$(ZIG_MAXRSS)"

build-stage1:
	mkdir -p "$(TMPDIR)"
	$(PYTHON) scripts/build.py "$(LLVM_RELEASE_DIR)" "$(LLVM_PRODUCER_REVISION)" "$(ZIG_MAXRSS)" --stage1-only

fetch:
	mkdir -p "$(TMPDIR)"
	$(PYTHON) scripts/fetch.py

lint:
	mkdir -p "$(TMPDIR)"
	PYTHONPYCACHEPREFIX="$(TMPDIR)/pycache" $(PYTHON) -m py_compile scripts/*.py
	shellcheck -S warning tests/*.sh tests/qual/extracted/*.sh

package:
	$(PYTHON) scripts/package.py package "$(BUILD_DIR)" "$(OUT_DIR)"

verify:
	$(PYTHON) scripts/package.py verify "$(BUILD_DIR)" "$(OUT_DIR)"

qualify-extracted:
	$(PYTHON) scripts/package.py qualify-extracted "$(BUILD_DIR)" "$(OUT_DIR)"

qualify:
	QUALIFY_DEBUGGER="$(DEBUGGER)" QUALIFY_TARGET="$(TARGET)" $(PYTHON) scripts/package.py qualify "$(BUILD_DIR)" "$(OUT_DIR)"

repro:
	$(PYTHON) scripts/package.py repro "$(BUILD_DIR)" "$(REPRO_BUILD_DIR)"

clean:
	$(PYTHON) scripts/package.py clean "$(BUILD_DIR)" ""

test:
	mkdir -p "$(TMPDIR)"
	$(PYTHON) scripts/test_inputs.py

ownership-test:
	mkdir -p "$(TMPDIR)"
	$(PYTHON) -m unittest discover -s spike/ownership/air
	$(PYTHON) -m unittest discover -s spike/ownership/score

ownership-checker-test:
	mkdir -p "$(TMPDIR)"
	cd spike/ownership/checker && ZIG_LOCAL_CACHE_DIR="$(TMPDIR)/ownership-checker/local-cache" ZIG_GLOBAL_CACHE_DIR="$(TMPDIR)/ownership-checker/global-cache" zig build test --summary all

ownership-score:
	@test -n "$(OWNERSHIP_ZIG)$(OWNERSHIP_REPLAY)" || { echo 'ownership-score: set OWNERSHIP_ZIG to the ownership-export compiler, or OWNERSHIP_REPLAY to a capture directory' >&2; exit 2; }
	mkdir -p "$(TMPDIR)"
	$(PYTHON) spike/ownership/score/score.py $(if $(OWNERSHIP_ZIG),--compiler "$(OWNERSHIP_ZIG)") $(if $(OWNERSHIP_REPLAY),--replay "$(OWNERSHIP_REPLAY)") --out "$(OWNERSHIP_SCORE_OUT)" $(OWNERSHIP_SCORE_ARGS)

release-check:
	$(PYTHON) scripts/release.py "$(DIST)" "$(QUALIFIED_LOCK)"
