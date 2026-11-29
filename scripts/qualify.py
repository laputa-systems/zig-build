import re
import subprocess
from pathlib import Path
from tempfile import mkdtemp
from typing import TypedDict

from buildlib import hashing, locks

from build import build_environment, write_json
from fetch import ROOT, WORK, fetch_source
from prepare import prepare_source, unpack
from process import check_interrupted, run_owned


RETAINED_ARCHITECTURES = ("x86", "aarch64", "bpf", "wasm")
EXCLUDED_PLATFORMS = ("darwin", "freebsd", "netbsd", "openbsd", "spirv", "windows")
SUMMARY = re.compile(
    r"^Build Summary: (?P<steps_passed>\d+)/(?P<steps_total>\d+) steps succeeded.*"
    r"; (?P<tests_passed>\d+)/(?P<tests_total>\d+) tests passed"
)


class MatrixRun(TypedDict):
    exit_code: int
    summary: dict[str, int]
    compiler_sha256: str


def native_matrix_args(version: str, debugger: Path) -> list[str]:
    return [
        "-j2", "-Denable-llvm=true", f"-Dversion-string={version}", f"-Dgdb={debugger}",
        *(f"-Dtest-target-filter={arch}" for arch in RETAINED_ARCHITECTURES),
        *(f"-Dskip-{platform}=true" for platform in EXCLUDED_PLATFORMS),
    ]


def run_matrix(
    *, compiler: Path, source: Path, args: list[str], work: Path
) -> tuple[int, dict[str, int]]:
    work.mkdir()
    env = {**build_environment(), "ZIG_GLOBAL_CACHE_DIR": str(work / "global-cache")}
    log = work / "matrix.log"
    with log.open("wb") as output:
        exit_code = run_owned(
            [
                compiler, "build", f"--zig-lib={source / 'lib'}", "test-functional",
                "--cache-dir", work / "local-cache", "--color", "off", "--summary", "all", *args,
            ],
            cwd=source,
            env=env,
            log=output,
            check=False,
            umask=0o022,
        )
    with log.open(errors="replace") as output:
        for line in output:
            if match := SUMMARY.match(line):
                return exit_code, {name: int(value) for name, value in match.groupdict().items()}
    return exit_code, {}


def compare_native(
    *, compiler: Path, archive_sha256: str, version: str, debugger: Path
) -> None:
    work = Path(mkdtemp(prefix="qualify-zig-", dir=WORK))
    print(f"native matrix directory: {work}", flush=True)
    sources = locks.load_sources(ROOT / "sources.lock.json")
    source_archive = fetch_source(sources.get("zig"))
    oracle = unpack(fetch_source(sources.get("zig-oracle-x86_64-linux")), work / "oracle-binary") / "zig"
    if subprocess.check_output([oracle, "version"]) != (version + "\n").encode():
        raise ValueError("the behavior oracle reports a different Zig version")
    args = native_matrix_args(version, debugger)
    runs: dict[str, MatrixRun] = {}
    for name, zig in (("oracle", oracle), ("candidate", compiler)):
        check_interrupted()
        print(f"running the {name} matrix", flush=True)
        source = prepare_source(source_archive, work / f"{name}-source")
        exit_code, summary = run_matrix(compiler=zig, source=source, args=args, work=work / name)
        runs[name] = {"exit_code": exit_code, "summary": summary, "compiler_sha256": hashing.sha256_file(zig)}
    oracle_summary = runs["oracle"]["summary"]
    candidate_summary = runs["candidate"]["summary"]
    passed = (
        runs["oracle"]["exit_code"] == 0
        and runs["candidate"]["exit_code"] == 0
        and oracle_summary.get("tests_passed", 0) > 0
        and oracle_summary == candidate_summary
    )
    report = {
        "schema_version": 1,
        "archive_sha256": archive_sha256,
        "debugger_sha256": hashing.sha256_file(debugger),
        "args": args,
        "runs": runs,
        "matrix_passed": passed,
    }
    path = work / "results.json"
    write_json(path, report)
    print(path)
    if not passed:
        raise ValueError("the x86-64 functional matrix is incomplete or differs from the oracle")
