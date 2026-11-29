import sys
from pathlib import Path

from buildlib import locks, targets, tools

ROOT = Path(__file__).resolve().parent.parent
WORK = ROOT / ".work" / "tmp"
CACHE = WORK / "inputs"


def fetch_source(item: locks.Input) -> Path:
    return locks.fetch_input(item, CACHE / "downloads" / item.sha256)


def install_tool(tool_lock: tools.ToolsLock, name: str, target: targets.Target) -> Path:
    return tools.install(tool_lock, name, CACHE / "tools", target)


def main() -> int:
    try:
        target = targets.native_target()
        sources = locks.load_sources(ROOT / "sources.lock.json")
        tool_lock = tools.load_lock(ROOT / "locks" / "tools.lock.json")
        for item in sources.inputs:
            if item.target is None or item.target == target.triple:
                print(f"{item.name}: {fetch_source(item)}")
        for name in tool_lock.entries:
            print(f"{name}: {install_tool(tool_lock, name, target)}")
    except (locks.LockError, locks.FetchError, tools.ToolError, targets.UnsupportedTargetError, OSError) as error:
        print(f"zig-build: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
