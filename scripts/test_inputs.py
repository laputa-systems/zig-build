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

from build import LLVM_VERSION, native_build_target, open_sdk, require_no_build_paths
from fetch import ROOT, WORK, fetch_source, install_tool
from package import pack, stage2
from prepare import prepare_source
from qualify import compare_native, failed_steps, native_matrix_args, run_matrix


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
    args = native_matrix_args("0.17.1", Path("/gdb"))
    expected = [
        "-j2", "-Denable-llvm=true", "-Dversion-string=0.17.1", "-Dgdb=/gdb",
        "-Dtest-target-filter=x86", "-Dtest-target-filter=aarch64", "-Dtest-target-filter=bpf",
        "-Dtest-target-filter=wasm", "-Dskip-darwin=true", "-Dskip-freebsd=true", "-Dskip-netbsd=true",
        "-Dskip-openbsd=true", "-Dskip-spirv=true", "-Dskip-windows=true",
    ]
    if args != expected or not callable(compare_native):
        raise ValueError(f"the native matrix options changed: {args}")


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


def main() -> int:
    try:
        target = targets.native_target()
        source_lock = locks.load_sources(ROOT / "sources.lock.json")
        tool_lock = tools.load_lock(ROOT / "locks" / "tools.lock.json")
        cmake = install_tool(tool_lock, "cmake", target) / "cmake"
        ninja = install_tool(tool_lock, "gluon", target) / "ninja"
        check_build_cancellation(signal.SIGINT)
        check_build_cancellation(signal.SIGTERM)
        with TemporaryDirectory(prefix="test-inputs-", dir=WORK) as work:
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
