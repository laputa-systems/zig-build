##! Pinned inputs, packaging, qualification and release checks.

use build_lib
use common
use hashing
use jsonutil
use locks
use package_lib
use prepare
use producer_pin_lib
use producer_recipe_lib
use qualify
use release_assets
use release_lib
use targets

type CpuFloor = {cpu: Str, flags: List[Str]}
type ReleaseFixture = {dist: Path, lock: Path, names: List[Str]}

proc repeated(text: Str, count: Int) -> Str {
  var output = ""
  for _ in range(count) {
    output += text
  }
  output
}

proc synthetic_build(ctx: TestContext, name: Str, version: Str) -> Result[Path, Error] {
  let work = test.temp_dir(ctx, name: name)?
  let build = work / "package-build"
  let prefix = build / "stage2/stage"
  let compiler = prefix / "bin/zig"
  compiler.parent().mkdir(parents: true)?
  compiler.write("compiler fixture")
  compiler.chmod(0o755)?
  let library = prefix / "lib/zig/std/std.zig"
  library.parent().mkdir(parents: true)?
  library.write("library fixture\n")
  let identity = prefix / "share/zig-build/identity.json"
  identity.parent().mkdir(parents: true)?
  var document: Map[Any] = {}
  document = document.set("schema_version", 1)
  var build_section: Map[Any] = {}
  build_section = build_section.set("stage", "stage2")
  var upstream: Map[Any] = {}
  upstream = upstream.set("version", version)
  var host: Map[Any] = {}
  host = host.set("target", build_lib.native_build_target()?.triple)
  var downstream: Map[Any] = {}
  downstream = downstream.set("revision", repeated("1", 40))
  downstream = downstream.set("sources_lock_sha256", repeated("2", 64))
  downstream = downstream.set("dirty", false)
  document = document.set("build", build_section)
  document = document.set("upstream", upstream)
  document = document.set("host", host)
  document = document.set("downstream", downstream)
  document = document.set("build_id", repeated("3", 64))
  document = document.set("compiler_sha256", hashing.sha256_file(compiler)?)
  identity.write(json.encode(document)?)
  Ok(build)
}

proc rejects_assemble(dist: Path, lock_path: Path, reason: Str, diagnostic: Str) -> Result[Unit, Error] {
  match release_lib.assemble(dist, lock_path) {
    Ok(_) => Err(error.failure(f"release assembly accepted {reason}"))
    Err(failure) => {
      if !(diagnostic in failure.message) {
        return Err(error.failure(f"wrong diagnostic for {reason}: {failure.message}"))
      }
      if (dist / "SHA256SUMS").exists()? {
        return Err(error.failure(f"{reason} wrote checksums before rejecting"))
      }
      Ok(())
    }
  }
}

proc make_release_fixture(ctx: TestContext, version: Str) -> Result[ReleaseFixture, Error] {
  let work = test.temp_dir(ctx, name: "release")?
  let dist = work / "release-fixture"
  dist.mkdir()
  let lock_path = work / "qualified.lock.json"
  let source = repeated("1", 40)
  var names: List[Str] = []
  var entries: List[Any] = []
  for target in release_lib.TARGETS {
    let name = release_assets.archive_name("zig", version, target)?
    names += [name]
    let archive = dist / name
    archive.write(f"qualified {target}")
    let found = hashing.digest_file(archive)?
    var entry: Map[Any] = {}
    entry = entry.set("target", target)
    entry = entry.set("archive", name)
    entry = entry.set("sha256", found.sha256)
    entry = entry.set("size", found.size)
    entries += [entry]
    var extra: Map[Any] = {}
    extra = extra.set("sha256", found.sha256)
    extra = extra.set("size", found.size)
    extra = extra.set("build_dirty", false)
    extra = extra.set("packaged_stage", "stage2")
    let manifest = release_assets.build_manifest(
      product: "zig", version:, target:, source_revision: source,
      sources_lock_sha256: repeated("4", 64), extra:,
    )?
    let _ = release_assets.write_manifest(dist, manifest)?
  }
  var lock: Map[Any] = {}
  lock = lock.set("schema_version", 1)
  lock = lock.set("source_revision", source)
  lock = lock.set("producer_revision", repeated("3", 40))
  lock = lock.set("archives", entries)
  lock_path.write(json.encode(lock)?)
  Ok({dist: dist, lock: lock_path, names: names})
}

