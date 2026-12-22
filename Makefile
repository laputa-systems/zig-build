export TMPDIR := $(CURDIR)/.work/tmp
XSH ?= sh bootstrap/buildlib-tasks
XSHT ?= sh bootstrap/xsht
QUALIFIED_LOCK ?= $(CURDIR)/qualified.lock.json
OUT_DIR ?= $(CURDIR)/dist/release
TARGET ?= $(shell uname -m)-linux-musl

.PHONY: build build-stage1 clean fetch lint package qualify qualify-extracted repro test verify release-check
.DEFAULT_GOAL := build

build:
	mkdir -p "$(TMPDIR)"
	$(XSH) scripts/build.xsh "$(LLVM_RELEASE_DIR)" "$(LLVM_PRODUCER_REVISION)" "$(ZIG_MAXRSS)"

build-stage1:
	mkdir -p "$(TMPDIR)"
	$(XSH) scripts/build.xsh "$(LLVM_RELEASE_DIR)" "$(LLVM_PRODUCER_REVISION)" "$(ZIG_MAXRSS)" --stage1-only

fetch:
	mkdir -p "$(TMPDIR)"
	$(XSH) scripts/fetch.xsh

lint:
	mkdir -p "$(TMPDIR)"
	$(XSHT) check scripts tests
	shellcheck -S warning tests/*.sh tests/qual/extracted/*.sh

package:
	$(XSH) scripts/package.xsh package "$(BUILD_DIR)" "$(OUT_DIR)"

verify:
	$(XSH) scripts/package.xsh verify "$(BUILD_DIR)" "$(OUT_DIR)"

qualify-extracted:
	$(XSH) scripts/package.xsh qualify-extracted "$(BUILD_DIR)" "$(OUT_DIR)"

qualify:
	QUALIFY_DEBUGGER="$(DEBUGGER)" QUALIFY_TARGET="$(TARGET)" $(XSH) scripts/package.xsh qualify "$(BUILD_DIR)" "$(OUT_DIR)"

repro:
	$(XSH) scripts/package.xsh repro "$(BUILD_DIR)" "$(REPRO_BUILD_DIR)"

clean:
	$(XSH) scripts/package.xsh clean "$(BUILD_DIR)" ""

test:
	mkdir -p "$(TMPDIR)"
	$(XSHT) test

release-check:
	$(XSH) scripts/release.xsh "$(DIST)" "$(QUALIFIED_LOCK)"
