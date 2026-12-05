import json
import os
import selectors
import signal
import subprocess
import sys
import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory

from buildlib import hashing, locks, release, targets, tools

from build import (
    LLVM_VERSION, NATIVE_TARGETS, check_macho_dependencies, native_build_target, open_sdk, require_no_build_paths,
    zig_build_flags,
)
from fetch import ROOT, WORK, fetch_source, install_tool
from package import pack, stage2
from prepare import prepare_source
from producer_pin import load_producer_revision
from producer_recipe import ALPINE_KEY, ALPINE_REPOSITORIES, serve_from_alpine_repository
from qualify import compare_native, failed_steps, native_matrix_args, native_os, run_matrix
from release import TARGETS, assemble


def check_macho_allowlist() -> None:
    system = "\t/usr/lib/libSystem.B.dylib (compatibility version 1.0.0, current version 1.0.0)\n"
    libcxx = "\t/usr/lib/libc++.1.dylib (compatibility version 1.0.0, current version 1.0.0)\n"
    framework = "\t/System/Library/Frameworks/CoreFoundation.framework/Versions/A/CoreFoundation (version 1)\n"
    check_macho_dependencies("compiler:\n" + system + libcxx + framework)
    for output in ("compiler:\n" + system, "compiler:\n" + system + libcxx + "\t/tmp/evil.dylib (version 1)\n"):
        try:
            check_macho_dependencies(output)
        except ValueError:
            continue
        raise ValueError("Mach-O dependency check accepted an invalid dependency set")


def check_cpu_floor() -> None:
    expected = {
        "x86_64-unknown-linux-musl": ("x86_64_v3+adx+aes+pclmul", ("-march=x86-64-v3", "-madx", "-maes", "-mpclmul")),
        "aarch64-unknown-linux-musl": ("generic+aes+sha2", ("-march=armv8-a+crypto",)),
        "aarch64-apple-darwin": ("apple_m1", ("-mcpu=apple-m1",)),
    }
    for triple, native in NATIVE_TARGETS.items():
        cpu, clang_flags = expected[triple]
        zig_cpus = [flag for flag in zig_build_flags(native) if flag.startswith("-Dcpu=")]
        if (native.cpu, native.clang_cpu_flags, zig_cpus) != (cpu, clang_flags, [f"-Dcpu={cpu}"]):
            raise ValueError(f"{triple} does not build for the fleet CPU floor: {native}, {zig_cpus}")
    if set(NATIVE_TARGETS) != set(expected):
        raise ValueError(f"the CPU floor check does not cover {sorted(set(NATIVE_TARGETS) ^ set(expected))}")


def check_sdk_archive_digest(work: Path) -> None:
    target = targets.target_for_triple(native_build_target().triple)
    stem = f"llvm-{LLVM_VERSION}-{target.triple}"
    revision = "1" * 40
    musl_version = "1.2.6"
    manifest = {
        "schema_version": 1,
        "product": "llvm",
        "version": LLVM_VERSION,
        "target": target.triple,
        "source_revision": revision,
        "build_dirty": False,
        "musl_version": musl_version,
        "sdk_version": "27.2",
        "deployment_target": "13.0",
        "sources_lock_sha256": "2" * 64,
        "sha256": "3" * 64,
        "size": 4,
    }
    (work / f"{stem}.manifest.json").write_text(json.dumps(manifest))
    (work / f"{stem}.tar.xz").write_bytes(b"fake")
    try:
        open_sdk(work, revision, target, musl_version, work)
    except ValueError as error:
        if not str(error).endswith("bytes do not match the producer manifest"):
            raise
    else:
        raise ValueError("the build accepted bytes that do not match the producer manifest")


