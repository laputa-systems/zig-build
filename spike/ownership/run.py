import concurrent.futures
import os
import re
import resource
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from buildlib import locks
from fetch import fetch_source
from prepare import unpack

FIXTURES = ROOT / "spike" / "ownership" / "fixtures"
SCRATCH = ROOT / ".work" / "tmp" / "ownership"
FIELDS = ("expect", "pair", "property", "runtime")


def header(path: Path) -> dict[str, str]:
    lines = path.read_text().splitlines()
    fields = {}
    for line in lines[:4]:
        match = re.fullmatch(r"// (expect|pair|property|runtime): (.+)", line)
        if not match or match[1] in fields:
            raise ValueError(f"{path}: invalid header")
        fields[match[1]] = match[2]
    if set(fields) != set(FIELDS) or fields["expect"] not in {"accepted", "rejected", "unproven"}:
        raise ValueError(f"{path}: invalid header fields")
    if not re.fullmatch(r"[a-z0-9_]+", fields["pair"]):
        raise ValueError(f"{path}: invalid pair")
    if fields["expect"] == "accepted" and (fields["property"] != "none" or fields["runtime"] != "clean"):
        raise ValueError(f"{path}: accepted fixtures must be clean and have property none")
    if fields["expect"] == "rejected" and (fields["property"] == "none" or fields["runtime"] == "clean"):
        raise ValueError(f"{path}: rejected fixture lacks property")
    if fields["expect"] == "unproven" and "contract" not in fields["property"]:
        raise ValueError(f"{path}: unproven fixture must name the needed contract")
    if fields["runtime"].startswith("invisible") and not re.fullmatch(r"invisible: .+", fields["runtime"]):
        raise ValueError(f"{path}: invisible needs a reason")
    return fields


def run_one(item: tuple[Path, dict[str, str]], zig: Path, run_dir: Path) -> tuple[str, str, str, str, str]:
    path, fields = item
    cache = run_dir / path.parent.name / path.stem
    cache.mkdir(parents=True)
    env = os.environ.copy()
    env.update(TMPDIR=str(cache), ZIG_GLOBAL_CACHE_DIR=str(cache / "global"))
    result = subprocess.run([str(zig), "run", "-O", "Debug", "--cache-dir", str(cache / "local"), str(path)],
                            cwd=cache, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=180)
    output = result.stdout.decode("utf-8", errors="replace")
    (cache / "output.txt").write_text(output)
    compile_error = bool(re.search(r"(?m)^.*?:\d+:\d+: error:|^error:", output))
    safety = any(s in output.lower() for s in ("panic:", "segmentation fault", "error(gpa)", "error(debugallocator)", "memory address", "leak"))
    runtime = fields["runtime"]
    if compile_error or "fixture-start\n" not in output:
        observed, matched = "compile-error / did not start", False
    elif runtime == "clean":
        matched = result.returncode == 0 and not safety
        observed = "clean" if matched else f"exit {result.returncode} / report"
    elif runtime.startswith("invisible: "):
        matched = result.returncode == 0 and not safety
        observed = "invisible" if matched else f"exit {result.returncode} / detected"
    else:
        matched = runtime in output
        observed = "diagnostic" if matched else f"exit {result.returncode}"
    return path.stem, path.parent.name, fields["expect"], observed, "yes" if matched else "NO"


def main() -> int:
    if sys.argv[1:] in (["air"], ["air", "--check"]):
        from air.runner import fixtures as air_fixtures
        return air_fixtures("--check" in sys.argv[2:])
    if sys.argv[1:] == ["borrir"]:
        from borrir.runner import main as borrir_main
        return borrir_main()
    if sys.argv[1:] != ["fixtures"]:
        raise ValueError("usage: run.py fixtures|borrir|air [--check]")
    paths = sorted(FIXTURES.glob("*/*.zig"))
    if not paths:
        raise ValueError("no fixtures")
    items = [(path, header(path)) for path in paths]
    by_path = {p: h for p, h in items}
    for path, fields in items:
        counterpart = path.with_name(fields["pair"] + ".zig")
        if counterpart not in by_path or by_path[counterpart]["pair"] != path.stem:
            raise ValueError(f"{path}: missing reciprocal pair")
        if fields["expect"] == by_path[counterpart]["expect"] or "accepted" not in {fields["expect"], by_path[counterpart]["expect"]}:
            raise ValueError(f"{path}: pair must contain accepted and non-accepted fixtures")
    SCRATCH.mkdir(parents=True, exist_ok=True)
    run_dir = Path(tempfile.mkdtemp(prefix="run-", dir=SCRATCH))
    source = locks.load_sources(ROOT / "sources.lock.json").get("zig-oracle-x86_64-linux")
    zig = unpack(fetch_source(source), run_dir / "oracle") / "zig"
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(pool.map(lambda item: run_one(item, zig, run_dir), items))
    table = ["name | category | expected | runtime | matched", "--- | --- | --- | --- | ---"]
    table.extend(" | ".join(row) for row in rows)
    text = "\n".join(table) + "\n"
    (run_dir / "table.txt").write_text(text)
    print(text, end="")
    return int(any(row[-1] != "yes" for row in rows))


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"ownership: {error}", file=sys.stderr)
        raise SystemExit(1)
