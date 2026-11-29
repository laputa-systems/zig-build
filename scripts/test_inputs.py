import subprocess
import sys
import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory

from buildlib import locks, targets, tools

from fetch import ROOT, WORK, fetch_source, install_tool
from prepare import prepare_source


def main() -> int:
    try:
        target = targets.native_target()
        source_lock = locks.load_sources(ROOT / "sources.lock.json")
        tool_lock = tools.load_lock(ROOT / "locks" / "tools.lock.json")
        cmake = install_tool(tool_lock, "cmake", target) / "cmake"
        ninja = install_tool(tool_lock, "gluon", target) / "ninja"
        with TemporaryDirectory(prefix="test-inputs-", dir=WORK) as work:
            source = prepare_source(fetch_source(source_lock.get("zig")), Path(work) / "source")
            subprocess.run(
                ["sh", ROOT / "tests" / "llvm-version.sh", cmake, ninja, source],
                check=True,
            )
    except (
        locks.LockError,
        locks.FetchError,
        tools.ToolError,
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
