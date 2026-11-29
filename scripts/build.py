import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path
from tempfile import mkdtemp

from buildlib import elf, hashing, locks, targets, tools

from fetch import ROOT, WORK, fetch_source, install_tool
from prepare import prepare_source, unpack


LLVM_VERSION = "23.1.5"
LLVM_REPOSITORY = "laputa-systems/llvm-prebuilt-musl"
FLEET_TARGET = "x86_64-unknown-linux-musl"
ZIG_TARGET = "x86_64-linux-musl"


def open_sdk(
    directory: Path, revision: str, target: targets.Target, musl_version: str, work: Path
) -> tuple[Path, dict[str, object]]:
    if re.fullmatch(r"[a-f0-9]{40}", revision) is None:
        raise ValueError("LLVM_PRODUCER_REVISION must be a full Git commit ID")
    sdk_directory = work / "sdk"
    sdk: Path | None = None
    archive_receipts = []
    lock_digests: set[str] = set()
    for product in ("llvm", "llvm-dev"):
        stem = f"{product}-{LLVM_VERSION}-{target.triple}"
        manifest = directory / f"{stem}.manifest.json"
        digest = subprocess.check_output(
            [
                "jaq", "-er", "--arg", "product", product, "--arg", "version", LLVM_VERSION,
                "--arg", "target", target.triple, "--arg", "revision", revision,
                "--arg", "musl", musl_version,
                "select(.schema_version == 1 and .product == $product and .version == $version "
                "and .target == $target and .source_revision == $revision and .build_dirty == false "
                "and .musl_version == $musl) | .sources_lock_sha256",
                manifest,
            ],
            text=True,
        ).strip()
        if not hashing.is_sha256(digest):
            raise ValueError(f"{manifest}: invalid producer lock digest")
        lock_digests.add(digest)
        archive = directory / f"{stem}.tar.xz"
        sha256, size = hashing.digest_file(archive)
        archive_receipts.append({"name": archive.name, "size": size, "sha256": sha256})
        if sdk is None:
            sdk = unpack(archive, sdk_directory)
        else:
            with tarfile.open(archive) as overlay:
                for entry in overlay.getmembers():
                    if Path(entry.name).parts[:1] != (sdk.name,):
                        raise ValueError(f"{archive}: the development archive must overlay {sdk.name}")
                overlay.extractall(sdk_directory, filter="data")
        if hashing.sha256_file(archive) != sha256:
            raise ValueError(f"{archive}: archive changed during extraction")
    if sdk is None or len(lock_digests) != 1:
        raise ValueError("the LLVM compiler and development artifacts must share a source lock")
    sdk_version = subprocess.check_output([sdk / "bin" / "llvm-config", "--version"], text=True).strip()
    if sdk_version != LLVM_VERSION:
        raise ValueError(f"expected LLVM {LLVM_VERSION}, resolved LLVM {sdk_version}")
    return sdk, {
        "repository": LLVM_REPOSITORY,
        "source_revision": revision,
        "sources_lock_sha256": lock_digests.pop(),
        "artifacts": archive_receipts,
        "release_tag": None,
    }


def build_environment() -> dict[str, str]:
    ignored = {"CC", "CXX", "CFLAGS", "CPPFLAGS", "CXXFLAGS", "LDFLAGS", "CPATH", "LIBRARY_PATH",
               "C_INCLUDE_PATH", "CPLUS_INCLUDE_PATH", "MAKEFLAGS", "MFLAGS"}
    return {
        name: value
        for name, value in os.environ.items()
        if name not in ignored and not name.startswith(("ZIG_", "CMAKE_"))
    }


def musl_headers(
    item: locks.Input, sdk: Path, work: Path, env: dict[str, str]
) -> Path:
    source = unpack(fetch_source(item), work / "musl-source")
    build = work / "musl-build"
    build.mkdir()
    destination = work / "musl-headers"
    subprocess.run(
        [source / "configure", "--prefix=/usr", "--disable-shared", "--target=x86_64"],
        cwd=build,
        env={**env, "CC": str(sdk / "bin" / "clang"), "LIBCC": " "},
        check=True,
    )
    subprocess.run(
        ["make", f"DESTDIR={destination}", "install-headers"], cwd=build, env=env, check=True
    )
    return destination / "usr" / "include"


