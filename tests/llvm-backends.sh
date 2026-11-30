#!/bin/sh
set -eu

zig=${1:?pass the absolute path to the Zig candidate}
work=$(mktemp -d "${TMPDIR:?set TMPDIR to the campaign scratch directory}/zig-llvm-backends.XXXXXX")
trap 'rm -rf -- "$work"' EXIT

printf '%s\n' 'export fn answer() u32 { return 42; }' >"$work/answer.zig"

compile() {
    target=$1
    shift
    "$zig" build-obj "$work/answer.zig" -target "$target" -O ReleaseSmall -fllvm -flibllvm \
        --cache-dir "$work/cache" --global-cache-dir "$work/global-cache" \
        "-femit-bin=$work/$target.o" "-femit-llvm-ir=$work/$target.ll" "$@"
}

check_feature_diagnostics() {
    output=$(cat "$1") || return
    case "$output" in
        *'is not a recognized feature for this target'*) printf '%s\n' "$output" >&2; return 1 ;;
    esac
}

for target in x86_64-linux-musl aarch64-linux-musl bpfel-freestanding wasm32-wasi; do
    if ! compile "$target" >"$work/$target.log" 2>&1; then
        cat "$work/$target.log" >&2
        exit 1
    fi
    test -s "$work/$target.o"
    check_feature_diagnostics "$work/$target.log"
    ir=$(cat "$work/$target.ll")
    case "$ir" in
        *minsize*) ;;
        *) printf 'missing ReleaseSmall minsize attribute for %s\n' "$target" >&2; exit 1 ;;
    esac
done

cat >"$work/answer.c" <<'C'
#ifdef __x86_64__
#include <immintrin.h>
int answer(void) { return _mm_cvtsi128_si32(_mm_set1_epi32(42)); }
#else
int answer(void) { return 42; }
#endif
C
export ZIG_GLOBAL_CACHE_DIR="$work/global-cache"
for target in x86_64-linux-musl aarch64-linux-musl; do
    if ! "$zig" cc -target "$target" -mcpu=baseline -c "$work/answer.c" -o "$work/$target-c.o" \
        >"$work/$target-c.log" 2>&1; then
        cat "$work/$target-c.log" >&2
        exit 1
    fi
    test -s "$work/$target-c.o"
    check_feature_diagnostics "$work/$target-c.log"
done

for model in x86_64-linux-musl:x86_64_v3 x86_64-linux-musl:diamondrapids aarch64-linux-musl:apple_m3; do
    target=${model%%:*}
    cpu=${model#*:}
    if ! compile "$target" "-mcpu=$cpu" >"$work/$cpu.log" 2>&1; then
        cat "$work/$cpu.log" >&2
        exit 1
    fi
    check_feature_diagnostics "$work/$cpu.log"
    ir=$(cat "$work/$target.ll")
    case "$cpu:$ir" in
        x86_64_v3:*'+false-deps-lzcnt,'*'+false-deps-tzcnt,'*) ;;
        x86_64_v3:*) printf '%s\n' 'x86_64_v3 lost the split LZCNT and TZCNT false-dependency tuning' >&2; exit 1 ;;
    esac
    if ! "$zig" cc -target "$target" "-mcpu=$cpu" -c "$work/answer.c" -o "$work/$cpu-c.o" \
        >"$work/$cpu-c.log" 2>&1; then
        cat "$work/$cpu-c.log" >&2
        exit 1
    fi
    check_feature_diagnostics "$work/$cpu-c.log"
done

cat >"$work/branch.zig" <<'ZIG'
fn half(x: u8) !u8 {
    if (x == 0) return error.Zero;
    return x / 2;
}
export fn answer(x: u8) u8 {
    return half(x) catch 1;
}
ZIG
if ! "$zig" build-obj "$work/branch.zig" -target x86_64-linux-musl -O Debug -fllvm -flibllvm \
    --cache-dir "$work/cache" --global-cache-dir "$work/global-cache" \
    "-femit-bin=$work/branch.o" "--verbose-llvm-ir=$work/branch.ll" >"$work/branch.log" 2>&1; then
    cat "$work/branch.log" >&2
    exit 1
fi
grep -q 'br i1 .*!prof' "$work/branch.ll" || { printf '%s\n' 'the textual IR fixture lost its weighted branch' >&2; exit 1; }
if ! "$zig" cc -target x86_64-linux-musl -Wno-override-module -c "$work/branch.ll" -o "$work/branch-ir.o" \
    >"$work/branch-ir.log" 2>&1; then
    printf '%s\n' 'the textual IR dump does not parse' >&2
    cat "$work/branch-ir.log" >&2
    exit 1
fi

target=riscv64-linux-musl
if compile "$target" >"$work/rejected.log" 2>&1 || [ -e "$work/$target.o" ]; then
    printf 'excluded LLVM target produced an object or reported success: %s\n' "$target" >&2
    exit 1
fi
diagnostic=$(cat "$work/rejected.log")
case "$diagnostic" in
    *"LLVM backend unavailable for 'riscv64"*) ;;
    *) printf '%s\n' "$diagnostic" >&2; exit 1 ;;
esac
