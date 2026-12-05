import os
import shutil
import subprocess
import tarfile
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


checkout, root = (Path(value).resolve() for value in sys.argv[1:])
sys.path.insert(0, str(checkout / "scripts"))
from buildlib import locks
from fetch import fetch_source
from prepare import unpack


def copy_checker(checker: Path, source: Path) -> None:
    library = source / "src" / "ownership_checker"
    for module in sorted(checker.rglob("*.zig")):
        relative = module.relative_to(checker)
        if relative.parts[0] in {".zig-cache", "zig-out"} or relative in {Path("build.zig"), Path("main.zig")}:
            continue
        (library / relative).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(module, library / relative)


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
destination = checkout / "patches" / "9999-ownership.patch"
release_patches = sorted(path for path in destination.parent.glob("*.patch") if path != destination)
if not release_patches:
    raise ValueError("the Zig source patch series is empty")
with tarfile.open(archive) as source_archive:
    original_backups = {
        Path(*Path(member.name).parts[1:])
        for member in source_archive.getmembers()
        if member.name.endswith(".orig") and len(Path(member.name).parts) > 1
    }
git_env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
git_diff = ["git", "-c", "core.quotePath=false", "diff", "--no-index", "--no-ext-diff",
            "--no-textconv", "--no-renames", "--no-color", "--full-index", "--diff-algorithm=myers",
            "--no-indent-heuristic", "--unified=3",
            "--src-prefix=a/", "--dst-prefix=b/"]
with TemporaryDirectory(prefix="ownership-compose-", dir=checkout / ".work" / "tmp") as temporary:
    work = Path(temporary)
    release_source = unpack(archive, work / "release")
    apply(release_source, release_patches)
    composed = unpack(archive, work / "composed")
    apply(composed, patches)
    copy_checker(root / "spike" / "ownership" / "checker", composed)
    apply(composed, release_patches)
    release_backups = {path.relative_to(release_source) for path in release_source.rglob("*.orig")} - original_backups
    composed_backups = {path.relative_to(composed) for path in composed.rglob("*.orig")} - original_backups
    for relative in composed_backups - release_backups:
        (composed / relative).unlink()
    for relative in release_backups:
        (composed / relative).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(release_source / relative, composed / relative)
    diff = subprocess.run([*git_diff, "--binary", "--", str(release_source), str(composed)],
                          stdout=subprocess.PIPE, env=git_env)
    if diff.returncode != 1:
        raise ValueError(f"ownership overlay diff failed or was empty: {diff.returncode}")
    overlay = diff.stdout.replace(("a" + str(release_source) + "/").encode(), b"a/")
    overlay = overlay.replace(("b" + str(composed) + "/").encode(), b"b/")
    overlay = overlay.replace(("a" + str(composed) + "/").encode(), b"a/")
    overlay = overlay.replace(("b" + str(release_source) + "/").encode(), b"b/")
    with TemporaryDirectory(dir=destination.parent) as staging:
        candidate = Path(staging) / destination.name
        candidate.write_bytes(overlay)
        apply(release_source, [candidate])
        comparison = subprocess.run([*git_diff, "--quiet", "--", str(release_source), str(composed)], env=git_env)
        if comparison.returncode != 0:
            raise ValueError("release overlay does not reproduce the composed source")
        candidate.replace(destination)
