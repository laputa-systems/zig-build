#!/bin/sh
set -eu

zig=${1:?pass the absolute path to the Zig candidate}
work=$(mktemp -d "${TMPDIR:?set TMPDIR to the campaign scratch directory}/zig-llvm-backends.XXXXXX")
trap 'rm -rf -- "$work"' EXIT

printf '%s\n' 'export fn answer() u32 { return 42; }' >"$work/answer.zig"

compile() {
    "$zig" build-obj "$work/answer.zig" -target "$1" -O ReleaseSmall -fllvm -flibllvm \
        --cache-dir "$work/cache" --global-cache-dir "$work/global-cache" \
        "-femit-bin=$work/$1.o" "-femit-llvm-ir=$work/$1.ll"
}

for target in x86_64-linux-musl aarch64-linux-musl bpfel-freestanding wasm32-wasi; do
    compile "$target"
    test -s "$work/$target.o"
    ir=$(cat "$work/$target.ll")
    case "$ir" in
        *minsize*) ;;
        *) printf 'missing ReleaseSmall minsize attribute for %s\n' "$target" >&2; exit 1 ;;
    esac
done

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
