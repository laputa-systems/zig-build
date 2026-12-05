import sys
from pathlib import Path

ALPINE_KEY = (
    "ADD --checksum=sha256:720a05ea4b6dbac75d19bb8fd9540e5083a429f0023aeb2bb08f19f97a1eb8dd "
    "https://mirror.17166969.xyz/current/alpine/keys/stuff-078fd572.rsa.pub /etc/apk/keys/stuff-078fd572.rsa.pub"
)
ALPINE_REPOSITORIES = (
    "--repository=https://mirror.17166969.xyz/current/alpine/v3.24/main "
    "--repository=https://mirror.17166969.xyz/current/alpine/v3.24/community"
)
APK_ADD = "RUN apk add --no-cache"


def serve_from_alpine_repository(recipe: str) -> str:
    lines = recipe.splitlines()
    bases = [index for index, line in enumerate(lines) if line.startswith("FROM ")]
    if len(bases) != 1:
        raise ValueError(f"producer recipe must have one FROM, found {len(bases)}")
    installs = [index for index, line in enumerate(lines) if line.startswith(APK_ADD)]
    if not installs:
        raise ValueError("producer recipe installs no Alpine packages")
    for index in installs:
        if "--repository=" not in lines[index]:
            lines[index] = f"{APK_ADD} {ALPINE_REPOSITORIES}{lines[index].removeprefix(APK_ADD)}"
        elif ALPINE_REPOSITORIES not in lines[index]:
            raise ValueError(f"producer recipe line {index + 1} names another Alpine repository")
    if ALPINE_KEY not in lines:
        lines.insert(bases[0] + 1, ALPINE_KEY)
    return "\n".join(lines) + "\n"


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: producer_recipe.py DOCKERFILE", file=sys.stderr)
        return 2
    path = Path(sys.argv[1])
    try:
        path.write_text(serve_from_alpine_repository(path.read_text(encoding="utf-8")), encoding="utf-8")
    except (OSError, ValueError) as error:
        print(f"zig-build: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
