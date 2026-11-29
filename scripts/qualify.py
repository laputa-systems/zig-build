import hashlib
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from tempfile import mkdtemp
from typing import TypedDict

from buildlib import hashing, locks

from build import build_environment, native_build_target, write_json
from fetch import ROOT, WORK, fetch_source
from prepare import prepare_source, unpack
from process import check_interrupted, run_owned


RETAINED_ARCHITECTURES = ("x86", "aarch64", "bpf", "wasm")
EXCLUDED_PLATFORMS = {
    "linux": ("darwin", "freebsd", "netbsd", "openbsd", "spirv", "windows"),
    "macos": ("freebsd", "linux", "netbsd", "openbsd", "spirv", "windows"),
}
DEBUGGER_OPTIONS = {"linux": "gdb", "macos": "lldb"}
SUMMARY = re.compile(
    r"^Build Summary: (?P<steps_passed>\d+)/(?P<steps_total>\d+) steps succeeded.*"
    r"; (?P<tests_passed>\d+)/(?P<tests_total>\d+) tests passed"
)


STEP = re.compile(r"^(?P<indent>[ |]*)\+- (?P<name>.*)$")
STEP_STATUS = re.compile(
    r" (?P<status>success|failure|skipped|transitive skip|transitive failure|cached|\(reused\)|\d+ (?:pass|fail|skip|crash|leak|timeout)\b.*?)"
    r"(?: \d+(?:\.\d+)?(?:ns|us|µs|ms|s|m|h))?(?: MaxRSS:\S+)?$"
)
FAILED_STATUS = re.compile(r"^failure$|\b[1-9]\d* (?:fail|crash|leak|timeout)\b")
FAILED_TEST = re.compile(r"^error: '(?P<name>.+)' failed:$")
NOT_A_ROOT = ("error:", "warning:", "info:", "note:", "Build Summary:")
class MatrixRun(TypedDict):
    exit_code: int
    summary: dict[str, int]
    failed_steps: list[str]
    compiler_sha256: str
    started_at: str
    finished_at: str


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def tree_digest(source: Path) -> str:
    fingerprint = hashlib.sha256()
    for entry in sorted(source.rglob("*")):
        relative = entry.relative_to(source)
        if entry.is_symlink():
            fingerprint.update(os.fsencode(relative) + b"\0link\0" + os.fsencode(entry.readlink()) + b"\0")
        elif entry.is_file():
            with entry.open("rb") as data:
                digest = hashlib.file_digest(data, "sha256").digest()
            fingerprint.update(os.fsencode(relative) + b"\0file\0" + digest)
    return fingerprint.hexdigest()


def failed_steps(log: Path) -> list[str]:
    """Return each failing step and test as its path through the build step tree."""
    failures = set()
    path: list[tuple[int, str]] = []
    with log.open(errors="replace") as output:
        for line in output:
            line = line.rstrip("\n")
            if match := STEP.match(line):
                depth, node = len(match["indent"]), match["name"]
            elif line and not line[0].isspace() and not line.startswith(NOT_A_ROOT):
                depth, node = -1, line
            else:
                if (test := FAILED_TEST.match(line)) and path:
                    failures.add(" > ".join([*(name for _, name in path), test["name"]]))
                continue
            status = STEP_STATUS.search(node)
            name = node[: status.start()] if status else node
            path = [entry for entry in path if entry[0] < depth]
            path.append((depth, name))
            if status and FAILED_STATUS.search(status["status"]):
                failures.add(" > ".join(name for _, name in path))
    return sorted(failures)


def native_os(zig_target: str) -> str:
    return zig_target.split("-")[1]


def native_matrix_args(version: str, debugger: Path, host_os: str) -> list[str]:
    return [
        "-j2", "-Denable-llvm=true", f"-Dversion-string={version}",
        f"-D{DEBUGGER_OPTIONS[host_os]}={debugger}",
        *(f"-Dtest-target-filter={arch}" for arch in RETAINED_ARCHITECTURES),
        *(f"-Dskip-{platform}=true" for platform in EXCLUDED_PLATFORMS[host_os]),
    ]


def run_matrix(*, compiler: Path, source: Path, args: list[str], work: Path) -> MatrixRun:
    work.mkdir()
    env = {**build_environment(), "ZIG_GLOBAL_CACHE_DIR": str(work / "global-cache")}
    log = work / "matrix.log"
    started_at = utc_now()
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
    summary: dict[str, int] = {}
    with log.open(errors="replace") as output:
        for line in output:
            if match := SUMMARY.match(line):
                summary = {name: int(value) for name, value in match.groupdict().items()}
                break
    return {
        "exit_code": exit_code,
        "summary": summary,
        "failed_steps": failed_steps(log),
        "compiler_sha256": hashing.sha256_file(compiler),
        "started_at": started_at,
        "finished_at": utc_now(),
    }


def compare_native(
    *, compiler: Path, archive_sha256: str, version: str, debugger: Path
) -> None:
    work = Path(mkdtemp(prefix="qualify-zig-", dir=WORK))
    print(f"native matrix directory: {work}", flush=True)
    sources = locks.load_sources(ROOT / "sources.lock.json")
    source_archive = fetch_source(sources.get("zig"))
    oracle_pin = sources.get(native_build_target().oracle_pin)
    oracle = unpack(fetch_source(oracle_pin), work / "oracle-binary") / "zig"
    if subprocess.check_output([oracle, "version"]) != (version + "\n").encode():
        raise ValueError("the behavior oracle reports a different Zig version")
    args = native_matrix_args(version, debugger, native_os(native_build_target().zig))
    debugger_sha256 = hashing.sha256_file(debugger)
    runs: dict[str, MatrixRun] = {}
    for name, zig in (("oracle", oracle), ("candidate", compiler)):
        check_interrupted()
        source = prepare_source(source_archive, work / f"{name}-source")
        inputs = {
            "schema_version": 1,
            "lane": name,
            "compiler_sha256": hashing.sha256_file(zig),
            "archive_sha256": archive_sha256 if name == "candidate" else None,
            "fixture_tree_sha256": tree_digest(source),
            "debugger_sha256": debugger_sha256,
            "test_umask": "022",
            "args": args,
            "started_at": utc_now(),
        }
        write_json(work / f"{name}-inputs.json", inputs)
        print(f"running the {name} matrix: fixture {inputs['fixture_tree_sha256']}", flush=True)
        runs[name] = run_matrix(compiler=zig, source=source, args=args, work=work / name)
        write_json(work / f"{name}.json", {**inputs, **runs[name]})
        print(f"{name}: exit {runs[name]['exit_code']}, {runs[name]['summary']}", flush=True)
    oracle_run, candidate_run = runs["oracle"], runs["candidate"]
    passed = (
        oracle_run["exit_code"] == 0
        and candidate_run["exit_code"] == 0
        and oracle_run["summary"].get("tests_passed", 0) > 0
        and oracle_run["summary"] == candidate_run["summary"]
        and oracle_run["failed_steps"] == candidate_run["failed_steps"]
    )
    report = {
        "schema_version": 1,
        "archive_sha256": archive_sha256,
        "debugger_sha256": debugger_sha256,
        "args": args,
        "runs": runs,
        "candidate_only_failures": sorted(set(candidate_run["failed_steps"]) - set(oracle_run["failed_steps"])),
        "matrix_passed": passed,
    }
    path = work / "results.json"
    write_json(path, report)
    print(path)
    if not passed:
        raise ValueError("the native functional matrix is incomplete or differs from the oracle")
