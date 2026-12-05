import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile, mkdtemp

from buildlib import elf, hashing, locks, targets, tools

from fetch import ROOT, WORK, fetch_source, install_tool
from prepare import prepare_source, unpack
from process import check_interrupted, run_cli, run_owned


LLVM_VERSION = "23.1.5"
LLVM_REPOSITORY = "laputa-systems/llvm-prebuilt-musl"


@dataclass(frozen=True)
class NativeTarget:
    triple: str
    zig: str
    machine: str
    oracle_pin: str
    # The fleet CPU floor, in Zig's model+features spelling for -Dcpu and in Clang's for the C++ bridge.
    cpu: str
    clang_cpu_flags: tuple[str, ...]


NATIVE_TARGETS = {
    target.triple: target
    for target in (
        NativeTarget(
            "x86_64-unknown-linux-musl", "x86_64-linux-musl", "x86_64", "zig-oracle-x86_64-linux",
            "x86_64_v3+adx+aes+pclmul", ("-march=x86-64-v3", "-madx", "-maes", "-mpclmul"),
        ),
        NativeTarget(
            "aarch64-unknown-linux-musl", "aarch64-linux-musl", "aarch64", "zig-oracle-aarch64-linux",
            "generic+aes+sha2", ("-march=armv8-a+crypto",),
        ),
        NativeTarget(
            "aarch64-apple-darwin", "aarch64-macos", "aarch64", "zig-oracle-aarch64-macos",
            "apple_m1", ("-mcpu=apple-m1",),
        ),
    )
}


def native_build_target() -> NativeTarget:
    triple = targets.native_target().triple
    if triple not in NATIVE_TARGETS:
        raise ValueError(f"no native Zig build path for {triple}")
    return NATIVE_TARGETS[triple]
ZIG_BUILD_FLAGS = (
    "-Doptimize=ReleaseFast", "-Dstrip=true", "-Denable-llvm=true", "-Duse-llvm=true",
    "-Dno-langref=true",
)
LOG_TAIL_LINES = 40


def zig_build_flags(native: NativeTarget) -> tuple[str, ...]:
    return (f"-Dcpu={native.cpu}", *ZIG_BUILD_FLAGS)


def open_sdk(
    directory: Path, revision: str, target: targets.Target, musl_version: str, work: Path
) -> tuple[Path, dict[str, object]]:
    if re.fullmatch(r"[a-f0-9]{40}", revision) is None:
        raise ValueError("LLVM_PRODUCER_REVISION must be a full Git commit ID")
    sdk_directory = work / "sdk"
    sdk: Path | None = None
    archive_receipts = []
    lock_digests: set[str] = set()
    apple_versions: set[tuple[str, str]] = set()
    for product in ("llvm", "llvm-dev"):
        stem = f"{product}-{LLVM_VERSION}-{target.triple}"
        manifest = directory / f"{stem}.manifest.json"
        platform_check = (
            'and .sdk_version == "27.2" and .deployment_target == "13.0" '
            if target.triple == "aarch64-apple-darwin" else 'and .musl_version == $musl '
        )
        manifest_fields = subprocess.check_output(
            [
                "jaq", "-er", "--arg", "product", product, "--arg", "version", LLVM_VERSION,
                "--arg", "target", target.triple, "--arg", "revision", revision,
                "--arg", "musl", musl_version,
                "select(.schema_version == 1 and .product == $product and .version == $version "
                "and .target == $target and .source_revision == $revision and .build_dirty == false "
                + platform_check + 'and (.size | type) == "number") '
                + '| [.sources_lock_sha256, .sha256, .size, (.sdk_version // ""), (.deployment_target // "")] | @tsv',
                manifest,
            ],
            text=True,
        ).strip()
        fields = manifest_fields.split("\t")
        lock_digest, expected_sha256, expected_size = fields[:3]
        if target.triple == "aarch64-apple-darwin":
            apple_versions.add((fields[3], fields[4]))
        if not hashing.is_sha256(lock_digest) or not hashing.is_sha256(expected_sha256):
            raise ValueError(f"{manifest}: invalid archive or producer lock digest")
        lock_digests.add(lock_digest)
        archive = directory / f"{stem}.tar.xz"
        sha256, size = hashing.digest_file(archive)
        if sha256 != expected_sha256 or size != int(expected_size):
            raise ValueError(f"{archive}: bytes do not match the producer manifest")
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
    if target.triple == "aarch64-apple-darwin" and apple_versions != {("27.2", "13.0")}:
        raise ValueError("the LLVM artifacts must share the Apple SDK and deployment versions")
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


