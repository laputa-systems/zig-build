export TMPDIR := $(CURDIR)/.work/tmp
export BUILDLIB_CACHE := $(TMPDIR)/buildlib
PYTHON := env -u BUILDLIB_SRC -u PYTHONPATH sh bootstrap/buildlib-run -- -B

.PHONY: build fetch test
.DEFAULT_GOAL := build

build:
	mkdir -p "$(TMPDIR)"
	$(PYTHON) scripts/build.py "$(LLVM_RELEASE_DIR)" "$(LLVM_PRODUCER_REVISION)"

fetch:
	mkdir -p "$(TMPDIR)"
	$(PYTHON) scripts/fetch.py

test:
	mkdir -p "$(TMPDIR)"
	$(PYTHON) scripts/test_inputs.py
