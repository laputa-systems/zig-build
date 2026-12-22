##! Package, verify and compare the native Zig build.

use build_lib
use common
use elf_file
use hashing
use prepare
use process_lib
use qualify
use release_assets

## The stage 2 identity read from the installed compiler.
export type StageIdentity = {
  version: Str,
  target: Str,
  revision: Str,
  source_lock: Str,
  build_id: Str,
  compiler_sha256: Str,
  dirty: Str,
}
## The stage 2 prefix and its identity.
export type Stage2 = {prefix: Path, identity: StageIdentity}

## The build or release operation failed.
export error PackageFailure = Failed

proc strip_tar_xz(name: Str) -> Str {
  if name.ends_with(".tar.xz") {
    name.byte_slice(0, length: name.byte_len() - 7)
  } else {
    name
  }
}

proc rstrip_newlines(text: Str) -> Str {
  var end = text.byte_len()
  while end > 0 and text.byte_slice(end - 1, length: 1) == "\n" {
    end -= 1
  }
  text.byte_slice(0, length: end)
}

proc python_bool(value: Bool) -> Str {
  if value { "True" } else { "False" }
}

proc files_equal(first: Path, second: Path) -> Result[Bool, Error] {
  let left = hashing.digest_file(first)?
  let right = hashing.digest_file(second)?
  Ok(left.size == right.size and left.sha256 == right.sha256)
}

## Read the stage 2 compiler identity.
export proc stage2(build: Path) -> Result[Stage2, Error] {
  let prefix = build / "stage2/stage"
  let identity = prefix / "share/zig-build/identity.json"
  let compiler = prefix / "bin/zig"
  let actual = hashing.sha256_file(compiler)?
  let expression = "select(.schema_version == 1 and .build.stage == \"stage2\" and "
    + ".compiler_sha256 == $sha256) | [.upstream.version, .host.target, .downstream.revision, "
    + ".downstream.sources_lock_sha256, .build_id, .compiler_sha256, (.downstream.dirty | tostring)] | @tsv"
  let output = process_lib.check_output_text([
    "jaq", "-er", "--arg", "sha256", actual, expression, identity,
  ])?
  let fields = rstrip_newlines(output).split(separator: "\t")
  if fields.len() != 7 {
    let relation = if fields.len() > 7 { "longer" } else { "shorter" }
    return Err(PackageFailure.Failed(f"zip() argument 2 is {relation} than argument 1"))
  }
  let result = StageIdentity(
    version: fields[0],
    target: fields[1],
    revision: fields[2],
    source_lock: fields[3],
    build_id: fields[4],
    compiler_sha256: fields[5],
    dirty: fields[6],
  )
  if !hashing.is_sha256(result.build_id) or !(result.dirty in ["true", "false"]) {
    return Err(PackageFailure.Failed(f"{identity}: invalid compiler identity"))
  }
  if !((prefix / "lib/zig/std/std.zig").is_file() ?? false) {
    return Err(PackageFailure.Failed(f"{prefix}: expected the installed Zig standard library"))
  }
  Ok(Stage2(prefix:, identity: result))
}

## Create the deterministic archive and manifest for one stage 2 prefix.
export proc stage_archive(prefix: Path, identity: StageIdentity, archive: Path) -> Result[Unit, Error] {
  let _ = release_assets.create_archive(
    prefix, archive, mtime: 0, prefix: strip_tar_xz(archive.name()))?
  let found = hashing.digest_file(archive)?
  var extra: Map[Any] = {}
  extra = extra.set("sha256", found.sha256)
  extra = extra.set("size", found.size)
  extra = extra.set("build_id", identity.build_id)
  extra = extra.set("compiler_sha256", identity.compiler_sha256)
  extra = extra.set("build_dirty", identity.dirty == "true")
  extra = extra.set("packaged_stage", "stage2")
  let manifest = release_assets.build_manifest(
    product: "zig",
    version: identity.version,
    target: identity.target,
    source_revision: identity.revision,
    sources_lock_sha256: identity.source_lock,
    extra: extra,
  )?
  let _ = release_assets.write_manifest(archive.parent(), manifest)?
  Ok(())
}

## Stage the archive, manifest and checksums beside the other release assets.
export proc pack(prefix: Path, identity: StageIdentity, directory: Path) -> Result[Path, Error] {
  let filename = release_assets.archive_name("zig", identity.version, identity.target)?
  let manifest_name = release_assets.manifest_name("zig", identity.version, identity.target)?
  let working = fs.tempdir_in(directory.parent())?
  defer { working.close()? }
  let staged = working.host_path()?
  stage_archive(prefix, identity, staged / filename)?
  let assets = fs.children(directory)? |> collect()
  for asset in assets {
    if asset.name in [filename, manifest_name, "SHA256SUMS"] {
      continue
    }
    let target = staged / asset.name
    if asset.kind == "symlink" {
      fs.symlink(asset.path.readlink()?, target)?
    } else if asset.kind == "file" {
      asset.path.hardlink(at: target)?
    } else {
      return Err(PackageFailure.Failed(f"release asset is not a regular file: {asset.path}"))
    }
  }
  let sums = release_assets.write_sha256sums(staged)?
  let artifacts = [staged / filename, staged / manifest_name, sums]
  for artifact in artifacts {
    artifact.rename(to: directory / artifact.name(), overwrite: true)?
  }
  Ok(directory / filename)
}

## Package one build output directory.
export proc package(build: Path, output: Path) -> Result[Unit, Error] {
  let staged = stage2(build)?
  output.mkdir(parents: true)?
  let archive = pack(staged.prefix, staged.identity, output)?
  print (archive.display())
  Ok(())
}

