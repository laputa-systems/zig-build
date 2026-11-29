import subprocess
import tarfile
from pathlib import Path

from fetch import ROOT


def unpack(archive: Path, directory: Path) -> Path:
    directory.mkdir()
    with tarfile.open(archive) as payload:
        payload.extractall(directory, filter="data")
    entries = list(directory.iterdir())
    if len(entries) != 1 or entries[0].is_symlink() or not entries[0].is_dir():
        raise ValueError(f"{archive}: expected one top-level directory")
    return entries[0]


def prepare_source(archive: Path, directory: Path) -> Path:
    source = unpack(archive, directory)
    patches = sorted((ROOT / "patches").glob("*.patch"))
    if not patches:
        raise ValueError("the Zig source patch series is empty")
    for patch in patches:
        with patch.open("rb") as contents:
            subprocess.run(
                ["patch", "--batch", "--forward", "--fuzz=0", "-p1"],
                cwd=source,
                stdin=contents,
                check=True,
            )
    return source
