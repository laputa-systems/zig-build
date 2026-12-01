import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


checkout, root = (Path(value).resolve() for value in sys.argv[1:])
sys.path.insert(0, str(checkout / "scripts"))
from buildlib import locks
from fetch import fetch_source
from prepare import prepare_source, unpack


def apply(source: Path, patches: list[Path]) -> None:
    for patch in patches:
        with patch.open("rb") as contents:
            subprocess.run(["patch", "--batch", "--forward", "--fuzz=0", "-p1"],
                           cwd=source, stdin=contents, check=True)


archive = fetch_source(locks.load_sources(checkout / "sources.lock.json").get("zig"))
patch_root = root / "spike" / "ownership" / "patches"
series = [patch_root, patch_root / "o4", patch_root / "o4" / "identity", patch_root / "o4" / "draft"]
patches = []
for directory in series:
    group = sorted(directory.glob("*.patch"))
    if not group:
        raise ValueError(f"empty ownership patch group: {directory}")
    patches.extend(group)
release_patches = sorted((checkout / "patches").glob("*.patch"))
with TemporaryDirectory(prefix="ownership-compose-", dir=checkout / ".work" / "tmp") as temporary:
    work = Path(temporary)
    release_source = prepare_source(archive, work / "release")
    composed = unpack(archive, work / "composed")
    apply(composed, patches)
    apply(composed, release_patches)
    diff = subprocess.run(["git", "diff", "--no-index", "--binary", "--", str(release_source), str(composed)],
                          stdout=subprocess.PIPE)
    if diff.returncode != 1:
        raise ValueError(f"ownership overlay diff failed or was empty: {diff.returncode}")
    overlay = diff.stdout.replace(("a" + str(release_source) + "/").encode(), b"a/")
    overlay = overlay.replace(("b" + str(composed) + "/").encode(), b"b/")
    overlay = overlay.replace(("a" + str(composed) + "/").encode(), b"a/")
    overlay = overlay.replace(("b" + str(release_source) + "/").encode(), b"b/")
    destination = checkout / "patches" / "9999-ownership.patch"
    destination.write_bytes(overlay)
    apply(release_source, [destination])
    comparison = subprocess.run(["git", "diff", "--no-index", "--quiet", "--", str(release_source), str(composed)])
    if comparison.returncode != 0:
        destination.unlink()
        raise ValueError("release overlay does not reproduce the composed source")