test macho_dependency_allowlist {
  let system = "\t/usr/lib/libSystem.B.dylib (compatibility version 1.0.0, current version 1.0.0)\n"
  let libcxx = "\t/usr/lib/libc++.1.dylib (compatibility version 1.0.0, current version 1.0.0)\n"
  let framework = "\t/System/Library/Frameworks/CoreFoundation.framework/Versions/A/CoreFoundation (version 1)\n"
  assert build_lib.check_macho_dependencies("compiler:\n" + system + libcxx + framework) is Ok(_)
  assert build_lib.check_macho_dependencies("compiler:\n" + system) is Err(_)
  assert build_lib.check_macho_dependencies(
    "compiler:\n" + system + libcxx + "\t/tmp/evil.dylib (version 1)\n") is Err(_)
}

test cpu_floor_matches_fleet_targets {
  let expected: Map[CpuFloor] = {
    "x86_64-unknown-linux-musl": CpuFloor(cpu: "x86_64_v3+adx+aes+pclmul",
      flags: ["-march=x86-64-v3", "-madx", "-maes", "-mpclmul"]),
    "aarch64-unknown-linux-musl": CpuFloor(cpu: "generic+aes+sha2", flags: ["-march=armv8-a+crypto"]),
    "aarch64-apple-darwin": CpuFloor(cpu: "apple_m1", flags: ["-mcpu=apple-m1"]),
  }
  for triple in build_lib.NATIVE_TARGETS.keys() {
    let native = build_lib.NATIVE_TARGETS.get(triple)?
    let want = expected.get(triple)?
    let zig_cpus = [flag for flag in build_lib.zig_build_flags(native) if flag.starts_with("-Dcpu=")]
    assert native.cpu == want.cpu, triple
    assert native.clang_cpu_flags == want.flags, triple
    assert zig_cpus == [f"-Dcpu={want.cpu}"], triple
  }
  assert build_lib.NATIVE_TARGETS.keys().to_set() == expected.keys().to_set()
}

test open_sdk_rejects_manifest_archive_digest_mismatch { |ctx|
  let work = test.temp_dir(ctx, name: "sdk")?
  let target = targets.target_for_triple(build_lib.native_build_target()?.triple)?
  let stem = f"llvm-{build_lib.LLVM_VERSION}-{target.triple}"
  let revision = repeated("1", 40)
  let musl_version = "1.2.6"
  var manifest: Map[Any] = {}
  manifest = manifest.set("schema_version", 1)
  manifest = manifest.set("product", "llvm")
  manifest = manifest.set("version", build_lib.LLVM_VERSION)
  manifest = manifest.set("target", target.triple)
  manifest = manifest.set("source_revision", revision)
  manifest = manifest.set("build_dirty", false)
  manifest = manifest.set("musl_version", musl_version)
  manifest = manifest.set("sdk_version", "27.2")
  manifest = manifest.set("deployment_target", "13.0")
  manifest = manifest.set("sources_lock_sha256", repeated("2", 64))
  manifest = manifest.set("sha256", repeated("3", 64))
  manifest = manifest.set("size", 4)
  (work / f"{stem}.manifest.json").write(json.encode(manifest)?)
  (work / f"{stem}.tar.xz").write("fake")
  match build_lib.open_sdk(work, revision, target, musl_version, work) {
    Ok(_) => test.fail("the build accepted bytes that do not match the producer manifest")
    Err(failure) => {
      assert failure.message.ends_with("bytes do not match the producer manifest"), failure.message
    }
  }
}

test deterministic_package_archive { |ctx|
  let version = locks.find_input(locks.load_sources(fs.cwd()? / "sources.lock.json")?, "zig")?.version
  let build = synthetic_build(ctx, name: "package", version: version)?
  let prefix = build / "stage2/stage"
  let compiler = prefix / "bin/zig"
  let work = build.parent().parent()
  let first = work / "package-first"
  let second = work / "package-second"
  first.mkdir()
  second.mkdir()
  let extra = first / "release-notes.txt"
  extra.write("release notes fixture\n")
  let staged = package_lib.stage2(build)?
  let archive = package_lib.pack(staged.prefix, staged.identity, first)?
  compiler.write("compiler fixture")
  let repacked = package_lib.pack(staged.prefix, staged.identity, second)?
  assert hashing.sha256_file(archive)? == hashing.sha256_file(repacked)?
  release_assets.verify_sha256sums(first)?
  assert extra.read_text()? == "release notes fixture\n"
  let symlink = first / "release-notes-link.txt"
  fs.symlink(extra, symlink)?
  match package_lib.pack(staged.prefix, staged.identity, first) {
    Ok(_) => test.fail("packaging accepted a symlink as a release asset")
    Err(failure) => assert symlink.name() in failure.message, failure.message
  }
  symlink.remove()?
  release_assets.verify_sha256sums(first)?
  let top = prepare.unpack(archive, work / "unpacked")?
  assert (top / "bin/zig").read_bytes()? == compiler.read_bytes()?
  assert (top / "bin/zig").is_file()?
}