def configure_bridge(
    cmake: Path, ninja: Path, sdk: Path, headers: Path, source: Path, build: Path,
    env: dict[str, str],
) -> tuple[list[str], str]:
    resource = subprocess.check_output(
        [sdk / "bin" / "clang", "--print-resource-dir"], text=True, env=env
    ).strip()
    resource_dir = Path(resource)
    if not resource_dir.resolve().is_relative_to(sdk):
        raise ValueError(f"unexpected Clang resource directory: {resource_dir}")
    sdk_lib = sdk / "lib"
    sdk_runtime = resource_dir / "lib" / "linux"
    cc_flags = ("-nostdinc", "-isystem", str(resource_dir / "include"), "-isystem", str(headers))
    cxx_flags = ("-isystem", str(sdk / "include" / "c++" / "v1"), *cc_flags)
    runtime_libraries = [
        sdk_lib / "libc++.a",
        sdk_lib / "libunwind.a",
        sdk_runtime / "libclang_rt.builtins-x86_64.a",
    ]
    subprocess.run(
        [
            cmake, "-S", source, "-B", build, "-G", "Ninja",
            f"-DCMAKE_MAKE_PROGRAM={ninja}",
            f"-DCMAKE_C_COMPILER={sdk / 'bin' / 'clang'}",
            f"-DCMAKE_CXX_COMPILER={sdk / 'bin' / 'clang++'}",
            f"-DCMAKE_C_COMPILER_TARGET={FLEET_TARGET}",
            f"-DCMAKE_CXX_COMPILER_TARGET={FLEET_TARGET}",
            f"-DCMAKE_LINKER={sdk / 'bin' / 'ld.lld'}",
            f"-DCMAKE_AR={sdk / 'bin' / 'llvm-ar'}",
            f"-DCMAKE_RANLIB={sdk / 'bin' / 'llvm-ranlib'}",
            "-DCMAKE_BUILD_TYPE=Release",
            "-DCMAKE_EXE_LINKER_FLAGS=-static",
            f"-DCMAKE_C_FLAGS={shlex.join(cc_flags)}",
            f"-DCMAKE_CXX_FLAGS={shlex.join(cxx_flags)}",
            f"-DCMAKE_PROJECT_INCLUDE={ROOT / 'cmake' / 'owned-sdk.cmake'}",
            f"-DZIG_LLVM_SDK={sdk}",
            f"-DZIG_OWNED_RUNTIME_LIBRARIES={';'.join(str(lib) for lib in runtime_libraries)}",
            f"-DZIG_TARGET_TRIPLE={ZIG_TARGET}",
            "-DZIG_TARGET_MCPU=baseline",
            "-DZIG_USE_LLVM_CONFIG=ON",
            "-DZIG_STATIC_LLVM=ON",
            "-DZIG_STATIC_ZLIB=ON",
            f"-DZLIB={sdk_lib / 'libz.a'}",
            "-DCMAKE_REQUIRE_FIND_PACKAGE_llvm=ON",
            "-DCMAKE_REQUIRE_FIND_PACKAGE_clang=ON",
            "-DCMAKE_REQUIRE_FIND_PACKAGE_lld=ON",
        ],
        env=env,
        check=True,
    )
    link_inputs = (build / "llvm-link-inputs.txt").read_text().split(";")
    for entry in link_inputs:
        archive = Path(entry)
        if entry in {"-lc", "-lm", "-lrt", "-ldl", "-lpthread"}:
            continue
        if archive.suffix != ".a" or not archive.is_file() or not archive.resolve().is_relative_to(sdk):
            raise ValueError(f"link input outside the LLVM SDK: {entry}")
    names = {Path(entry).name for entry in link_inputs}
    required = {"libLLVMCore.a", "libclangBasic.a", "liblldELF.a", "libz.a"}
    if missing := required - names:
        raise ValueError(f"missing LLVM link inputs: {sorted(missing)}")
    subprocess.run([cmake, "--build", build, "--target", "zigcpp"], env=env, check=True)
    return link_inputs, resource


