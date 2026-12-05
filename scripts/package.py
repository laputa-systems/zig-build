import filecmp
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory

from buildlib import elf, hashing, locks, release, targets

from build import build_environment, native_build_target, verify_macho_dependencies
from fetch import ROOT, WORK
from prepare import unpack
from process import check_interrupted, run_cli, run_owned
from qualify import compare_native


def stage2(build: Path) -> tuple[Path, dict[str, str]]:
    prefix = build / "stage2" / "stage"
    identity = prefix / "share" / "zig-build" / "identity.json"
    compiler = prefix / "bin" / "zig"
    actual = hashing.sha256_file(compiler)
    fields = subprocess.check_output(
        [
            "jaq", "-er", "--arg", "sha256", actual,
            ("select(.schema_version == 1 and .build.stage == \"stage2\" and .compiler_sha256 == $sha256) "
             "| [.upstream.version, .host.target, .downstream.revision, .downstream.sources_lock_sha256, "
             ".build_id, .compiler_sha256, (.downstream.dirty | tostring)] | @tsv"),
            identity,
        ],
        text=True,
    ).rstrip("\n")
    names = ("version", "target", "revision", "source_lock", "build_id", "compiler_sha256", "dirty")
    result = dict(zip(names, fields.split("\t"), strict=True))
    if not hashing.is_sha256(result["build_id"]) or result["dirty"] not in {"true", "false"}:
        raise ValueError(f"{identity}: invalid compiler identity")
    if not (prefix / "lib" / "zig" / "std" / "std.zig").is_file():
        raise ValueError(f"{prefix}: expected the installed Zig standard library")
    return prefix, result


def pack(prefix: Path, identity: dict[str, str], directory: Path) -> Path:
    check_interrupted()
    version = identity["version"]
    target = identity["target"]
    filename = release.archive_name("zig", version, target)
    manifest_name = release.manifest_name("zig", version, target)
    with TemporaryDirectory(prefix=".package-zig-", dir=directory.parent) as work:
        staged = Path(work)
        stage_archive(prefix, identity, staged / filename)
        check_interrupted()
        for asset in directory.iterdir():
            if asset.name in {filename, manifest_name, "SHA256SUMS"}:
                continue
            os.link(asset, staged / asset.name, follow_symlinks=False)
        sums = release.write_sha256sums(staged)
        check_interrupted()
        for artifact in (staged / filename, staged / manifest_name, sums):
            artifact.replace(directory / artifact.name)
    return directory / filename


def stage_archive(prefix: Path, identity: dict[str, str], archive: Path) -> None:
    release.create_archive(prefix, archive, mtime=0, prefix=archive.name.removesuffix(".tar.xz"))
    check_interrupted()
    sha256, size = hashing.digest_file(archive)
    check_interrupted()
    manifest = release.build_manifest(
        product="zig",
        version=identity["version"],
        target=identity["target"],
        source_revision=identity["revision"],
        sources_lock_sha256=identity["source_lock"],
        extra={
            "sha256": sha256,
            "size": size,
            "build_id": identity["build_id"],
            "compiler_sha256": identity["compiler_sha256"],
            "build_dirty": identity["dirty"] == "true",
            "packaged_stage": "stage2",
        },
    )
    release.write_manifest(archive.parent, manifest)


def package(build: Path, output: Path) -> None:
    prefix, identity = stage2(build)
    output.mkdir(parents=True, exist_ok=True)
    print(pack(prefix, identity, output))