test release_assembly_validation { |ctx|
  let version = locks.find_input(locks.load_sources(fs.cwd()? / "sources.lock.json")?, "zig")?.version
  let fixture = make_release_fixture(ctx, version)?
  let dist = fixture.dist
  let lock_path = fixture.lock
  release_lib.assemble(dist, lock_path)?
  release_assets.verify_sha256sums(dist)?
  (dist / "SHA256SUMS").remove()?
  let first_archive = fixture.names[0]
  let archive = dist / first_archive
  let data = archive.read_bytes()?
  archive.remove()?
  rejects_assemble(dist, lock_path, "a missing asset", "release inventory differs")?
  archive.write(data)
  let extra = dist / "unexpected"
  extra.write("extra")
  rejects_assemble(dist, lock_path, "an extra asset", "release inventory differs")?
  extra.remove()?
  let manifest_path = dist / f"{first_archive.byte_slice(0, length: first_archive.byte_len() - 7)}.manifest.json"
  let original = manifest_path.read_text()?
  let parsed = json.decode(original)?.require(Map[Any])?
  var changed: Map[Any] = parsed
  changed = changed.set("source_revision", repeated("2", 40))
  manifest_path.write(json.encode(changed)?)
  rejects_assemble(dist, lock_path, "a manifest naming the dispatch commit", "manifest does not match")?
  changed = changed.set("source_revision", repeated("1", 40))
  changed = changed.set("build_dirty", true)
  manifest_path.write(json.encode(changed)?)
  rejects_assemble(dist, lock_path, "a dirty manifest", "manifest does not match")?
  manifest_path.write(original)
  archive.write(repeated("x", data.len()))
  rejects_assemble(dist, lock_path, "an archive with a different digest", "archive differs from qualification")?
  archive.remove()?
  let real = dist.parent() / "symlink-payload"
  real.write(data)
  fs.symlink(real, archive)?
  rejects_assemble(dist, lock_path, "a symlinked asset", "must be regular files")?
  archive.remove()?
  archive.write(data)
  let original_lock = lock_path.read_text()?
  let parsed_lock = json.decode(original_lock)?.require(Map[Any])?
  var bad_lock: Map[Any] = parsed_lock
  bad_lock = bad_lock.set("source_revision", null)
  lock_path.write(json.encode(bad_lock)?)
  rejects_assemble(dist, lock_path, "a null source revision", "requires a full source_revision")?
  bad_lock = bad_lock.set("source_revision", repeated("1", 40))
  let archives = (bad_lock.get("archives") ?? []).require(List[Any])?
  bad_lock = bad_lock.set("archives", archives[0..archives.len() - 1])
  lock_path.write(json.encode(bad_lock)?)
  rejects_assemble(dist, lock_path, "a missing qualified target", "one archive per target")?
}

test build_path_scan_rejects_checkout_path { |ctx|
  let root = fs.cwd()?.resolve()?
  let prefix = test.temp_dir(ctx, name: "path-scan")?
  let identity = prefix / "share/zig-build/identity.json"
  identity.parent().mkdir(parents: true)?
  var document: Map[Any] = {}
  var tools: Map[Any] = {}
  tools = tools.set("clang", repeated("3", 64))
  document = document.set("tools", tools)
  identity.write(json.encode(document)?)
  build_lib.require_no_build_paths(prefix, root)?
  let notes = prefix / "share/zig-build/notes.txt"
  notes.write("built in " + (root / ".work").display())
  match build_lib.require_no_build_paths(prefix, root) {
    Ok(_) => test.fail("the build accepted an installed file that records the checkout path")
    Err(failure) => assert "notes.txt" in failure.message, failure.message
  }
}

