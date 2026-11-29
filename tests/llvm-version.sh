#!/bin/sh
set -eu

cmake=${1:?pass the absolute path to owned CMake}
ninja=${2:?pass the absolute path to owned Ninja}
source=${3:?pass the absolute path to the patched Zig source tree}
work=$(mktemp -d "${TMPDIR:?set TMPDIR to the campaign scratch directory}/zig-llvm-version.XXXXXX")
trap 'rm -rf -- "$work"' EXIT

mkdir -p "$work/sdk/bin"
cat >"$work/sdk/bin/llvm-config" <<'SH'
#!/bin/sh
case "$1" in
    --version) printf '%s\n' "$FAKE_LLVM_VERSION" ;;
    --libs) printf '%s\n' -lLLVMCore ;;
    --libfiles) printf '%s\n' /sdk/lib/libLLVMCore.a ;;
    --targets-built) printf '%s\n' 'X86 AArch64 BPF WebAssembly' ;;
    --libdir) printf '%s\n' /sdk/lib ;;
    --system-libs) ;;
    --shared-mode) printf '%s\n' static ;;
    --includedir) printf '%s\n' /sdk/include ;;
    *) exit 1 ;;
esac
SH
chmod +x "$work/sdk/bin/llvm-config"

cat >"$work/CMakeLists.txt" <<'CMAKE'
cmake_minimum_required(VERSION 3.15)
project(zig_sdk_version NONE)
list(PREPEND CMAKE_MODULE_PATH "${ZIG_SOURCE}/cmake")
set(CMAKE_FIND_USE_CMAKE_SYSTEM_PATH FALSE)
set(CMAKE_FIND_USE_SYSTEM_ENVIRONMENT_PATH FALSE)
set(CMAKE_FIND_USE_CMAKE_ENVIRONMENT_PATH FALSE)
set(CMAKE_FIND_USE_INSTALL_PREFIX FALSE)
set(ZIG_USE_LLVM_CONFIG ON)
set(ZIG_STATIC_LLVM ON)
find_package(llvm 23 REQUIRED)
CMAKE

configure() {
    FAKE_LLVM_VERSION=$1 "$cmake" -S "$work" -B "$work/$1" -G Ninja \
        "-DCMAKE_MAKE_PROGRAM=$ninja" "-DZIG_SOURCE=$source" "-DCMAKE_PROGRAM_PATH=$work/sdk/bin"
}

configure 23.1.5
if configure 22.1.5 >"$work/rejected.log" 2>&1; then
    printf '%s\n' 'CMake accepted unsupported LLVM 22' >&2
    exit 1
fi
diagnostic=$(cat "$work/rejected.log")
case "$diagnostic" in
    *"expected LLVM 23.x but found 22.1.5"*) ;;
    *) printf '%s\n' "$diagnostic" >&2; exit 1 ;;
esac
