#!/bin/sh
set -eu

zig=${1:?pass the absolute path to the Zig candidate}
work=$(mktemp -d "${TMPDIR:?set TMPDIR to the campaign scratch directory}/zig-fuzz-exit.XXXXXX")
trap 'rm -rf -- "$work"' EXIT
unset ZIG_LIB_DIR ZIG_LOCAL_CACHE_DIR
export ZIG_GLOBAL_CACHE_DIR="$work/global"

fixture() {
    mkdir "$work/$1"
    cat >"$work/$1/build.zig" <<'ZIG'
const std = @import("std");

pub fn build(b: *std.Build) void {
    const test_exe = b.addTest(.{
        .use_llvm = true,
        .root_module = b.createModule(.{
            .root_source_file = b.path("test.zig"),
            .target = b.standardTargetOptions(.{}),
            .optimize = b.standardOptimizeOption(.{}),
        }),
    });
    b.default_step.dependOn(&b.addRunArtifact(test_exe).step);
}
ZIG
    cat >"$work/$1/test.zig" <<ZIG
const std = @import("std");

test "$1" {
    try std.testing.fuzz({}, struct {
        fn run(_: void, smith: *std.testing.Smith) !void {
            var buf: [16]u8 = undefined;
            try $2;
        }
    }.run, .{ .corpus = &.{""} });
}
ZIG
}

fuzz() {
    (cd "$work/$1" && "$zig" build --fuzz=10K --summary all >"$work/$1.log" 2>&1) && status=0 || status=$?
}

fixture mutation-failure 'std.testing.expectEqual(@as(usize, 0), smith.slice(&buf))'
fixture mutation-pass 'std.testing.expect(smith.slice(&buf) <= buf.len)'

fuzz mutation-failure
if [ "$status" -eq 0 ]; then
    cat "$work/mutation-failure.log" >&2
    printf 'a failing limited fuzz run exited 0\n' >&2
    exit 1
fi
if ! grep -Fq 'input saved to' "$work/mutation-failure.log" || ! grep -Fq '1 failed' "$work/mutation-failure.log"; then
    cat "$work/mutation-failure.log" >&2
    printf 'a failing limited fuzz run did not report the failed step\n' >&2
    exit 1
fi

fuzz mutation-pass
if [ "$status" -ne 0 ]; then
    cat "$work/mutation-pass.log" >&2
    printf 'a passing limited fuzz run exited %s\n' "$status" >&2
    exit 1
fi
