#!/bin/sh
set -eu

prefix=${1:?pass the absolute extracted Zig prefix}
readelf=${2:?pass the absolute path to the SDK llvm-readelf}
version=${3:?pass the expected Zig version}
zig=$prefix/bin/zig
work=$(mktemp -d "${TMPDIR:?set TMPDIR to the campaign scratch directory}/zig-extracted.XXXXXX")
trap 'rm -rf -- "$work"' EXIT
cd "$work"
unset ZIG_LIB_DIR ZIG_LOCAL_CACHE_DIR
export ZIG_GLOBAL_CACHE_DIR="$work/cache"

case "$(uname -s):$(uname -m)" in
    Linux:x86_64)
        arch=x86_64 cross=aarch64 cross_machine=AArch64 platform=linux/amd64
        debian=sha256:ab3b3c8c5159eebfca4376430132d53c4d425f869c765ecbe47177a030da575d
        ;;
    Linux:aarch64)
        arch=aarch64 cross=x86_64 cross_machine=X86-64 platform=linux/arm64
        debian=sha256:65d15c0ac2dd6639a130a05ffaf36b9d60697ef8d07125d79aecaaa9871bc97b
        ;;
    Darwin:arm64) arch=aarch64 cross=x86_64 cross_machine=X86-64 ;;
    *) printf 'no extracted smoke for host %s\n' "$(uname -m)" >&2; exit 1 ;;
esac

cat > fixture.c <<'C'
#include <stdio.h>
int main(void) { return puts("42") < 0; }
C
if [ "$(uname -s)" = Darwin ]; then
    "$zig" cc fixture.c -o fixture-native
    test "$(./fixture-native)" = 42
else
    "$zig" cc -target "$arch-linux-musl" -static fixture.c -o fixture-musl
    test "$(./fixture-musl)" = 42
    "$zig" cc -target "$arch-linux-gnu.2.28" fixture.c -o fixture-glibc
fi

cat > neon-bf16.c <<'C'
#include <arm_neon.h>

bfloat16x8_t load(const bfloat16_t *ptr) {
    return vld1q_bf16(ptr);
}
C
"$zig" cc -target aarch64-linux-musl -mcpu=cortex_a55+bf16 -c neon-bf16.c -o neon-bf16.o
"$zig" translate-c -target aarch64-freestanding-none neon-bf16.c > neon-bf16.zig
grep -Fq 'fn load(' neon-bf16.zig

cat > unwind.cc <<'CPP'
static void raise_answer() { throw 42; }
int main() {
    try { raise_answer(); }
    catch (int answer) { return answer == 42 ? 0 : 1; }
    return 2;
}
CPP
if [ "$(uname -s)" = Darwin ]; then
    "$zig" c++ unwind.cc -o unwind
else
    "$zig" c++ -target "$arch-linux-musl" -static unwind.cc -o unwind
fi
./unwind

printf '%s\n' 'static inline int answer(void) { return 42; }' > fixture.h
"$zig" translate-c fixture.h > translated.zig
cat > fixture.zig <<'ZIG'
const std = @import("std");
const translated = @import("translated.zig");
test "translated C function" {
    try std.testing.expectEqual(@as(c_int, 42), translated.answer());
}
pub fn main() void {
    if (translated.answer() != 42) @panic("unexpected C result");
}
ZIG
"$zig" test fixture.zig
"$zig" run fixture.zig

cat > build.zig <<'ZIG'
const std = @import("std");

pub fn build(b: *std.Build) void {
    const target = b.graph.host;
    const translation = b.addTranslateC(.{
        .root_source_file = b.path("fixture.h"),
        .target = target,
        .optimize = .Debug,
        .link_libc = false,
    });
    const module = b.createModule(.{
        .root_source_file = b.path("build-test.zig"),
        .target = target,
        .imports = &.{.{ .name = "translated", .module = translation.createModule() }},
    });
    const test_exe = b.addTest(.{ .root_module = module });
    b.default_step.dependOn(&b.addRunArtifact(test_exe).step);
}
ZIG
cat > build-test.zig <<'ZIG'
const std = @import("std");
test "build-driven translation" {
    try std.testing.expectEqual(@as(c_int, 42), @import("translated").answer());
}
ZIG
"$zig" build

printf '%s\n' 'export fn legacy() void { _ = @cImport({}); }' > legacy.zig
if "$zig" build-obj legacy.zig > legacy.log 2>&1; then
    printf '%s\n' 'Zig accepted a builtin removed from the oracle' >&2
    exit 1
fi
diagnostic=$(cat legacy.log)
case "$diagnostic" in
    *"invalid builtin function: '@cImport'"*) ;;
    *) printf '%s\n' "$diagnostic" >&2; exit 1 ;;
esac

printf '%s\n' 'export fn answer() u32 { return 42; }' > cross.zig
"$zig" build-obj cross.zig -target "$cross-linux-musl" -O ReleaseFast -fllvm -flibllvm
header=$(LC_ALL=C "$readelf" -h cross.o)
case "$header" in
    *'Machine:'*"$cross_machine"*) ;;
    *) printf '%s\n' "$header" >&2; exit 1 ;;
esac

if [ "$(uname -s)" = Linux ]; then
image=docker.io/library/debian@$debian
docker run --rm --platform "$platform" --network none --read-only --user "$(id -u):$(id -g)" \
    -v "$prefix:/opt/zig candidate:ro" -v "$work:/consumer:ro" "$image" sh -ec '
        getconf GNU_LIBC_VERSION
        test "$("/opt/zig candidate/bin/zig" version)" = "$1"
        test "$(/consumer/fixture-glibc)" = 42
        test "$(/consumer/fixture-musl)" = 42
    ' sh "$version"
fi
