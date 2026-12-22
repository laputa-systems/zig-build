##! Validate qualified release assets and write their checksums.

use hashing
use lock_text
use release_assets
use targets

## The release targets that must all be qualified.
export const TARGETS = ["aarch64-apple-darwin", "aarch64-unknown-linux-musl", "x86_64-unknown-linux-musl"]

## The qualified lock or release inventory is invalid.
export error ReleaseFailure = Failed

proc decode(path: Path) -> Result[Any, Error] {
  let text = path.read_text()?
  match lock_text.decode_json(path, text) {
    Ok(value) => Ok(value)
    Err(lock_text.LockDocumentError.Invalid {reason}) => {
      Err(ReleaseFailure.Failed(reason.replace("invalid JSON: ", with: "")))
    }
    Err(failure) => Err(failure)
  }
}

proc valid_archive_name(name: Str, target: Str) -> Bool {
  let prefix = "zig-"
  let suffix = f"-{target}.tar.xz"
  if !name.starts_with(prefix) or !name.ends_with(suffix) {
    return false
  }
  if name.byte_len() <= prefix.byte_len() + suffix.byte_len() {
    return false
  }
  let middle = name.byte_slice(prefix.byte_len(), length: name.byte_len() - prefix.byte_len() - suffix.byte_len())
  rx"^[A-Za-z0-9.+_]+$".matches(middle)
}

proc strip_tar_xz(name: Str) -> Str {
  if name.ends_with(".tar.xz") {
    name.byte_slice(0, length: name.byte_len() - 7)
  } else {
    name
  }
}

## Load and validate qualified.lock.json.
export proc load_qualified(path: Path) -> Result[Map[Any], Error] {
  let document = decode(path)?
  let lock = match document {
    fields is Map[Any] => fields
    else => { return Err(ReleaseFailure.Failed("invalid qualified lock fields")) }
  }
  let keys = lock.keys() |> sort |> collect()
  let expected_keys = ["archives", "producer_revision", "schema_version", "source_revision"]
  if keys != expected_keys {
    return Err(ReleaseFailure.Failed("invalid qualified lock fields"))
  }
  match lock.get("schema_version") ?? null {
    version is Int if version == 1 => {}
    version is Bool if version => {}
    else => { return Err(ReleaseFailure.Failed("unsupported qualified lock schema")) }
  }
  for field in ["source_revision", "producer_revision"] {
    match lock.get(field) ?? null {
      text is Str if rx"^[0-9a-f]{40}$".matches(text) => {}
      else => { return Err(ReleaseFailure.Failed(f"qualified lock requires a full {field}")) }
    }
  }
  let entries = match lock.get("archives") ?? null {
    items is List[Any] => items
    else => { return Err(ReleaseFailure.Failed("qualified lock requires one archive per target")) }
  }
  if entries.len() != TARGETS.len() {
    return Err(ReleaseFailure.Failed("qualified lock requires one archive per target"))
  }
  var seen: Set[Str] = set.empty()
  for entry in entries {
    let fields = match entry {
      object is Map[Any] => object
      else => { return Err(ReleaseFailure.Failed("invalid qualified archive fields")) }
    }
    let fields_keys = fields.keys() |> sort |> collect()
    if fields_keys != ["archive", "sha256", "size", "target"] {
      return Err(ReleaseFailure.Failed("invalid qualified archive fields"))
    }
    let target = match fields.get("target") ?? null {
      text is Str => text
      else => ""
    }
    let name = match fields.get("archive") ?? null {
      text is Str => text
      else => ""
    }
    if target == "" or !(target in TARGETS) or target in seen {
      return Err(ReleaseFailure.Failed("unknown or duplicate qualified target"))
    }
    seen = seen.add(target)
    if !valid_archive_name(name, target) {
      return Err(ReleaseFailure.Failed(f"invalid archive name for {target}"))
    }
    let digest = match fields.get("sha256") ?? null {
      text is Str if hashing.is_sha256(text) => text
      else => { return Err(ReleaseFailure.Failed(f"invalid qualified digest for {target}")) }
    }
    let _ = digest
    match fields.get("size") ?? null {
      number is Int if number > 0 => {}
      else => { return Err(ReleaseFailure.Failed(f"invalid qualified size for {target}")) }
    }
  }
  if seen.to_list().len() != TARGETS.len() {
    return Err(ReleaseFailure.Failed("qualified lock is missing a target"))
  }
  Ok(lock)
}