def check_deterministic_package(work: Path, version: str) -> None:
    build = work / "package-build"
    prefix = build / "stage2" / "stage"
    compiler = prefix / "bin" / "zig"
    compiler.parent.mkdir(parents=True)
    compiler.write_bytes(b"compiler fixture")
    compiler.chmod(0o755)
    library = prefix / "lib" / "zig" / "std" / "std.zig"
    library.parent.mkdir(parents=True)
    library.write_text("library fixture\n")
    identity = prefix / "share" / "zig-build" / "identity.json"
    identity.parent.mkdir(parents=True)
    identity.write_text(json.dumps({
        "schema_version": 1,
        "build": {"stage": "stage2"},
        "upstream": {"version": version},
        "host": {"target": native_build_target().triple},
        "downstream": {"revision": "1" * 40, "sources_lock_sha256": "2" * 64, "dirty": False},
        "build_id": "3" * 64,
        "compiler_sha256": hashing.sha256_file(compiler),
    }))
    first, second = work / "package-first", work / "package-second"
    first.mkdir()
    second.mkdir()
    extra = first / "release-notes.txt"
    extra.write_text("release notes fixture\n")
    source, fields = stage2(build)
    archive = pack(source, fields, first)
    os.utime(compiler, (42, 42))
    repacked = pack(source, fields, second)
    if hashing.sha256_file(archive) != hashing.sha256_file(repacked):
        raise ValueError("repacking changed archive bytes after a timestamp-only change")
    release.verify_sha256sums(first)
    if extra.read_text() != "release notes fixture\n":
        raise ValueError("packaging changed an existing release asset")
    symlink = first / "release-notes-link.txt"
    symlink.symlink_to(extra)
    try:
        pack(source, fields, first)
    except release.ReleaseError as error:
        if symlink.name not in str(error):
            raise
    else:
        raise ValueError("packaging accepted a symlink as a release asset")
    finally:
        symlink.unlink()
    release.verify_sha256sums(first)
    with tarfile.open(archive) as payload:
        expected = f"{archive.name.removesuffix('.tar.xz')}/bin/zig"
        contents = payload.extractfile(expected)
        if contents is None:
            raise ValueError("the archive compiler is not a file")
        with contents:
            if contents.read() != compiler.read_bytes():
                raise ValueError("the archive does not preserve stage 2's compiler")


def check_release_assembly(work: Path, version: str) -> None:
    dist = work / "release-fixture"
    dist.mkdir()
    lock_path = work / "qualified.lock.json"
    source, dispatch = "1" * 40, "2" * 40
    lock = {"schema_version": 1, "source_revision": source, "producer_revision": "3" * 40, "archives": []}
    for target in sorted(TARGETS):
        name = release.archive_name("zig", version, target)
        archive = dist / name
        archive.write_bytes(f"qualified {target}".encode())
        digest, size = hashing.digest_file(archive)
        lock["archives"].append({"target": target, "archive": name, "sha256": digest, "size": size})
        manifest = release.build_manifest(
            product="zig", version=version, target=target, source_revision=source,
            sources_lock_sha256="4" * 64,
            extra={"sha256": digest, "size": size, "build_dirty": False, "packaged_stage": "stage2"},
        )
        release.write_manifest(dist, manifest)
    lock_path.write_text(json.dumps(lock))
    assemble(dist, lock_path)
    release.verify_sha256sums(dist)
    (dist / "SHA256SUMS").unlink()

    def rejects(reason: str, diagnostic: str) -> None:
        try:
            assemble(dist, lock_path)
        except ValueError as error:
            if diagnostic not in str(error):
                raise
            if (dist / "SHA256SUMS").exists():
                raise ValueError(f"{reason} wrote checksums before rejecting")
        else:
            raise ValueError(f"release assembly accepted {reason}")

    archive = dist / lock["archives"][0]["archive"]
    data = archive.read_bytes()
    archive.unlink()
    rejects("a missing asset", "release inventory differs")
    archive.write_bytes(data)
    extra = dist / "unexpected"
    extra.write_text("extra")
    rejects("an extra asset", "release inventory differs")
    extra.unlink()
    manifest_path = dist / (archive.name.removesuffix(".tar.xz") + ".manifest.json")
    original = manifest_path.read_text()
    manifest = json.loads(original)
    manifest["source_revision"] = dispatch
    manifest_path.write_text(json.dumps(manifest))
    rejects("a manifest naming the dispatch commit", "manifest does not match")
    manifest["source_revision"] = source
    manifest["build_dirty"] = True
    manifest_path.write_text(json.dumps(manifest))
    rejects("a dirty manifest", "manifest does not match")
    manifest_path.write_text(original)
    archive.write_bytes(b"x" * len(data))
    rejects("an archive with a different digest", "archive differs from qualification")
    archive.unlink()
    real = work / "symlink-payload"
    real.write_bytes(data)
    archive.symlink_to(real)
    rejects("a symlinked asset", "must be regular files")
    archive.unlink()
    archive.write_bytes(data)
    lock["source_revision"] = None
    lock_path.write_text(json.dumps(lock))
    rejects("a null source revision", "requires a full source_revision")
    lock["source_revision"] = source
    lock["archives"].pop()
    lock_path.write_text(json.dumps(lock))
    rejects("a missing qualified target", "one archive per target")


