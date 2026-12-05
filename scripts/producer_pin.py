import json
import os
import re
import sys
from pathlib import Path


def load_producer_revision(path: Path) -> str | None:
    document: object = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict):
        raise ValueError("qualified.lock.json must contain an object")  # noqa: TRY004 - JSON shape, not an argument type
    revision: object = document.get("producer_revision")
    if revision is None or revision == "":
        return None
    if not isinstance(revision, str) or re.fullmatch(r"[0-9a-f]{40}", revision) is None:
        raise ValueError("qualified.lock.json producer_revision must be a full lowercase commit ID")
    return revision


def main() -> int:
    try:
        revision = load_producer_revision(Path("qualified.lock.json"))
        output_name = os.environ.get("GITHUB_OUTPUT")
        if not output_name:
            raise ValueError("GITHUB_OUTPUT is required")
        with Path(output_name).open("a", encoding="utf-8") as output:
            output.write(f"producer={revision or ''}\n")
    except (OSError, ValueError) as error:
        print(f"zig-build: {error}", file=sys.stderr)
        return 1
    if revision is None:
        print("::notice::qualified.lock.json pins no LLVM producer release yet; native build is skipped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