proc manifest_matches(
  path: Path,
  manifest: Map[Any],
  archive: Str,
  target: Str,
  source_revision: Str,
  digest: Str,
  size: Int,
) -> Result[Unit, Error] {
  let version = match manifest.get("version") ?? null {
    text is Str => text
    else => { return Err(ReleaseFailure.Failed(f"{path.name()}: manifest does not match qualified archive")) }
  }
  let archive_ok = release_assets.archive_name("zig", version, target)? == archive
  let manifest_ok = release_assets.manifest_name("zig", version, target)? == path.name()
  let schema_ok = match manifest.get("schema_version") ?? null {
    number is Int => number == 1
    flag is Bool => flag
    else => false
  }
  let dirty_false = match manifest.get("build_dirty") ?? null {
    flag is Bool => !flag
    else => false
  }
  let size_ok = match manifest.get("size") ?? null {
    number is Int => number == size
    else => false
  }
  let product_ok = match manifest.get("product") ?? null {
    text is Str => text == "zig"
    else => false
  }
  let target_ok = match manifest.get("target") ?? null {
    text is Str => text == target
    else => false
  }
  let source_ok = match manifest.get("source_revision") ?? null {
    text is Str => text == source_revision
    else => false
  }
  let stage_ok = match manifest.get("packaged_stage") ?? null {
    text is Str => text == "stage2"
    else => false
  }
  let digest_ok = match manifest.get("sha256") ?? null {
    text is Str => text == digest
    else => false
  }
  if !(archive_ok and manifest_ok and schema_ok and product_ok and target_ok and source_ok
       and dirty_false and stage_ok and digest_ok and size_ok) {
    return Err(ReleaseFailure.Failed(f"{path.name()}: manifest does not match qualified archive"))
  }
  Ok(())
}

## Check every qualified archive and manifest, then write and verify SHA256SUMS.
export proc assemble(dist: Path, lock_path: Path) -> Result[Unit, Error] {
  let lock = load_qualified(lock_path)?
  let source_revision = (lock.get("source_revision") ?? "").require(Str)?
  var expected: Set[Str] = set.empty()
  let entries = (lock.get("archives") ?? []).require(List[Any])?
  for item in entries {
    let entry = item.require(Map[Any])?
    let archive = (entry.get("archive") ?? "").require(Str)?
    expected = expected.add(archive)
    expected = expected.add(f"{strip_tar_xz(archive)}.manifest.json")
  }
  let assets = fs.children(dist)? |> collect()
  for asset in assets {
    if asset.kind != "file" {
      return Err(ReleaseFailure.Failed("release assets must be regular files, not symlinks"))
    }
  }
  let actual = assets |> map .name |> collect()
  let actual_set = actual.to_set()
  let missing = [name for name in expected.to_list() if !(name in actual_set)] |> sort |> collect()
  let extra = [name for name in actual if !(name in expected)] |> sort |> collect()
  if missing.len() != 0 or extra.len() != 0 {
    return Err(ReleaseFailure.Failed(
      f"release inventory differs: missing {lock_text.listed(missing)}, extra {lock_text.listed(extra)}"))
  }
  for item in entries {
    let entry = item.require(Map[Any])?
    let archive_name = (entry.get("archive") ?? "").require(Str)?
    let target = (entry.get("target") ?? "").require(Str)?
    let expected_sha = (entry.get("sha256") ?? "").require(Str)?
    let expected_size = (entry.get("size") ?? 0).require(Int)?
    let archive = dist / archive_name
    let found = hashing.digest_file(archive)?
    if found.sha256 != expected_sha or found.size != expected_size {
      return Err(ReleaseFailure.Failed(f"{archive.name()}: archive differs from qualification"))
    }
    let manifest_path = dist / f"{strip_tar_xz(archive_name)}.manifest.json"
    let document = decode(manifest_path)?
    let manifest = match document {
      fields is Map[Any] => fields
      else => { return Err(ReleaseFailure.Failed(f"{manifest_path.name()}: invalid manifest")) }
    }
    manifest_matches(manifest_path, manifest, archive_name, target, source_revision, found.sha256, found.size)?
  }
  let _ = release_assets.write_sha256sums(dist)?
  release_assets.verify_sha256sums(dist)?
  print f"qualified release inventory verified: {entries.len()} targets"
  Ok(())
}