def check_macho_dependencies(output: str) -> None:
    dependencies = {line.strip().split(" (", 1)[0] for line in output.splitlines()[1:]}
    allowed = {"/usr/lib/libSystem.B.dylib", "/usr/lib/libc++.1.dylib",
               "/System/Library/Frameworks/CoreFoundation.framework/Versions/A/CoreFoundation",
               "/System/Library/Frameworks/CoreServices.framework/Versions/A/CoreServices"}
    if not dependencies <= allowed or not {"/usr/lib/libSystem.B.dylib", "/usr/lib/libc++.1.dylib"} <= dependencies:
        raise ValueError(f"unexpected Mach-O dependencies: {sorted(dependencies)}")


def verify_macho_dependencies(compiler: Path, env: dict[str, str]) -> None:
    output = subprocess.check_output(["otool", "-L", compiler], text=True, env=env)
    check_macho_dependencies(output)


def write_json[T](path: Path, data: dict[str, T]) -> None:
    with NamedTemporaryFile(mode="w", encoding="utf-8", prefix=f".{path.name}.", dir=path.parent, delete=False) as output:
        temporary = Path(output.name)
        try:
            output.write(json.dumps(data, indent=2) + "\n")
            output.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def musl_headers(
    item: locks.Input, native: NativeTarget, sdk: Path, work: Path, env: dict[str, str]
) -> Path:
    source = unpack(fetch_source(item), work / "musl-source")
    build = work / "musl-build"
    build.mkdir()
    destination = work / "musl-headers"
    run_owned(
        [source / "configure", "--prefix=/usr", "--disable-shared", f"--target={native.machine}"],
        cwd=build,
        env={**env, "CC": str(sdk / "bin" / "clang"), "LIBCC": " "},
    )
    run_owned(
        ["make", f"DESTDIR={destination}", "install-headers"], cwd=build, env=env
    )
    return destination / "usr" / "include"


