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

for target in x86_64-linux-musl aarch64-linux-musl bpfel-freestanding wasm32-wasi; do
    if ! compile "$target" >"$work/$target.log" 2>&1; then
        cat "$work/$target.log" >&2
        exit 1
    fi
    test -s "$work/$target.o"
    output=$(cat "$work/$target.log")
    case "$output" in
        *'is not a recognized feature for this target'*) printf '%s\n' "$output" >&2; exit 1 ;;
    esac
    ir=$(cat "$work/$target.ll")
    case "$ir" in
        *minsize*) ;;
        *) printf 'missing ReleaseSmall minsize attribute for %s\n' "$target" >&2; exit 1 ;;
    esac
done

compile x86_64-linux-musl -mcpu=baseline+amx_tf32 >"$work/explicit.log" 2>&1
diagnostic=$(cat "$work/explicit.log")
case "$diagnostic" in
    *"'+amx-tf32' is not a recognized feature for this target"*) ;;
    *) printf '%s\n' 'LLVM did not diagnose the explicitly enabled unavailable feature' >&2; exit 1 ;;
esac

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