def verify(
    build: Path, output: Path, *, extracted_smoke: bool = False, debugger: Path | None = None
) -> None:
    prefix, identity = stage2(build)
    target = identity["target"]
    version = identity["version"]
    archive = output / release.archive_name("zig", version, target)
    release.verify_sha256sums(output)
    sha256, size = hashing.digest_file(archive)
    manifest = output / release.manifest_name("zig", version, target)
    subprocess.run(
        [
            "jaq", "-e", "--arg", "target", target, "--arg", "version", version,
            "--arg", "build_id", identity["build_id"], "--arg", "sha256", sha256,
            "--arg", "revision", identity["revision"], "--arg", "source_lock", identity["source_lock"],
            "--arg", "compiler_sha256", identity["compiler_sha256"],
            "--argjson", "size", str(size),
            ("select(.schema_version == 1 and .product == \"zig\" and .target == $target "
             "and .version == $version and .packaged_stage == \"stage2\" "
             "and .source_revision == $revision and .sources_lock_sha256 == $source_lock "
             "and .compiler_sha256 == $compiler_sha256 "
             "and .build_id == $build_id and .sha256 == $sha256 and .size == $size)"),
            manifest,
        ],
        stdout=subprocess.DEVNULL,
        check=True,
    )
    with TemporaryDirectory(prefix="verify-zig-", dir=WORK) as work:
        env = {**build_environment(), "TMPDIR": work}
        staged = unpack(archive, Path(work) / "relocated prefix")
        if staged.name != archive.name.removesuffix(".tar.xz"):
            raise ValueError("archive prefix differs from the release asset name")
        zig = staged / "bin" / "zig"
        if hashing.sha256_file(zig) != identity["compiler_sha256"]:
            raise ValueError("archive compiler digest differs from stage 2")
        identity_file = Path("share/zig-build/identity.json")
        if hashing.sha256_file(staged / identity_file) != hashing.sha256_file(prefix / identity_file):
            raise ValueError("archive provenance differs from stage 2")
        if target == "aarch64-apple-darwin":
            verify_macho_dependencies(zig, env)
        elif elf.interpreter(zig) is not None or elf.dependencies(zig):
            raise ValueError("archive compiler has an ELF interpreter or dynamic dependency")
        sdk_roots = list((build / "sdk").iterdir())
        if len(sdk_roots) != 1:
            raise ValueError("expected one LLVM SDK prefix in the build directory")
        nm = sdk_roots[0] / "bin" / "llvm-nm"
        test_dir = ROOT / "tests"
        run_owned(["sh", test_dir / "llvm-backends.sh", zig], env=env)
        run_owned(["sh", test_dir / "clang-bridge.sh", zig, nm], env=env)
        run_owned(
            ["sh", test_dir / "provenance.sh", build / "stage1" / "stage", staged, version],
            env=env,
        )
        if extracted_smoke:
            run_owned(
                ["sh", test_dir / "qual" / "extracted" / "smoke.sh",
                 staged, sdk_roots[0] / "bin" / "llvm-readelf", version],
                env=env,
            )
        if debugger is not None:
            compare_native(compiler=zig, archive_sha256=sha256, version=version, debugger=debugger)
    print(f"verified {archive}")


def repro(build: Path, other: Path) -> None:
    if build == other:
        raise ValueError("repro requires separate build directories")
    prefix, identity = stage2(build)
    other_prefix, other_identity = stage2(other)
    if identity["build_id"] != other_identity["build_id"]:
        raise ValueError("stage 2 build input identities differ")
    binary_match = filecmp.cmp(prefix / "bin" / "zig", other_prefix / "bin" / "zig", shallow=False)
    with TemporaryDirectory(prefix="repro-zig-", dir=WORK) as work:
        first, second = Path(work) / "first", Path(work) / "second"
        first.mkdir()
        second.mkdir()
        first_archive = pack(prefix, identity, first)
        second_archive = pack(other_prefix, other_identity, second)
        archive_match = filecmp.cmp(first_archive, second_archive, shallow=False)
    print(f"independent compiler bytes match: {binary_match}")
    print(f"independent archive bytes match: {archive_match}")
    if not binary_match or not archive_match:
        raise ValueError("reproducibility check failed")


def clean(build: Path) -> None:
    if build.parent != WORK or not build.name.startswith("zig-build-"):
        raise ValueError("clean requires a build directory created by this checkout")
    if not (build / "build-receipt.json").is_file():
        raise ValueError("clean requires a completed build directory")
    shutil.rmtree(build)


def main() -> int:
    try:
        command, directory, argument = sys.argv[1:]
        if not directory:
            raise ValueError("set BUILD_DIR to the build directory printed by make build")
        build = Path(directory).resolve(strict=True)
        match command:
            case "package":
                package(build, Path(argument).resolve())
            case "verify":
                verify(build, Path(argument).resolve(strict=True))
            case "qualify-extracted":
                verify(build, Path(argument).resolve(strict=True), extracted_smoke=True)
            case "qualify":
                debugger = os.environ.get("QUALIFY_DEBUGGER")
                if not debugger or not Path(debugger).is_absolute() or not os.access(debugger, os.X_OK):
                    raise ValueError("set DEBUGGER to the absolute path of the native debugger")
                native = native_build_target().zig
                if os.environ.get("QUALIFY_TARGET") != native:
                    raise ValueError(f"the native qualification path on this host requires TARGET={native}")
                verify(build, Path(argument).resolve(strict=True), debugger=Path(debugger))
            case "repro":
                if not argument:
                    raise ValueError("set REPRO_BUILD_DIR to a second independent build")
                repro(build, Path(argument).resolve(strict=True))
            case "clean":
                clean(build)
            case _:
                raise ValueError(f"unknown operation {command}")
    except (
        OSError, ValueError, elf.ELFError, locks.LockError, locks.FetchError,
        release.ReleaseError, targets.UnsupportedTargetError,
        subprocess.SubprocessError, tarfile.TarError,
    ) as error:
        print(f"zig-build: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(run_cli(main, usage="Usage: package.py OPERATION BUILD_DIR ARGUMENT"))