def check_build_path_scan(work: Path) -> None:
    prefix = work / "path-scan"
    identity = prefix / "share" / "zig-build" / "identity.json"
    identity.parent.mkdir(parents=True)
    identity.write_text(json.dumps({"tools": {"clang": "3" * 64}}))
    require_no_build_paths(prefix, ROOT)
    (prefix / "share" / "zig-build" / "notes.txt").write_bytes(b"built in " + str(ROOT / ".work").encode())
    try:
        require_no_build_paths(prefix, ROOT)
    except ValueError as error:
        if "notes.txt" not in str(error):
            raise
    else:
        raise ValueError("the build accepted an installed file that records the checkout path")


def check_build_cancellation(signum: signal.Signals) -> None:
    command = """
import os
import sys
from process import run_cli, run_owned

child = "import os, signal; print(os.getpid(), flush=True); signal.pause()"
raise SystemExit(run_cli(lambda: run_owned([sys.executable, "-c", child], env=dict(os.environ))))
"""
    with subprocess.Popen(
        [sys.executable, "-B", "-c", command],
        cwd=ROOT / "scripts",
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ) as controller:
        assert controller.stdout is not None
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(controller.stdout, selectors.EVENT_READ)
                if not selector.select(timeout=15):
                    raise ValueError("the cancellation fixture did not start")
                child_pid = int(controller.stdout.readline())
        finally:
            controller.send_signal(signum)
        _, diagnostic = controller.communicate(timeout=15)
        if controller.returncode != -signum or "interrupted" not in diagnostic:
            raise ValueError(f"the build did not cleanly propagate {signum.name}: {diagnostic}")
        try:
            os.kill(child_pid, 0)
        except ProcessLookupError:
            return
        raise ValueError("the cancelled build left an unreaped child process")


def check_functional_permissions(work: Path) -> None:
    compiler = work / "matrix-compiler"
    compiler.write_text("#!/bin/sh\nmkdir compiled-fixture\n")
    compiler.chmod(0o700)
    previous = os.umask(0o077)
    try:
        run = run_matrix(compiler=compiler, source=work, args=[], work=work / "matrix")
    finally:
        os.umask(previous)
    if run["exit_code"] or (work / "compiled-fixture").stat().st_mode & 0o777 != 0o755:
        raise ValueError("the functional fixture did not get group and other execute permission")


def check_native_matrix_options() -> None:
    filters = [
        "-Dtest-target-filter=x86", "-Dtest-target-filter=aarch64", "-Dtest-target-filter=bpf",
        "-Dtest-target-filter=wasm",
    ]
    expected = {
        "x86_64-linux-musl": [
            "-j2", "-Denable-llvm=true", "-Dversion-string=0.17.1", "-Dgdb=/gdb", *filters,
            "-Dskip-darwin=true", "-Dskip-freebsd=true", "-Dskip-netbsd=true",
            "-Dskip-openbsd=true", "-Dskip-spirv=true", "-Dskip-windows=true",
        ],
        "aarch64-macos": [
            "-j2", "-Denable-llvm=true", "-Dversion-string=0.17.1", "-Dlldb=/lldb", *filters,
            "-Dskip-freebsd=true", "-Dskip-linux=true", "-Dskip-netbsd=true",
            "-Dskip-openbsd=true", "-Dskip-spirv=true", "-Dskip-windows=true",
        ],
    }
    debuggers = {"x86_64-linux-musl": Path("/gdb"), "aarch64-macos": Path("/lldb")}
    for zig_target, options in expected.items():
        args = native_matrix_args("0.17.1", debuggers[zig_target], native_os(zig_target))
        if args != options or not callable(compare_native):
            raise ValueError(f"the native matrix options changed for {zig_target}: {args}")


