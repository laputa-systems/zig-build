import argparse
import os
import subprocess
import sys
from pathlib import Path
from tempfile import mkdtemp


ROOT = Path(__file__).resolve().parents[2]
RELEASE = "9572e4f3f4438a9abb2a97fb33c78e8488ad1e25"
sys.path.insert(0, str(ROOT / "scripts"))
from process import run_cli, run_owned

PRODUCER = "79a87118ebaa6b68726504cd2e65522c18da149d"


def prepare_checkout(root: Path, destination: Path) -> None:
    run_owned(["git", "clone", "--quiet", "--shared", "--no-checkout", root, destination], env=os.environ.copy())
    run_owned(["git", "-C", destination, "checkout", "--quiet", "--detach", RELEASE], env=os.environ.copy())
    (destination / ".git" / "info" / "exclude").write_text(".work/\n")



parser = argparse.ArgumentParser(description="Build the qualified or ownership-patched Zig compiler.",
                                 epilog="Example: python3.15 spike/ownership/build.py /path/to/llvm --patched")
parser.add_argument("llvm_release_dir", type=Path, help="verified LLVM producer archive directory")
parser.add_argument("--patched", action="store_true", help="include the ownership exporter")
parser.add_argument("--stage1-only", action="store_true", help="build only the first bootstrap stage")
parser.add_argument("--maxrss", default="", help="compiler build memory limit in bytes")


def main() -> int:
    args = parser.parse_args()
    scratch = ROOT / ".work" / "tmp"
    scratch.mkdir(parents=True, exist_ok=True)
    checkout = Path(mkdtemp(prefix="ownership-build-", dir=scratch)) / "release"
    prepare_checkout(ROOT, checkout)
    temporary = checkout / ".work" / "tmp"
    temporary.mkdir(parents=True)
    env = {**os.environ, "TMPDIR": str(temporary), "BUILDLIB_CACHE": str(temporary / "buildlib")}
    env.pop("PYTHONPATH", None)
    env.pop("BUILDLIB_SRC", None)
    if args.patched:
        run_owned(["sh", "bootstrap/buildlib-run", "--", "-B",
                   str(ROOT / "spike" / "ownership" / "compose.py"), str(checkout), str(ROOT)],
                  cwd=checkout, env=env)
    command = ["sh", "bootstrap/buildlib-run", "--", "-B", "scripts/build.py",
               str(args.llvm_release_dir.resolve(strict=True)), PRODUCER, args.maxrss]
    if args.stage1_only:
        command.append("--stage1-only")
    print(f"release checkout: {checkout}", flush=True)
    run_owned(command, cwd=checkout, env=env)
    return 0


def cli() -> int:
    try:
        return main()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"ownership-build: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(run_cli(cli, usage=parser.format_help()))
