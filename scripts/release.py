import json
import re
import sys
from pathlib import Path

from buildlib import hashing, release

TARGETS = frozenset({
    "x86_64-unknown-linux-musl",
    "aarch64-unknown-linux-musl",
    "aarch64-apple-darwin",
})


def load_qualified(path: Path) -> dict:
    lock = json.loads(path.read_text())
    if not isinstance(lock, dict) or set(lock) != {"schema_version", "source_revision", "producer_revision", "archives"}:
        raise ValueError("invalid qualified lock fields")
    if lock["schema_version"] != 1:
        raise ValueError("unsupported qualified lock schema")
    for field in ("source_revision", "producer_revision"):
        value = lock[field]
        if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{40}", value) is None:
            raise ValueError(f"qualified lock requires a full {field}")
    entries = lock["archives"]
    if not isinstance(entries, list) or len(entries) != len(TARGETS):
        raise ValueError("qualified lock requires one archive per target")
    seen = set()
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {"target", "archive", "sha256", "size"}:
            raise ValueError("invalid qualified archive fields")
        target, name = entry["target"], entry["archive"]
        if not isinstance(target, str) or target not in TARGETS or target in seen:
            raise ValueError("unknown or duplicate qualified target")
        seen.add(target)
        if not isinstance(name, str) or re.fullmatch(r"zig-[A-Za-z0-9.+_]+-" + re.escape(target) + r"\.tar\.xz", name) is None:
            raise ValueError(f"invalid archive name for {target}")
        if not isinstance(entry["sha256"], str) or not hashing.is_sha256(entry["sha256"]):
            raise ValueError(f"invalid qualified digest for {target}")
        if type(entry["size"]) is not int or entry["size"] <= 0:
            raise ValueError(f"invalid qualified size for {target}")
    if seen != TARGETS:
        raise ValueError("qualified lock is missing a target")
    return lock


def assemble(dist: Path, lock_path: Path) -> None:
    lock = load_qualified(lock_path)
    expected = set()
    for entry in lock["archives"]:
        archive = entry["archive"]
        expected.update({archive, archive.removesuffix(".tar.xz") + ".manifest.json"})
    assets = list(dist.iterdir())
    if any(asset.is_symlink() or not asset.is_file() for asset in assets):
        raise ValueError("release assets must be regular files, not symlinks")
    actual = {asset.name for asset in assets}
    if actual != expected:
        raise ValueError(f"release inventory differs: missing {sorted(expected - actual)}, extra {sorted(actual - expected)}")
    for entry in lock["archives"]:
        archive = dist / entry["archive"]
        digest, size = hashing.digest_file(archive)
        if (digest, size) != (entry["sha256"], entry["size"]):
            raise ValueError(f"{archive.name}: archive differs from qualification")
        manifest_path = dist / (archive.name.removesuffix(".tar.xz") + ".manifest.json")
        manifest = json.loads(manifest_path.read_text())
        if not isinstance(manifest, dict):
            raise ValueError(f"{manifest_path.name}: invalid manifest")  # noqa: TRY004 - JSON shape, not an argument type
        version = manifest.get("version")
        if (not isinstance(version, str) or
            release.archive_name("zig", version, entry["target"]) != archive.name or
            release.manifest_name("zig", version, entry["target"]) != manifest_path.name or
            manifest.get("schema_version") != 1 or manifest.get("product") != "zig" or
            manifest.get("target") != entry["target"] or
            manifest.get("source_revision") != lock["source_revision"] or
            manifest.get("build_dirty") is not False or manifest.get("packaged_stage") != "stage2" or
            manifest.get("sha256") != digest or manifest.get("size") != size):
            raise ValueError(f"{manifest_path.name}: manifest does not match qualified archive")
    release.write_sha256sums(dist)
    release.verify_sha256sums(dist)
    print(f"qualified release inventory verified: {len(lock['archives'])} targets")


def main() -> int:
    try:
        if len(sys.argv) != 3:
            raise ValueError("usage: release.py DIST QUALIFIED_LOCK")
        assemble(Path(sys.argv[1]), Path(sys.argv[2]))
    except (OSError, ValueError, release.ReleaseError) as error:
        print(f"zig-build: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