def check_failed_step_names(work: Path) -> None:
    log = work / "failures.log"
    log.write_text(
        "test-functional\n"
        "+- test-c-abi\n"
        "   +- run test c-abi-v3\n"
        "      +- compile test c-abi-v3 debug x86_64-linux-musl failure\n"
        "error: '+false-deps-lzcnt-tzcnt' is not a recognized feature for this target (ignoring feature)\n"
        "Build Summary: 3/6 steps succeeded (1 skipped); 9/11 tests passed\n"
        "test-functional transitive failure\n"
        "+- test-cases success\n"
        "|  +- run exe safety.exact division failure - vectors success 10ms\n"
        "|  +- compile exe safety.exact division failure - vectors debug x86_64-linux success 1s MaxRSS:163M\n"
        "+- test-c-abi transitive failure\n"
        "|  +- run test c-abi-v3 transitive failure\n"
        "|     +- compile test c-abi-v3 debug x86_64-linux-musl failure 2s MaxRSS:90M\n"
        "+- test-modules\n"
        "   +- run test std-debug 3365 pass, 38 skip, 1 fail (3404 total) 4m MaxRSS:1G\n"
        "error: 'tar.test.executable bit' failed:\n"
        "       lib/std/testing.zig:584:14: 0x6daa99 in expect (test)\n"
    )
    expected = [
        "test-functional > test-c-abi > run test c-abi-v3 > compile test c-abi-v3 debug x86_64-linux-musl",
        "test-functional > test-modules > run test std-debug",
        "test-functional > test-modules > run test std-debug > tar.test.executable bit",
    ]
    if failed_steps(log) != expected:
        raise ValueError(f"failed step names differ: {failed_steps(log)}")


def check_producer_pin(work: Path) -> None:
    lock = work / "producer.lock.json"
    revision = "a" * 40
    lock.write_text(json.dumps({"producer_revision": revision}), encoding="utf-8")
    if load_producer_revision(lock) != revision:
        raise ValueError("producer pin reader changed a valid revision")
    lock.write_text(json.dumps({"producer_revision": ""}), encoding="utf-8")
    if load_producer_revision(lock) is not None:
        raise ValueError("producer pin reader accepted an empty revision")
    lock.write_text(json.dumps({"producer_revision": "not-a-commit"}), encoding="utf-8")
    try:
        load_producer_revision(lock)
    except ValueError:
        return
    raise ValueError("producer pin reader accepted an invalid revision")


def check_producer_recipe() -> None:
    upstream = (
        "FROM alpine:3.24.2@sha256:" + "2" * 64 + "\n"
        "ENV PATH=$PATH:/opt/laputa/bin\n"
        "\n"
        "RUN apk add --no-cache \\\n"
        "    xz=5.8.4-r0\n"
    )
    served = serve_from_alpine_repository(upstream)
    lines = served.splitlines()
    if lines[1] != ALPINE_KEY or lines[4] != f"RUN apk add --no-cache {ALPINE_REPOSITORIES} \\":
        raise ValueError(f"producer recipe was not moved to the stuff Alpine repository:\n{served}")
    if serve_from_alpine_repository(served) != served:
        raise ValueError("producer recipe rewrite changed a recipe that already uses the stuff Alpine repository")
    rejected = (
        "FROM alpine AS one\nFROM alpine AS two\nRUN apk add --no-cache xz=5.8.4-r0\n",
        "FROM alpine\nRUN apk add --no-cache --repository=https://dl-cdn.alpinelinux.org/alpine/edge/main xz\n",
    )
    for recipe in rejected:
        try:
            serve_from_alpine_repository(recipe)
        except ValueError:
            continue
        raise ValueError(f"producer recipe rewrite accepted:\n{recipe}")


def main() -> int:
    try:
        target = targets.native_target()
        source_lock = locks.load_sources(ROOT / "sources.lock.json")
        tool_lock = tools.load_lock(ROOT / "locks" / "tools.lock.json")
        cmake = install_tool(tool_lock, "cmake", target) / "cmake"
        ninja = install_tool(tool_lock, "gluon", target) / "ninja"
        check_build_cancellation(signal.SIGINT)
        check_build_cancellation(signal.SIGTERM)
        check_macho_allowlist()
        check_cpu_floor()
        check_producer_recipe()
        with TemporaryDirectory(prefix="test-inputs-", dir=WORK) as work:
            check_producer_pin(Path(work))
            check_release_assembly(Path(work), source_lock.get("zig").version)
            check_sdk_archive_digest(Path(work))
            check_deterministic_package(Path(work), source_lock.get("zig").version)
            check_build_path_scan(Path(work))
            check_functional_permissions(Path(work))
            check_failed_step_names(Path(work))
            check_native_matrix_options()
            source = prepare_source(fetch_source(source_lock.get("zig")), Path(work) / "source")
            subprocess.run(
                ["sh", ROOT / "tests" / "llvm-version.sh", cmake, ninja, source],
                check=True,
            )
    except (
        locks.LockError,
        locks.FetchError,
        tools.ToolError,
        release.ReleaseError,
        targets.UnsupportedTargetError,
        OSError,
        ValueError,
        tarfile.TarError,
        subprocess.SubprocessError,
    ) as error:
        print(f"zig-build: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