def build_stage(directory: Path, revision: str) -> None:
    target = targets.native_target()
    if target.triple != FLEET_TARGET:
        raise ValueError("the native build path requires Linux x86-64")
    work = Path(mkdtemp(prefix="zig-build-", dir=WORK))
    print(f"build directory: {work}", flush=True)
    sources = locks.load_sources(ROOT / "sources.lock.json")
    tool_lock = tools.load_lock(ROOT / "locks" / "tools.lock.json")
    source_pin = sources.get("zig")
    musl = sources.get("musl")
    seed_pin = sources.get("zig-oracle-x86_64-linux")
    sdk, sdk_receipt = open_sdk(directory, revision, target, musl.version, work)
    source = prepare_source(fetch_source(source_pin), work / "source")
    seed = unpack(fetch_source(seed_pin), work / "seed") / "zig"
    env = build_environment()
    expected_version = (source_pin.version + "\n").encode()
    if subprocess.check_output([seed, "version"], env=env) != expected_version:
        raise ValueError("the pinned seed reports a different Zig version")
    cmake = install_tool(tool_lock, "cmake", target) / "cmake"
    ninja = install_tool(tool_lock, "gluon", target) / "ninja"
    headers = musl_headers(musl, sdk, work, env)
    bridge = work / "bridge"
    link_inputs, resource = configure_bridge(cmake, ninja, sdk, headers, source, bridge, env)
    libc = work / "libc.txt"
    libc.write_text(
        f"include_dir={headers}\nsys_include_dir={headers}\ncrt_dir={sdk / 'lib' / 'musl'}\n"
        f"cc_dir={Path(resource) / 'lib' / 'linux'}\nmsvc_lib_dir=\nkernel32_lib_dir=\ndarwin_sdk_dir=\n"
    )
    stage = work / "stage"
    with (work / "zig-build.log").open("wb") as log:
        subprocess.run(
            [
                seed, "build", "install", "--zig-lib", source / "lib", "--prefix", stage,
                "--cache-dir", work / "zig-cache", "--global-cache-dir", work / "global-cache",
                f"-Dversion-string={source_pin.version}", f"-Dtarget={ZIG_TARGET}",
                "-Dcpu=baseline", "-Doptimize=ReleaseFast", "-Dstrip=true", "-Denable-llvm=true",
                "-Duse-llvm=true", f"-Dconfig_h={bridge / 'config.h'}", f"-Downed-libc-file={libc}",
                "--verbose-link",
            ],
            cwd=source,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            check=True,
        )
    compiler = stage / "bin" / "zig"
    if elf.interpreter(compiler) is not None or elf.dependencies(compiler):
        raise ValueError("the owned Linux compiler must be statically linked")
    if subprocess.check_output([compiler, "version"], env=env) != expected_version:
        raise ValueError("the built compiler reports a different Zig version")
    shutil.copyfile(source / "LICENSE", stage / "LICENSE")
    receipt = {
        "schema_version": 1,
        "target": target.triple,
        "source_sha256": source_pin.sha256,
        "seed_sha256": seed_pin.sha256,
        "compiler_sha256": hashing.sha256_file(compiler),
        "llvm": sdk_receipt,
        "llvm_link_inputs": link_inputs,
        "build_tools": {
            tool: {"path": str(executable), "sha256": hashing.sha256_file(executable)}
            for tool, executable in (("cmake", cmake), ("ninja", ninja), ("python", Path(sys.executable)))
        },
    }
    (work / "build-receipt.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(f"candidate: {compiler}")


def main() -> int:
    try:
        directory, revision = sys.argv[1:]
        if not directory:
            raise ValueError("set LLVM_RELEASE_DIR to the verified local producer artifact directory")
        build_stage(Path(directory).resolve(strict=True), revision)
    except (
        locks.LockError, locks.FetchError, tools.ToolError, targets.UnsupportedTargetError, elf.ELFError,
        OSError, ValueError, tarfile.TarError, subprocess.SubprocessError,
    ) as error:
        print(f"zig-build: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