test native_matrix_options {
  let filters = [
    "-Dtest-target-filter=x86", "-Dtest-target-filter=aarch64", "-Dtest-target-filter=bpf",
    "-Dtest-target-filter=wasm",
  ]
  let linux_expected = [
    "-j2", "-Denable-llvm=true", "-Dversion-string=0.17.1", "-Dgdb=/gdb", @filters,
    "-Dskip-darwin=true", "-Dskip-freebsd=true", "-Dskip-netbsd=true",
    "-Dskip-openbsd=true", "-Dskip-spirv=true", "-Dskip-windows=true",
  ]
  let macos_expected = [
    "-j2", "-Denable-llvm=true", "-Dversion-string=0.17.1", "-Dlldb=/lldb", @filters,
    "-Dskip-freebsd=true", "-Dskip-linux=true", "-Dskip-netbsd=true",
    "-Dskip-openbsd=true", "-Dskip-spirv=true", "-Dskip-windows=true",
  ]
  assert qualify.native_os("x86_64-linux-musl") == "linux"
  assert qualify.native_os("aarch64-macos") == "macos"
  assert qualify.native_matrix_args("0.17.1", Path("/gdb"), "linux") == linux_expected
  assert qualify.native_matrix_args("0.17.1", Path("/lldb"), "macos") == macos_expected
}

test failed_step_names { |ctx|
  let work = test.temp_dir(ctx, name: "failures")?
  let log = work / "failures.log"
  log.write(
    "test-functional\n"
    + "+- test-c-abi\n"
    + "   +- run test c-abi-v3\n"
    + "      +- compile test c-abi-v3 debug x86_64-linux-musl failure\n"
    + "error: '+false-deps-lzcnt-tzcnt' is not a recognized feature for this target (ignoring feature)\n"
    + "Build Summary: 3/6 steps succeeded (1 skipped); 9/11 tests passed\n"
    + "test-functional transitive failure\n"
    + "+- test-cases success\n"
    + "|  +- run exe safety.exact division failure - vectors success 10ms\n"
    + "|  +- compile exe safety.exact division failure - vectors debug x86_64-linux success 1s MaxRSS:163M\n"
    + "+- test-c-abi transitive failure\n"
    + "|  +- run test c-abi-v3 transitive failure\n"
    + "|     +- compile test c-abi-v3 debug x86_64-linux-musl failure 2s MaxRSS:90M\n"
    + "+- test-modules\n"
    + "   +- run test std-debug 3365 pass, 38 skip, 1 fail (3404 total) 4m MaxRSS:1G\n"
    + "error: 'tar.test.executable bit' failed:\n"
    + "       lib/std/testing.zig:584:14: 0x6daa99 in expect (test)\n")
  let expected = [
    "test-functional > test-c-abi > run test c-abi-v3 > compile test c-abi-v3 debug x86_64-linux-musl",
    "test-functional > test-modules > run test std-debug",
    "test-functional > test-modules > run test std-debug > tar.test.executable bit",
  ]
  let got = qualify.failed_steps(log)?
  assert got == expected, json.encode(got)?
}

test producer_pin_revision { |ctx|
  let lock = test.temp_path(ctx, name: "producer.lock.json")
  let revision = repeated("a", 40)
  lock.write(json.encode({producer_revision: revision})?)
  assert producer_pin_lib.load_producer_revision(lock)? == revision
  lock.write(json.encode({producer_revision: ""})?)
  assert producer_pin_lib.load_producer_revision(lock)? == null
  lock.write(json.encode({producer_revision: "not-a-commit"})?)
  assert producer_pin_lib.load_producer_revision(lock) is Err(_)
}

test producer_recipe_rewrite {
  let upstream = r"""FROM alpine:3.24.2@sha256:2222222222222222222222222222222222222222222222222222222222222222
ENV PATH=$PATH:/opt/laputa/bin

RUN apk add --no-cache \
    xz=5.8.4-r0
"""
  let served = producer_recipe_lib.serve_from_alpine_repository(upstream)?
  let lines = served.lines()
  assert lines[1] == producer_recipe_lib.ALPINE_KEY
  assert lines[4] == f"{producer_recipe_lib.APK_ADD} {producer_recipe_lib.ALPINE_REPOSITORIES} \\"
  assert producer_recipe_lib.serve_from_alpine_repository(served)? == served
  let rejected = [
    "FROM alpine AS one\nFROM alpine AS two\nRUN apk add --no-cache xz=5.8.4-r0\n",
    "FROM alpine\nRUN apk add --no-cache --repository=https://dl-cdn.alpinelinux.org/alpine/edge/main xz\n",
  ]
  for recipe in rejected {
    assert producer_recipe_lib.serve_from_alpine_repository(recipe) is Err(_)
  }
}
