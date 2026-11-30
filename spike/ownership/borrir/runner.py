import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SPIKE = ROOT / "spike" / "ownership"
sys.path.insert(0, str(SPIKE))
from run import FIXTURES, header
from buildlib import locks
from fetch import fetch_source
from prepare import unpack


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def run(args, **kwargs):
    return subprocess.run([str(arg) for arg in args], check=True, **kwargs)


def check_ir(clang, path, output):
    run([clang, "-Wno-override-module", "-x", "ir", "-c", path, "-o", output],
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def verdict(binary, path, output):
    with output.open("wb") as stream:
        result = subprocess.run([str(binary), "check", "--strict", "--no-color", str(path)],
                                stdout=stream, stderr=subprocess.PIPE)
    if result.returncode not in (0, 1) or result.stderr:
        raise ValueError(f"BorrIR failed on {path}: {result.stderr.decode(errors='replace')}")
    with output.open(errors="replace") as stream:
        for line in stream:
            if "error[E0000]:" in line:
                return "parse-error", line.strip().replace("|", "\\|")
    return ("accepted" if result.returncode == 0 else "rejected"), ""


def main():
    scratch = ROOT / ".work" / "tmp"
    scratch.mkdir(parents=True, exist_ok=True)
    run_dir = Path(tempfile.mkdtemp(prefix="borrir-", dir=scratch))
    os.environ["TMPDIR"] = str(scratch)
    os.environ["BUILDLIB_CACHE"] = str(scratch / "buildlib-cache")
    pin = json.loads((SPIKE / "borrir" / "pin.json").read_text())
    version = subprocess.check_output(["rustc", "--version"], text=True).strip()
    if version != pin["rustc"]:
        raise ValueError(f"rustc mismatch: {version}")
    download_dir = run_dir / "download"
    download_dir.mkdir()
    archive = download_dir / "borrir.tar.gz"
    run(["curl", "-fsSL", "--retry", "2", pin["archive_url"], "-o", archive])
    if digest(archive) != pin["archive_sha256"]:
        raise ValueError("BorrIR archive digest mismatch")
    source = unpack(archive, run_dir / "borrir-source")
    if digest(source / "Cargo.lock") != pin["cargo_lock_sha256"]:
        raise ValueError("BorrIR Cargo.lock digest mismatch")
    env = os.environ.copy()
    env["CARGO_TARGET_DIR"] = str(run_dir / "cargo-target")
    test = subprocess.run(["cargo", "test", "--locked", "-p", "borrir-core", "--manifest-path", str(source / "Cargo.toml")],
                          env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=True)
    if not re.search(r"test result: ok\. 14 passed; 0 failed;", test.stdout):
        raise ValueError("BorrIR core did not report 14 passing tests")
    print("BorrIR core: 14 passed; 0 failed", flush=True)
    run(["cargo", "build", "--locked", "-p", "borrir-cli", "--manifest-path", source / "Cargo.toml"], env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    binary = run_dir / "cargo-target" / "debug" / "borrir"
    release = ROOT.parents[2].parent / "llvm-prebuilt-musl" / "dist" / "release"
    stem = "llvm-23.1.5-x86_64-unknown-linux-musl"
    manifest = json.loads((release / (stem + ".manifest.json")).read_text())
    sdk_archive = release / (stem + ".tar.xz")
    if digest(sdk_archive) != manifest["sha256"]:
        raise ValueError("SDK archive digest mismatch")
    sdk = unpack(sdk_archive, run_dir / "sdk")
    clang = sdk / "bin" / "clang"
    invalid = SPIKE / "llvm" / "invalid" / "undefined.ll"
    bad = subprocess.run([str(clang), "-x", "ir", "-c", str(invalid), "-o", str(run_dir / "invalid.o")],
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if bad.returncode == 0 or b"undefined" not in bad.stderr:
        raise ValueError("clang failed to reject the invalid IR for the expected reason")
    print("SDK clang: invalid IR rejected", flush=True)
    oracle = locks.load_sources(ROOT / "sources.lock.json").get("zig-oracle-x86_64-linux")
    zig = unpack(fetch_source(oracle), run_dir / "zig") / "zig"
    rows = []
    ll_paths = sorted((SPIKE / "llvm").glob("*.ll"))
    zig_paths = sorted(FIXTURES.glob("*/*.zig"))
    if not ll_paths or not zig_paths:
        raise ValueError("empty fixture corpus")
    for path in ll_paths:
        lines = path.read_text().splitlines()
        expected = re.fullmatch(r"; expect: (accepted|rejected|unproven)", lines[0])
        if not expected or not re.fullmatch(r"; property: .+", lines[1]):
            raise ValueError(f"invalid header: {path}")
        check_ir(clang, path, run_dir / "out.o")
        observed, note = verdict(binary, path, run_dir / "borrir-output")
        want = expected[1]
        agreement = "n/a" if want == "unproven" else ("yes" if want == observed else "no")
        rows.append((path.stem, "ll", want, observed, agreement, "n/a", note))
    invalid_count = 0
    for path in zig_paths:
        pre = run_dir / "pre.ll"
        ir = run_dir / "fixture.ll"
        pre.unlink(missing_ok=True)
        ir.unlink(missing_ok=True)
        run([zig, "build-exe", "-O", "Debug", "-fllvm", f"--verbose-llvm-ir={pre}",
             f"-femit-llvm-ir={ir}", "-fno-emit-bin", "--cache-dir", run_dir / "zig-cache",
             "--global-cache-dir", run_dir / "zig-global", path],
            cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        if not pre.is_file() or not ir.is_file():
            raise ValueError(f"missing LLVM IR: {path}")
        pre_result = subprocess.run([str(clang), "-Wno-override-module", "-x", "ir", "-c", str(pre),
                                     "-o", str(run_dir / "out.o")], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        if pre_result.returncode:
            invalid_count += 1
            errors = pre_result.stderr.decode(errors="replace").splitlines()
            first = next((line for line in errors if "error:" in line), "")
            if not first:
                raise ValueError(f"pre-IR validator failed without a diagnostic: {path}")
            pre_status = "invalid: " + first.split("error:", 1)[1].strip().replace("|", "\\|")
        else:
            pre_status = "valid"
        check_ir(clang, ir, run_dir / "out.o")
        stripped = run_dir / "stripped.ll"
        stripped.unlink(missing_ok=True)
        run([zig, "build-exe", "-O", "Debug", "-fllvm", "-fstrip", f"-femit-llvm-ir={stripped}", "-fno-emit-bin",
             "--cache-dir", run_dir / "zig-cache", "--global-cache-dir", run_dir / "zig-global", path],
            cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        if not stripped.is_file():
            raise ValueError(f"missing stripped LLVM IR: {path}")
        check_ir(clang, stripped, run_dir / "out.o")
        observed, note = verdict(binary, stripped, run_dir / "borrir-output")
        want = header(path)["expect"]
        agreement = "n/a" if want == "unproven" else ("yes" if want == observed else "no")
        rows.append((f"{path.parent.name}/{path.stem}", "zig-O0-strip", want, observed, agreement, pre_status, note))
    print(f"Zig pre-IR rejected: {invalid_count}/{len(zig_paths)}", flush=True)
    table = ["fixture | source | expected | borrir verdict | agreement | pre-ir | notes", "--- | --- | --- | --- | --- | --- | ---"]
    table.extend(" | ".join(row) for row in sorted(rows))
    print("\n".join(table), flush=True)
    return 0
