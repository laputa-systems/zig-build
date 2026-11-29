#!/bin/sh
set -eu

zig=${1:?pass the absolute path to the Zig compiler}
nm=${2:?pass the absolute path to the SDK llvm-nm}
work=$(mktemp -d "${TMPDIR:?set TMPDIR to the campaign scratch directory}/zig-clang-bridge.XXXXXX")
trap 'rm -rf -- "$work"' EXIT

features=$("$zig" -cc1 -triple aarch64-unknown-linux-musl -print-supported-extensions)
case "$features" in
    *aes*) ;;
    *) printf '%s\n' "$features" >&2; exit 1 ;;
esac
if "$zig" -cc1 -zig-build-unknown-option >"$work/rejected.log" 2>&1; then
    printf '%s\n' 'Clang frontend accepted an unknown argument' >&2
    exit 1
fi
diagnostic=$(cat "$work/rejected.log")
case "$diagnostic" in
    *"unknown argument: '-zig-build-unknown-option'"*) ;;
    *) printf '%s\n' "$diagnostic" >&2; exit 1 ;;
esac

cat >"$work/answer.s" <<'ASM'
.text
.globl answer
answer:
    movl $42, %eax
    ret
ASM
"$zig" -cc1as -triple x86_64-unknown-linux-musl -filetype obj "$work/answer.s" -o "$work/answer.o"
symbols=$("$nm" --defined-only "$work/answer.o")
case "$symbols" in
    *' T answer') ;;
    *) printf '%s\n' "$symbols" >&2; exit 1 ;;
esac
