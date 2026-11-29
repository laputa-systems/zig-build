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

from build import FLEET_TARGET, LLVM_VERSION, open_sdk
from fetch import ROOT, WORK, fetch_source, install_tool
from package import pack, stage2
from prepare import prepare_source
from qualify import run_matrix


def check_sdk_archive_digest(work: Path) -> None:
    target = targets.target_for_triple(FLEET_TARGET)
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
        "host": {"target": FLEET_TARGET},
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
        status, _ = run_matrix(compiler=compiler, source=work, args=[], work=work / "matrix")
    finally:
        os.umask(previous)
    if status or (work / "compiled-fixture").stat().st_mode & 0o777 != 0o755:
        raise ValueError("the functional fixture did not get group and other execute permission")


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
            check_functional_permissions(Path(work))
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