## Verify a packaged release against its build and run its fixtures.
export proc verify(
  build: Path,
  output: Path,
  extracted_smoke: Bool = false,
  debugger: Path? = null,
) -> Result[Unit, Error] {
  let staged = stage2(build)?
  let identity = staged.identity
  let prefix = staged.prefix
  let target = identity.target
  let version = identity.version
  let archive = output / release_assets.archive_name("zig", version, target)?
  release_assets.verify_sha256sums(output)?
  let found = hashing.digest_file(archive)?
  let manifest = output / release_assets.manifest_name("zig", version, target)?
  let expression = "select(.schema_version == 1 and .product == \"zig\" and .target == $target "
    + "and .version == $version and .packaged_stage == \"stage2\" "
    + "and .source_revision == $revision and .sources_lock_sha256 == $source_lock "
    + "and .compiler_sha256 == $compiler_sha256 "
    + "and .build_id == $build_id and .sha256 == $sha256 and .size == $size)"
  let _ = process_lib.check_quiet([
    "jaq", "-e", "--arg", "target", target, "--arg", "version", version,
    "--arg", "build_id", identity.build_id, "--arg", "sha256", found.sha256,
    "--arg", "revision", identity.revision, "--arg", "source_lock", identity.source_lock,
    "--arg", "compiler_sha256", identity.compiler_sha256,
    "--argjson", "size", f"{found.size}",
    expression, manifest,
  ])?
  let root = common.root()?
  let work_root = fs.tempdir_in(common.work(root))?
  defer { work_root.close()? }
  let work = work_root.host_path()?
  var environment = build_lib.build_environment()?
  environment = process_lib.environment_set(environment, "TMPDIR", work.display())
  let relocated = prepare.unpack(archive, work / "relocated prefix")?
  if relocated.name() != strip_tar_xz(archive.name()) {
    return Err(PackageFailure.Failed("archive prefix differs from the release asset name"))
  }
  let zig = relocated / "bin/zig"
  if hashing.sha256_file(zig)? != identity.compiler_sha256 {
    return Err(PackageFailure.Failed("archive compiler digest differs from stage 2"))
  }
  let identity_file = Path("share/zig-build/identity.json")
  if hashing.sha256_file(relocated / identity_file)? != hashing.sha256_file(prefix / identity_file)? {
    return Err(PackageFailure.Failed("archive provenance differs from stage 2"))
  }
  if target == "aarch64-apple-darwin" {
    build_lib.verify_macho_dependencies(zig, environment)?
  } else {
    let interpreter = elf_file.interpreter(zig)?
    if interpreter != null or elf_file.dependencies(zig)?.len() > 0 {
      return Err(PackageFailure.Failed("archive compiler has an ELF interpreter or dynamic dependency"))
    }
  }
  let sdk_roots = fs.children(build / "sdk")? |> collect()
  if sdk_roots.len() != 1 {
    return Err(PackageFailure.Failed("expected one LLVM SDK prefix in the build directory"))
  }
  let sdk_root = sdk_roots[0].path
  let nm = sdk_root / "bin/llvm-nm"
  let test_dir = root / "tests"
  let _ = process_lib.run_owned(["sh", test_dir / "llvm-backends.sh", zig], env: environment)?
  let _ = process_lib.run_owned(["sh", test_dir / "clang-bridge.sh", zig, nm], env: environment)?
  let _ = process_lib.run_owned([
    "sh", test_dir / "provenance.sh", build / "stage1/stage", relocated, version,
  ], env: environment)?
  if extracted_smoke {
    let _ = process_lib.run_owned([
      "sh", test_dir / "qual/extracted/smoke.sh", relocated, sdk_root / "bin/llvm-readelf", version,
    ], env: environment)?
  }
  if let chosen = debugger {
    qualify.compare_native(
      compiler: zig, archive_sha256: found.sha256, version: version, debugger: chosen)?
  }
  print f"verified {archive.display()}"
  Ok(())
}

## Compare two independent builds' compilers and archives.
export proc repro(build: Path, other: Path) -> Result[Unit, Error] {
  if build == other {
    return Err(PackageFailure.Failed("repro requires separate build directories"))
  }
  let first = stage2(build)?
  let second = stage2(other)?
  if first.identity.build_id != second.identity.build_id {
    return Err(PackageFailure.Failed("stage 2 build input identities differ"))
  }
  let binary_match = files_equal(first.prefix / "bin/zig", second.prefix / "bin/zig")?
  let root = common.root()?
  let work_root = fs.tempdir_in(common.work(root))?
  defer { work_root.close()? }
  let work = work_root.host_path()?
  let first_output = work / "first"
  let second_output = work / "second"
  first_output.mkdir()?
  second_output.mkdir()?
  let first_archive = pack(first.prefix, first.identity, first_output)?
  let second_archive = pack(second.prefix, second.identity, second_output)?
  let archive_match = files_equal(first_archive, second_archive)?
  print f"independent compiler bytes match: {python_bool(binary_match)}"
  print f"independent archive bytes match: {python_bool(archive_match)}"
  if !binary_match or !archive_match {
    return Err(PackageFailure.Failed("reproducibility check failed"))
  }
  Ok(())
}

## Remove a completed build directory created by this checkout.
export proc clean(build: Path) -> Result[Unit, Error] {
  let root = common.root()?
  let work = common.work(root)
  if build.parent() != work or !build.name().starts_with("zig-build-") {
    return Err(PackageFailure.Failed("clean requires a build directory created by this checkout"))
  }
  if !((build / "build-receipt.json").is_file() ?? false) {
    return Err(PackageFailure.Failed("clean requires a completed build directory"))
  }
  build.remove()?
  Ok(())
}
