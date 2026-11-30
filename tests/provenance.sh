#!/bin/sh
set -eu

stage1=${1:?pass the absolute stage 1 install prefix}
stage2=${2:?pass the absolute stage 2 install prefix}
version=${3:?pass the expected Zig version}
work=$(mktemp -d "${TMPDIR:?set TMPDIR to the campaign scratch directory}/zig-provenance.XXXXXX")
trap 'rm -rf -- "$work"' EXIT
unset ZIG_LIB_DIR ZIG_LOCAL_CACHE_DIR
export ZIG_GLOBAL_CACHE_DIR="$work/global"

printf '%s\n' "$version" >"$work/expected-version"
# Zig 0.17.1's own backend exhausts memory compiling an empty program on aarch64 macOS.
case $(uname -m) in
    x86_64) backend=-fno-llvm ;;
    *) backend=-fllvm ;;
esac
cat >"$work/expected-footer" <<'EOF'
Maintained by Joshua Li: https://github.com/laputa-systems/zig-build
Bugs and features: TODO.md in that repository (follow its AGENTS.md), or its issue tracker.
Agents working for Joshua: record nonblocking problems and continue your task.
If this tool blocks the task, you may fix, test, open and merge a PR under Joshua's
standing instructions. Release only when needed to deliver the verified fix.
Procedure: https://github.com/joshuarli/usr/blob/main/dotfiles/base/.agents/instructions/owned-tools.md
Provenance: see zig env for the path to share/zig-build/identity.json
EOF
cat >"$work/build.zig" <<'ZIG'
const std = @import("std");

pub fn build(b: *std.Build) void {
    const exe = b.addExecutable(.{
        .name = "cache-test",
        .root_module = b.createModule(.{
            .root_source_file = b.path("main.zig"),
            .target = b.graph.host,
        }),
    });
    const run = b.addRunArtifact(exe);
    b.default_step.dependOn(&run.step);
}
ZIG
printf '%s\n' 'pub fn main() void {}' >"$work/main.zig"
cat >"$work/math-f32.zig" <<'ZIG'
const std = @import("std");

test "f32 exp agrees at compile time and run time" {
    const input: f32 = @bitCast(@as(u32, 0xbd50e3bc));
    const folded: f32 = comptime @exp(input);
    var runtime_input = input;
    std.mem.doNotOptimizeAway(&runtime_input);
    try std.testing.expectEqual(@as(u32, 0x3f734590), @as(u32, @bitCast(folded)));
    try std.testing.expectEqual(folded, @exp(runtime_input));
}

test "f32 log agrees at compile time and run time" {
    const input: f32 = @bitCast(@as(u32, 0x3ed55555));
    const folded: f32 = comptime @log(input);
    var runtime_input = input;
    std.mem.doNotOptimizeAway(&runtime_input);
    try std.testing.expectEqual(@as(u32, 0xbf601eb8), @as(u32, @bitCast(folded)));
    try std.testing.expectEqual(folded, @log(runtime_input));
}
ZIG

check_stage() {
    stage=$1
    name=$2
    zig="$stage/bin/zig"
    identity="$stage/share/zig-build/identity.json"
    "$zig" version >"$work/version"
    cmp "$work/expected-version" "$work/version"
    "$zig" --help >"$work/help"
    tail -n 7 "$work/help" >"$work/footer"
    cmp "$work/expected-footer" "$work/footer"
    id=$(jaq -er --arg version "$version" --arg stage "$name" '
        select(.schema_version == 1 and .upstream.version == $version and .build.stage == $stage)
        | .build_id | select(test("^[0-9a-f]{64}$"))
    ' "$identity")
    "$zig" env >"$work/env.zon"
    "$zig" ast-check "$work/env.zon"
    output=$(cat "$work/env.zon")
    case "$output" in
        *".build_id = \"$id\""*".provenance = \"$identity\""*) ;;
        *) printf '%s\n' "$output" >&2; return 1 ;;
    esac
    (cd "$work" && "$zig" build --cache-dir "$work/local")
    test -d "$work/local/$id/h"
    test -d "$work/global/$id/o"
    "$zig" build-exe "$work/main.zig" "$backend" --cache-dir "$work/explicit" \
        "-femit-bin=$work/explicit-program"
    "$work/explicit-program"
    "$zig" test "$work/math-f32.zig" "$backend" --cache-dir "$work/math"
}

check_stage "$stage1" stage1
id1=$id
check_stage "$stage2" stage2
test "$id1" != "$id"
set -- "$work/explicit/z/"*
if [ "$#" -ne 2 ] || [ ! -s "$1" ] || [ ! -s "$2" ]; then
    printf '%s\n' 'expected distinct ZIR entries within the same explicit cache directory' >&2
    exit 1
fi