def configure_bridge(
    native: NativeTarget, cmake: Path, ninja: Path, sdk: Path, headers: Path | None, source: Path, build: Path,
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
    cc_flags = (*native.clang_cpu_flags, "-nostdinc", "-isystem", str(resource_dir / "include"), "-isystem", str(headers))
    cxx_flags = ("-isystem", str(sdk / "include" / "c++" / "v1"), *cc_flags)
    runtime_libraries = [
        sdk_lib / "libc++.a",
        sdk_lib / "libunwind.a",
        sdk_runtime / f"libclang_rt.builtins-{native.machine}.a",
    ]
    darwin = native.triple == "aarch64-apple-darwin"
    if darwin:
        sysroot = subprocess.check_output(["xcrun", "--show-sdk-path"], text=True, env=env).strip()
        sdk_version = subprocess.check_output(["xcrun", "--show-sdk-version"], text=True, env=env).strip()
        if sdk_version != "27.2":
            raise ValueError(f"expected Apple SDK 27.2, found {sdk_version}")
        cc_flags = (*native.clang_cpu_flags, "-isysroot", sysroot)
        cxx_flags = cc_flags
        runtime_libraries = []
    run_owned(
        [
            cmake, "-S", source, "-B", build, "-G", "Ninja",
            f"-DCMAKE_MAKE_PROGRAM={ninja}",
            f"-DCMAKE_C_COMPILER={sdk / 'bin' / 'clang'}",
            f"-DCMAKE_CXX_COMPILER={sdk / 'bin' / 'clang++'}",
            f"-DCMAKE_C_COMPILER_TARGET={native.triple}",
            f"-DCMAKE_CXX_COMPILER_TARGET={native.triple}",
            f"-DCMAKE_LINKER={sdk / 'bin' / ('ld64.lld' if darwin else 'ld.lld')}",
            f"-DCMAKE_AR={sdk / 'bin' / 'llvm-ar'}",
            f"-DCMAKE_RANLIB={sdk / 'bin' / 'llvm-ranlib'}",
            "-DCMAKE_BUILD_TYPE=Release",
            *([f"-DCMAKE_OSX_SYSROOT={sysroot}", "-DCMAKE_OSX_DEPLOYMENT_TARGET=13.0"]
              if darwin else ["-DCMAKE_EXE_LINKER_FLAGS=-static"]),
            f"-DCMAKE_C_FLAGS={shlex.join(cc_flags)}",
            f"-DCMAKE_CXX_FLAGS={shlex.join(cxx_flags)}",
            f"-DCMAKE_PROJECT_INCLUDE={ROOT / 'cmake' / 'owned-sdk.cmake'}",
            f"-DZIG_LLVM_SDK={sdk}",
            f"-DZIG_OWNED_RUNTIME_LIBRARIES={';'.join(str(lib) for lib in runtime_libraries)}",
            f"-DZIG_TARGET_TRIPLE={native.zig}",
            f"-DZIG_TARGET_MCPU={native.cpu}",
            "-DZIG_USE_LLVM_CONFIG=ON",
            "-DZIG_STATIC_LLVM=ON",
            "-DZIG_STATIC_ZLIB=ON",
            f"-DZLIB={sdk_lib / 'libz.a'}",
            "-DCMAKE_REQUIRE_FIND_PACKAGE_llvm=ON",
            "-DCMAKE_REQUIRE_FIND_PACKAGE_clang=ON",
            "-DCMAKE_REQUIRE_FIND_PACKAGE_lld=ON",
        ],
        env=env,
    )
    link_inputs = (build / "llvm-link-inputs.txt").read_text().split(";")
    for entry in link_inputs:
        archive = Path(entry)
        if entry in {"-lc", "-lm", "-lrt", "-ldl", "-lpthread"} or (darwin and entry == "-lc++"):
            continue
        if archive.suffix != ".a" or not archive.is_file() or not archive.resolve().is_relative_to(sdk):
            raise ValueError(f"link input outside the LLVM SDK: {entry}")
    names = {Path(entry).name for entry in link_inputs}
    required = {"libLLVMCore.a", "libclangBasic.a", "liblldELF.a", "libz.a"}
    if missing := required - names:
        raise ValueError(f"missing LLVM link inputs: {sorted(missing)}")
    run_owned([cmake, "--build", build, "--target", "zigcpp"], env=env)
    return link_inputs, resource


def compile_stage(
    *,
    native: NativeTarget,
    builder: Path,
    source_archive: Path,
    version: str,
    build_id: str,
    sdk: Path,
    headers: Path | None,
    cmake: Path,
    ninja: Path,
    work: Path,
    env: dict[str, str],
    maxrss: int | None,
) -> tuple[Path, list[str]]:
    work.mkdir()
    source = prepare_source(source_archive, work / "source")
    bridge = work / "bridge"
    link_inputs, resource = configure_bridge(native, cmake, ninja, sdk, headers, source, bridge, env)
    libc = work / "libc.txt"
    darwin = native.triple == "aarch64-apple-darwin"
    sysroot = subprocess.check_output(["xcrun", "--show-sdk-path"], text=True, env=env).strip() if darwin else ""
    if not darwin:
        libc.write_text(
            f"include_dir={headers}\nsys_include_dir={headers}\ncrt_dir={sdk / 'lib' / 'musl'}\n"
            f"cc_dir={Path(resource) / 'lib' / 'linux'}\nmsvc_lib_dir=\nkernel32_lib_dir=\ndarwin_sdk_dir=\n"
        )
    stage = work / "stage"
    with (work / "zig-build.log").open("wb") as log:
        run_owned(
            [
                builder, "build", f"--zig-lib={source / 'lib'}", "install", "--prefix", stage,
                "--cache-dir", work / "zig-cache",
                *(["--maxrss", str(maxrss)] if maxrss is not None else []),
                *(["--sysroot", sysroot, "-Downed-framework-path=/System/Library/Frameworks",
                   f"-Downed-libcxx={sysroot}/usr/lib/libc++.tbd", "-Downed-macos-deployment-target=true"]
                  if darwin else []),
                f"-Dversion-string={version}", f"-Dtarget={native.zig}",
                *zig_build_flags(native), f"-Downed-build-id={build_id}",
                f"-Dconfig_h={bridge / 'config.h'}", *([] if darwin else [f"-Downed-libc-file={libc}"]),
                "--verbose-link",
            ],
            cwd=source,
            env={**env, "ZIG_GLOBAL_CACHE_DIR": str(work / "global-cache")},
            log=log,
        )
    compiler = stage / "bin" / "zig"
    if darwin:
        commands = [line.strip().removeprefix("error: ") for line in (work / "zig-build.log").read_text().splitlines()
                    if "zig ld " in line and "zig_zcu.o" in line]
        if len(commands) != 1:
            raise ValueError(f"expected one compiler link command, found {len(commands)}")
        args = shlex.split(commands[0])
        if args[:2] != ["zig", "ld"]:
            raise ValueError("unexpected compiler link command")
        args = args[2:]
        platform_index = args.index("-platform_version")
        if args[platform_index + 1] != "macos":
            raise ValueError("unexpected compiler link platform")
        args[platform_index + 2] = "13.0"
        args[args.index("-o") + 1] = str(compiler)
        args = [arg for index, arg in enumerate(args)
                if not (arg == "-l" and index + 1 < len(args) and args[index + 1].startswith("/"))]
        run_owned([sdk / "bin" / "ld64.lld", "-arch", "arm64", *args], env=env)
        verify_macho_dependencies(compiler, env)
    elif elf.interpreter(compiler) is not None or elf.dependencies(compiler):
        raise ValueError("the owned Linux compiler must be statically linked")
    if subprocess.check_output([compiler, "version"], env=env) != (version + "\n").encode():
        raise ValueError("the built compiler reports a different Zig version")
    include = stage / "lib" / "zig" / "include"
    (include / "arm_neon.h").rename(include / "arm_neon_zig.h")
    shutil.copyfile(Path(resource) / "include" / "arm_neon.h", include / "arm_neon_llvm.h")
    shutil.copyfile(ROOT / "cmake" / "arm_neon.h", include / "arm_neon.h")
    shutil.copyfile(source / "LICENSE", stage / "LICENSE")
    shutil.copytree(ROOT / "licenses", stage / "share" / "licenses")
    return compiler, link_inputs


def require_no_build_paths(prefix: Path, root: Path) -> None:
    needle = str(root).encode()
    for path in sorted(prefix.rglob("*")):
        if path.is_file() and not path.is_symlink() and needle in path.read_bytes():
            raise ValueError(f"{path} records the build checkout path {root}")


def build_native(directory: Path, revision: str, stages: tuple[str, ...], maxrss: int | None) -> None:
    native = native_build_target()
    work = Path(mkdtemp(prefix="zig-build-", dir=WORK))
    print(f"build directory: {work}", flush=True)
    try:
        build_into(directory, revision, native, work, stages, maxrss)
    except BaseException:
        try:
            try:
                for log in work.glob("stage*/zig-build.log"):
                    preserved = WORK / f"{work.name}-{log.parent.name}.log"
                    shutil.copyfile(log, preserved)
                    print(f"preserved compiler log: {preserved}", file=sys.stderr)
                    tail = log.read_text(errors="replace").splitlines()[-LOG_TAIL_LINES:]
                    print("\n".join(tail), file=sys.stderr)
            finally:
                shutil.rmtree(work)
        except OSError as error:
            print(f"could not retire failed build directory {work}: {error}", file=sys.stderr)
        raise


def build_into(
    directory: Path, revision: str, native: NativeTarget, work: Path, stages: tuple[str, ...],
    maxrss: int | None,
) -> None:
    target = targets.target_for_triple(native.triple)
    sources = locks.load_sources(ROOT / "sources.lock.json")
    tool_lock = tools.load_lock(ROOT / "locks" / "tools.lock.json")
    source_pin = sources.get("zig")
    musl = sources.get("musl")
    seed_pin = sources.get(native.oracle_pin)
    sdk, sdk_receipt = open_sdk(directory, revision, target, musl.version, work)
    check_interrupted()
    source_archive = fetch_source(source_pin)
    check_interrupted()
    seed_archive = fetch_source(seed_pin)
    check_interrupted()
    seed = unpack(seed_archive, work / "seed") / "zig"
    check_interrupted()
    env = build_environment()
    if subprocess.check_output([seed, "version"], env=env) != (source_pin.version + "\n").encode():
        raise ValueError("the pinned seed reports a different Zig version")
    cmake = install_tool(tool_lock, "cmake", target) / "cmake"
    check_interrupted()
    ninja = install_tool(tool_lock, "gluon", target) / "ninja"
    darwin = native.triple == "aarch64-apple-darwin"
    if darwin:
        env["MACOSX_DEPLOYMENT_TARGET"] = "13.0"
    headers = None if darwin else musl_headers(musl, native, sdk, work, env)
    downstream_revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    downstream_dirty = bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT).strip())
    executables = {
        "cmake": cmake,
        "ninja": ninja,
        "python": Path(sys.executable),
        "clang": sdk / "bin" / "clang",
        "lld": sdk / "bin" / ("ld64.lld" if darwin else "ld.lld"),
        "llvm_config": sdk / "bin" / "llvm-config",
    }
    tool_digests = {name: hashing.sha256_file(path) for name, path in executables.items()}
    tool_receipts = {
        name: {"path": str(path), "sha256": tool_digests[name]} for name, path in executables.items()
    }
    upstream = {
        "version": source_pin.version,
        "tag": source_pin.extra["tag"],
        "tag_object": source_pin.extra["tag_object"],
        "revision": source_pin.extra["revision"],
        "archive_sha256": source_pin.sha256,
    }
    downstream = {
        "revision": downstream_revision,
        "sources_lock_sha256": hashing.sha256_file(ROOT / "sources.lock.json"),
        "dirty": downstream_dirty,
        "patches": {
            patch.name: hashing.sha256_file(patch) for patch in sorted((ROOT / "patches").glob("*.patch"))
        },
    }
    host = {"os": target.os, "machine": target.machine, "target": target.triple}
    built = []
    builder = seed
    builder_sha256 = hashing.sha256_file(builder)
    for name in stages:
        check_interrupted()
        build_recipe = {
            "stage": name,
            "builder_sha256": builder_sha256,
            "musl_headers_sha256": musl.sha256,
            "flags": zig_build_flags(native),
            "bridge_build_type": "Release",
            "tools": tool_digests,
        }
        recipe = {
            "schema_version": 1,
            "upstream": upstream,
            "downstream": downstream,
            "llvm": sdk_receipt,
            "host": host,
            "build": build_recipe,
        }
        build_id = hashlib.sha256(json.dumps(recipe, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        compiler, link_inputs = compile_stage(
            native=native,
            builder=builder,
            source_archive=source_archive,
            version=source_pin.version,
            build_id=build_id,
            sdk=sdk,
            headers=headers,
            cmake=cmake,
            ninja=ninja,
            work=work / name,
            env=env,
            maxrss=maxrss,
        )
        compiler_sha256 = hashing.sha256_file(compiler)
        provenance_path = compiler.parent.parent / "share" / "zig-build" / "identity.json"
        provenance_path.parent.mkdir(parents=True)
        identity = {
            **recipe,
            "build_id": build_id,
            "compiler_sha256": compiler_sha256,
        }
        write_json(provenance_path, identity)
        require_no_build_paths(compiler.parent.parent, ROOT)
        built.append({
            "stage": name,
            "build_id": build_id,
            "builder_sha256": builder_sha256,
            "compiler_sha256": compiler_sha256,
            "llvm_link_inputs": link_inputs,
        })
        print(f"{name}: {compiler}", flush=True)
        builder = compiler
        builder_sha256 = compiler_sha256
    check_interrupted()
    receipt = {
        "schema_version": 1,
        "target": target.triple,
        "source_sha256": source_pin.sha256,
        "seed_sha256": seed_pin.sha256,
        "llvm": sdk_receipt,
        "stages": built,
        **({"packaged_stage": "stage2"} if "stage2" in stages else {}),
        "build_tools": tool_receipts,
    }
    write_json(work / "build-receipt.json", receipt)


def main() -> int:
    try:
        directory, revision, maxrss_text, *mode = sys.argv[1:]
        if not directory:
            raise ValueError("set LLVM_RELEASE_DIR to the verified local producer artifact directory")
        if mode not in ([], ["--stage1-only"]):
            raise ValueError(f"unknown build mode {' '.join(mode)}")
        if maxrss_text and not maxrss_text.isdigit():
            raise ValueError(f"ZIG_MAXRSS must be a byte count, not {maxrss_text!r}")
        stages = ("stage1",) if mode else ("stage1", "stage2")
        build_native(Path(directory).resolve(strict=True), revision, stages, int(maxrss_text) if maxrss_text else None)
    except (
        locks.LockError, locks.FetchError, tools.ToolError, targets.UnsupportedTargetError, elf.ELFError,
        OSError, ValueError, tarfile.TarError, subprocess.SubprocessError,
    ) as error:
        print(f"zig-build: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(run_cli(main, usage="Usage: build.py LLVM_RELEASE_DIR LLVM_PRODUCER_REVISION [--stage1-only]"))
