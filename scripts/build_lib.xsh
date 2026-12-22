##! Build and inspect the native Zig toolchain's stages.

use common
use elf_file
use fetch_lib
use hashing
use image_bytes
use jsonutil
use lock_text
use locks
use prepare
use process_lib
use safe_extract
use targets
use tool_cache

## The LLVM release linked into Zig.
export const LLVM_VERSION = "23.1.5"
## The LLVM producer repository.
export const LLVM_REPOSITORY = "laputa-systems/llvm-prebuilt-musl"

## One native build host and its fleet CPU floor.
export type NativeTarget = {
  triple: Str,
  zig: Str,
  machine: Str,
  oracle_pin: Str,
  cpu: Str,
  clang_cpu_flags: List[Str],
}

## The three native targets this checkout builds.
export const NATIVE_TARGETS: Map[NativeTarget] = {
  "x86_64-unknown-linux-musl": NativeTarget(
    triple: "x86_64-unknown-linux-musl", zig: "x86_64-linux-musl", machine: "x86_64",
    oracle_pin: "zig-oracle-x86_64-linux", cpu: "x86_64_v3+adx+aes+pclmul",
    clang_cpu_flags: ["-march=x86-64-v3", "-madx", "-maes", "-mpclmul"]),
  "aarch64-unknown-linux-musl": NativeTarget(
    triple: "aarch64-unknown-linux-musl", zig: "aarch64-linux-musl", machine: "aarch64",
    oracle_pin: "zig-oracle-aarch64-linux", cpu: "generic+aes+sha2",
    clang_cpu_flags: ["-march=armv8-a+crypto"]),
  "aarch64-apple-darwin": NativeTarget(
    triple: "aarch64-apple-darwin", zig: "aarch64-macos", machine: "aarch64",
    oracle_pin: "zig-oracle-aarch64-macos", cpu: "apple_m1",
    clang_cpu_flags: ["-mcpu=apple-m1"]),
}

## The native Zig build path is unavailable or failed.
export error BuildFailure = Failed

const ZIG_BUILD_FLAGS = [
  "-Doptimize=ReleaseFast", "-Dstrip=true", "-Denable-llvm=true", "-Duse-llvm=true", "-Dno-langref=true",
]
const LOG_TAIL_LINES = 40
const EXECUTABLES = ["cmake", "ninja", "xsh", "clang", "lld", "llvm_config"]

## One SDK archive receipt.
export type ArchiveReceipt = {name: Str, size: Int, sha256: Str}
## The LLVM SDK receipt recorded in the build identity.
export type SdkReceipt = {
  repository: Str,
  source_revision: Str,
  sources_lock_sha256: Str,
  artifacts: List[ArchiveReceipt],
  release_tag: Str?,
}
## An opened LLVM SDK prefix and its receipt.
export type Sdk = {path: Path, receipt: SdkReceipt}
## Upstream Zig identity.
export type Upstream = {
  version: Str,
  tag: Str,
  tag_object: Str,
  revision: Str,
  archive_sha256: Str,
}
## Downstream checkout identity.
export type Downstream = {revision: Str, sources_lock_sha256: Str, dirty: Bool, patches: Map[Str]}
## Host identity.
export type Host = {os: Str, machine: Str, target: Str}
## Per-stage build recipe.
export type BuildRecipe = {
  stage: Str,
  builder_sha256: Str,
  musl_headers_sha256: Str,
  flags: List[Str],
  bridge_build_type: Str,
  tools: Map[Str],
}
## The complete build-input recipe whose digest is the build ID.
export type Recipe = {
  schema_version: Int,
  upstream: Upstream,
  downstream: Downstream,
  llvm: SdkReceipt,
  host: Host,
  build: BuildRecipe,
}
## One stage's receipt entry.
export type StageReceipt = {
  stage: Str,
  build_id: Str,
  builder_sha256: Str,
  compiler_sha256: Str,
  llvm_link_inputs: List[Str],
}
## The configured CMake bridge.
export type Bridge = {link_inputs: List[Str], resource: Str}
## A compiled stage.
export type StageResult = {compiler: Path, link_inputs: List[Str]}

## Return the native target record for this host.
export proc native_build_target() -> Result[NativeTarget, Error] {
  let triple = targets.native_target()?.triple
  if triple in NATIVE_TARGETS {
    return Ok(NATIVE_TARGETS.get(triple)?)
  }
  Err(BuildFailure.Failed(f"no native Zig build path for {triple}"))
}

## The Zig flags for one native target.
export pure zig_build_flags(native: NativeTarget) -> List[Str] {
  [f"-Dcpu={native.cpu}"] + ZIG_BUILD_FLAGS
}

proc extra_text(item: locks.Input, key: Str) -> Result[Str, Error] {
  match item.extra.get(key) ?? null {
    text is Str => Ok(text)
    else => Err(BuildFailure.Failed(f"sources.lock.json: {item.name} lacks {key}"))
  }
}

proc is_file_following(path: Path) -> Bool {
  match fs.stat(path, follow_symlinks: true) {
    Ok(info) => info.kind == "file"
    Err(_) => false
  }
}

## Verify an LLVM SDK directory and return its receipt.
export proc open_sdk(
  directory: Path,
  revision: Str,
  target: targets.Target,
  musl_version: Str,
  work: Path,
) -> Result[Sdk, Error] {
  if !rx"^[a-f0-9]{40}$".matches(revision) {
    return Err(BuildFailure.Failed("LLVM_PRODUCER_REVISION must be a full Git commit ID"))
  }
  let sdk_directory = work / "sdk"
  var sdk: Path? = null
  var archive_receipts: List[ArchiveReceipt] = []
  var lock_digests: Set[Str] = set.empty()
  var apple_versions: Set[Str] = set.empty()
  for product in ["llvm", "llvm-dev"] {
    let stem = f"{product}-{LLVM_VERSION}-{target.triple}"
    let manifest = directory / f"{stem}.manifest.json"
    let platform_check = if target.triple == "aarch64-apple-darwin" {
      "and .sdk_version == \"27.2\" and .deployment_target == \"13.0\" "
    } else {
      "and .musl_version == $musl "
    }
    let expression = "select(.schema_version == 1 and .product == $product and .version == $version "
      + "and .target == $target and .source_revision == $revision and .build_dirty == false "
      + platform_check
      + "and (.size | type) == \"number\") "
      + "| [.sources_lock_sha256, .sha256, .size, (.sdk_version // \"\"), (.deployment_target // \"\")] | @tsv"
    let manifest_fields = process_lib.check_output_text([
      "jaq", "-er", "--arg", "product", product, "--arg", "version", LLVM_VERSION,
      "--arg", "target", target.triple, "--arg", "revision", revision,
      "--arg", "musl", musl_version, expression, manifest,
    ])?.trim()
    let fields = manifest_fields.split(separator: "\t")
    if fields.len() < 3 {
      return Err(BuildFailure.Failed(
        f"not enough values to unpack (expected at least 3, got {fields.len()})"))
    }
    let lock_digest = fields[0]
    let expected_sha256 = fields[1]
    let expected_size_text = fields[2]
    if target.triple == "aarch64-apple-darwin" {
      let sdk_version = if fields.len() > 3 { fields[3] } else { "" }
      let deployment = if fields.len() > 4 { fields[4] } else { "" }
      apple_versions = apple_versions.add(f"{sdk_version}\t{deployment}")
    }
    if !hashing.is_sha256(lock_digest) or !hashing.is_sha256(expected_sha256) {
      return Err(BuildFailure.Failed(f"{manifest}: invalid archive or producer lock digest"))
    }
    lock_digests = lock_digests.add(lock_digest)
    let archive = directory / f"{stem}.tar.xz"
    let found = hashing.digest_file(archive)?
    let expected_size = match expected_size_text.parse_int() {
      Ok(number) => number
      Err(_) => {
        return Err(BuildFailure.Failed(f"invalid literal for int() with base 10: {targets.quoted(expected_size_text)}"))
      }
    }
    if found.sha256 != expected_sha256 or found.size != expected_size {
      return Err(BuildFailure.Failed(f"{archive}: bytes do not match the producer manifest"))
    }
    archive_receipts += [ArchiveReceipt(name: archive.name(), size: found.size, sha256: found.sha256)]
    if sdk == null {
      sdk = prepare.unpack(archive, sdk_directory)?
    } else {
      let installed = sdk ?? sdk_directory
      let overlay_dir = work / "llvm-dev-overlay"
      let overlay_root = prepare.unpack(archive, overlay_dir)?
      if overlay_root.name() != installed.name() {
        return Err(BuildFailure.Failed(f"{archive}: the development archive must overlay {installed.name()}"))
      }
      let _ = fs.copy_tree(overlay_root, installed, parents: true, overwrite: true)?
      overlay_dir.remove()?
    }
    if hashing.sha256_file(archive)? != found.sha256 {
      return Err(BuildFailure.Failed(f"{archive}: archive changed during extraction"))
    }
  }
  if sdk == null or lock_digests.len() != 1 {
    return Err(BuildFailure.Failed("the LLVM compiler and development artifacts must share a source lock"))
  }
  if target.triple == "aarch64-apple-darwin" and apple_versions.to_list() != ["27.2\t13.0"] {
    return Err(BuildFailure.Failed("the LLVM artifacts must share the Apple SDK and deployment versions"))
  }
  let sdk_path = sdk ?? sdk_directory
  let sdk_version = process_lib.check_output_text([sdk_path / "bin/llvm-config", "--version"])?.trim()
  if sdk_version != LLVM_VERSION {
    return Err(BuildFailure.Failed(f"expected LLVM {LLVM_VERSION}, resolved LLVM {sdk_version}"))
  }
  Ok(Sdk(path: sdk_path, receipt: SdkReceipt(
    repository: LLVM_REPOSITORY,
    source_revision: revision,
    sources_lock_sha256: lock_digests.to_list()[0],
    artifacts: archive_receipts,
    release_tag: null,
  )))
}

## The child environment with compiler and cache variables removed.
export proc build_environment() -> Result[Map[Bytes], Error] {
  let ignored = [
    "CC", "CXX", "CFLAGS", "CPPFLAGS", "CXXFLAGS", "LDFLAGS", "CPATH", "LIBRARY_PATH",
    "C_INCLUDE_PATH", "CPLUS_INCLUDE_PATH", "MAKEFLAGS", "MFLAGS",
  ]
  var kept: Map[Bytes] = {}
  for entry in env.entries()? {
    let name = entry.name.utf8()?
    if name in ignored or name.starts_with("ZIG_") or name.starts_with("CMAKE_") {
      continue
    }
    kept = kept.set(name, entry.value)
  }
  Ok(kept)
}

## Reject an unexpected Mach-O dependency set from `otool -L`.
export proc check_macho_dependencies(output: Str) -> Result[Unit, Error] {
  let lines = output.lines()
  let rest = if lines.len() > 1 { lines[1..] } else { [] }
  var dependencies: Set[Str] = set.empty()
  for line in rest {
    let parts = line.split(separator: " (", maxsplit: 1)
    dependencies = dependencies.add(parts[0].trim())
  }
  let allowed = [
    "/usr/lib/libSystem.B.dylib", "/usr/lib/libc++.1.dylib",
    "/System/Library/Frameworks/CoreFoundation.framework/Versions/A/CoreFoundation",
    "/System/Library/Frameworks/CoreServices.framework/Versions/A/CoreServices",
  ]
  let missing = [item for item in allowed if !(item in dependencies)]
  let expected_present = [item for item in dependencies if item in allowed]
  let extra = [item for item in dependencies if !(item in allowed)] |> sort |> collect()
  let required = ["/usr/lib/libSystem.B.dylib", "/usr/lib/libc++.1.dylib"]
  let absent = [item for item in required if !(item in dependencies)]
  let _ = missing
  let _ = expected_present
  if extra.len() > 0 or absent.len() > 0 {
    let listed = dependencies.to_list() |> sort |> collect()
    return Err(BuildFailure.Failed(f"unexpected Mach-O dependencies: {lock_text.listed(listed)}"))
  }
  Ok(())
}

## Check the Mach-O dependency set of one compiler.
export proc verify_macho_dependencies(compiler: Path, env: Map[Bytes]) -> Result[Unit, Error] {
  let output = process_lib.check_output_text(["otool", "-L", compiler], env: env)?
  check_macho_dependencies(output)
}

## Write an ordered JSON document atomically.
export proc write_json(path: Path, fields: List[jsonutil.Field]) -> Result[Unit, Error] {
  jsonutil.write_json(path, fields)
}

## Build the musl headers for the C++ bridge.
export proc musl_headers(
  item: locks.Input,
  native: NativeTarget,
  sdk: Path,
  work: Path,
  env: Map[Bytes],
) -> Result[Path, Error] {
  let archive = fetch_lib.fetch_pinned(item)?
  let source = prepare.unpack(archive, work / "musl-source")?
  let build = work / "musl-build"
  build.mkdir()?
  let destination = work / "musl-headers"
  let compile_env = process_lib.environment_set(
    process_lib.environment_set(env, "CC", (sdk / "bin/clang").display()), "LIBCC", " ")
  let _ = process_lib.run_owned([
    source / "configure", "--prefix=/usr", "--disable-shared", f"--target={native.machine}",
  ], cwd: build, env: compile_env)?
  let _ = process_lib.run_owned(["make", f"DESTDIR={destination}", "install-headers"], cwd: build, env: env)?
  Ok(destination / "usr/include")
}

## Configure the CMake bridge for one source tree.
export proc configure_bridge(
  native: NativeTarget,
  cmake: Path,
  ninja: Path,
  sdk: Path,
  headers: Path?,
  source: Path,
  build: Path,
  env: Map[Bytes],
) -> Result[Bridge, Error] {
  let resource = process_lib.check_output_text([sdk / "bin/clang", "--print-resource-dir"], env: env)?.trim()
  let resource_dir = Path(resource)
  if !resource_dir.resolve()?.starts_with(sdk.resolve()?) {
    return Err(BuildFailure.Failed(f"unexpected Clang resource directory: {resource_dir}"))
  }
  let sdk_lib = sdk / "lib"
  let sdk_runtime = resource_dir / "lib/linux"
  let header_text = if let installed = headers { installed.display() } else { "" }
  var cc_flags: List[Str] = native.clang_cpu_flags + [
    "-nostdinc", "-isystem", (resource_dir / "include").display(), "-isystem", header_text,
  ]
  var cxx_flags: List[Str] = ["-isystem", (sdk / "include/c++/v1").display()] + cc_flags
  var runtime_libraries: List[Path] = [
    sdk_lib / "libc++.a", sdk_lib / "libunwind.a",
    sdk_runtime / f"libclang_rt.builtins-{native.machine}.a",
  ]
  let darwin = native.triple == "aarch64-apple-darwin"
  var sysroot = ""
  if darwin {
    sysroot = process_lib.check_output_text(["xcrun", "--show-sdk-path"], env: env)?.trim()
    let sdk_version = process_lib.check_output_text(["xcrun", "--show-sdk-version"], env: env)?.trim()
    if sdk_version != "27.2" {
      return Err(BuildFailure.Failed(f"expected Apple SDK 27.2, found {sdk_version}"))
    }
    cc_flags = native.clang_cpu_flags + ["-isysroot", sysroot]
    cxx_flags = cc_flags
    runtime_libraries = []
  }
  let root = common.root()?
  let platform_args = if darwin {
    [f"-DCMAKE_OSX_SYSROOT={sysroot}", "-DCMAKE_OSX_DEPLOYMENT_TARGET=13.0"]
  } else {
    ["-DCMAKE_EXE_LINKER_FLAGS=-static"]
  }
  let libraries = [library.display() for library in runtime_libraries].join(separator: ";")
  let linker = if darwin { "ld64.lld" } else { "ld.lld" }
  let cmake_args: List[Any] = [
    cmake, "-S", source, "-B", build, "-G", "Ninja",
    f"-DCMAKE_MAKE_PROGRAM={ninja}",
    f"-DCMAKE_C_COMPILER={sdk / "bin/clang"}",
    f"-DCMAKE_CXX_COMPILER={sdk / "bin/clang++"}",
    f"-DCMAKE_C_COMPILER_TARGET={native.triple}",
    f"-DCMAKE_CXX_COMPILER_TARGET={native.triple}",
    f"-DCMAKE_LINKER={sdk / "bin" / linker}",
    f"-DCMAKE_AR={sdk / "bin/llvm-ar"}",
    f"-DCMAKE_RANLIB={sdk / "bin/llvm-ranlib"}",
    "-DCMAKE_BUILD_TYPE=Release",
    @platform_args,
    f"-DCMAKE_C_FLAGS={shlex.join(cc_flags)}",
    f"-DCMAKE_CXX_FLAGS={shlex.join(cxx_flags)}",
    f"-DCMAKE_PROJECT_INCLUDE={root / "cmake/owned-sdk.cmake"}",
    f"-DZIG_LLVM_SDK={sdk}",
    f"-DZIG_OWNED_RUNTIME_LIBRARIES={libraries}",
    f"-DZIG_TARGET_TRIPLE={native.zig}",
    f"-DZIG_TARGET_MCPU={native.cpu}",
    "-DZIG_USE_LLVM_CONFIG=ON",
    "-DZIG_STATIC_LLVM=ON",
    "-DZIG_STATIC_ZLIB=ON",
    f"-DZLIB={sdk_lib / "libz.a"}",
    "-DCMAKE_REQUIRE_FIND_PACKAGE_llvm=ON",
    "-DCMAKE_REQUIRE_FIND_PACKAGE_clang=ON",
    "-DCMAKE_REQUIRE_FIND_PACKAGE_lld=ON",
  ]
  let _ = process_lib.run_owned(cmake_args, env: env)?
  let link_inputs = (build / "llvm-link-inputs.txt").read_text()?.split(separator: ";")
  for entry in link_inputs {
    if entry in ["-lc", "-lm", "-lrt", "-ldl", "-lpthread"] or (darwin and entry == "-lc++") {
      continue
    }
    let archive = Path(entry)
    let suffix_ok = archive.display().ends_with(".a")
    if !suffix_ok or !is_file_following(archive) or !archive.resolve()?.starts_with(sdk.resolve()?) {
      return Err(BuildFailure.Failed(f"link input outside the LLVM SDK: {entry}"))
    }
  }
  var names_set: Set[Str] = set.empty()
  for entry in link_inputs {
    let parts = entry.split(separator: "/")
    names_set = names_set.add(parts[parts.len() - 1])
  }
  let required = ["libLLVMCore.a", "libclangBasic.a", "liblldELF.a", "libz.a"]
  let missing = [item for item in required if !(item in names_set)] |> sort |> collect()
  if missing.len() > 0 {
    return Err(BuildFailure.Failed(f"missing LLVM link inputs: {lock_text.listed(missing)}"))
  }
  let _ = process_lib.run_owned([cmake, "--build", build, "--target", "zigcpp"], env: env)?
  Ok(Bridge(link_inputs: link_inputs, resource: resource))
}

proc list_index(items: List[Str], needle: Str) -> Int? {
  for index in range(items.len()) {
    return index when items[index] == needle
  }
  null
}

## Compile one stage from a fresh patched source tree.
export proc compile_stage(
  native: NativeTarget,
  builder: Path,
  source_archive: Path,
  version: Str,
  build_id: Str,
  sdk: Path,
  headers: Path?,
  cmake: Path,
  ninja: Path,
  work: Path,
  env: Map[Bytes],
  maxrss: Int?,
) -> Result[StageResult, Error] {
  work.mkdir()?
  let source = prepare.prepare_source(source_archive, work / "source")?
  let bridge = work / "bridge"
  let configured = configure_bridge(native, cmake, ninja, sdk, headers, source, bridge, env)?
  let libc = work / "libc.txt"
  let darwin = native.triple == "aarch64-apple-darwin"
  let sysroot = if darwin {
    process_lib.check_output_text(["xcrun", "--show-sdk-path"], env: env)?.trim()
  } else {
    ""
  }
  if !darwin {
    let header_text = if let installed = headers { installed.display() } else { "" }
    libc.write(
      f"include_dir={header_text}\nsys_include_dir={header_text}\ncrt_dir={sdk / "lib/musl"}\n"
      + f"cc_dir={Path(configured.resource) / "lib/linux"}\nmsvc_lib_dir=\nkernel32_lib_dir=\ndarwin_sdk_dir=\n")
  }
  let stage = work / "stage"
  let log_path = work / "zig-build.log"
  log_path.write("")
  let build_env = process_lib.environment_set(env, "ZIG_GLOBAL_CACHE_DIR", (work / "global-cache").display())
  let maxrss_args = if let limit = maxrss { ["--maxrss", f"{limit}"] } else { [] }
  let darwin_args = if darwin {
    ["--sysroot", sysroot, "-Downed-framework-path=/System/Library/Frameworks",
     f"-Downed-libcxx={sysroot}/usr/lib/libc++.tbd", "-Downed-macos-deployment-target=true"]
  } else {
    []
  }
  let libc_args = if darwin { [] } else { [f"-Downed-libc-file={libc}"] }
  let build_args: List[Any] = [
    builder, "build", f"--zig-lib={source / "lib"}", "install", "--prefix", stage,
    "--cache-dir", work / "zig-cache",
    @maxrss_args,
    @darwin_args,
    f"-Dversion-string={version}", f"-Dtarget={native.zig}",
    @zig_build_flags(native),
    f"-Downed-build-id={build_id}",
    f"-Dconfig_h={bridge / "config.h"}",
    @libc_args,
    "--verbose-link",
  ]
  let _ = process_lib.run_owned(build_args, cwd: source, env: build_env, log: log_path)?
  let compiler = stage / "bin/zig"
  if darwin {
    let lines = log_path.read_text()?.lines()
    var commands: List[Str] = []
    for line in lines {
      if "zig ld " in line and "zig_zcu.o" in line {
        let stripped = line.trim()
        let command = if stripped.starts_with("error: ") {
          stripped.byte_slice(7)
        } else {
          stripped
        }
        commands += [command]
      }
    }
    if commands.len() != 1 {
      return Err(BuildFailure.Failed(f"expected one compiler link command, found {commands.len()}"))
    }
    var args = shlex.split(commands[0])?
    if args.len() < 2 or args[0] != "zig" or args[1] != "ld" {
      return Err(BuildFailure.Failed("unexpected compiler link command"))
    }
    args = args[2..]
    let platform_index = if let found = list_index(args, "-platform_version") {
      found
    } else {
      return Err(BuildFailure.Failed("list.index(x): x not in list"))
    }
    if args.len() <= platform_index + 2 or args[platform_index + 1] != "macos" {
      return Err(BuildFailure.Failed("unexpected compiler link platform"))
    }
    args[platform_index + 2] = "13.0"
    let output_index = if let found = list_index(args, "-o") {
      found
    } else {
      return Err(BuildFailure.Failed("list.index(x): x not in list"))
    }
    if args.len() <= output_index + 1 {
      return Err(BuildFailure.Failed("list.index(x): x not in list"))
    }
    args[output_index + 1] = compiler.display()
    var filtered: List[Str] = []
    for index in range(args.len()) {
      let arg = args[index]
      if arg == "-l" and index + 1 < args.len() and args[index + 1].starts_with("/") {
        continue
      }
      filtered += [arg]
    }
    let link_args: List[Any] = [sdk / "bin/ld64.lld", "-arch", "arm64", @filtered]
    let _ = process_lib.run_owned(link_args, env: env)?
    verify_macho_dependencies(compiler, env)?
  } else {
    let interpreter = elf_file.interpreter(compiler)?
    if interpreter != null or elf_file.dependencies(compiler)?.len() > 0 {
      return Err(BuildFailure.Failed("the owned Linux compiler must be statically linked"))
    }
  }
  let reported = process_lib.check_output_bytes([compiler, "version"], env: env)?
  if reported != bytes.from_text(f"{version}\n") {
    return Err(BuildFailure.Failed("the built compiler reports a different Zig version"))
  }
  let include = stage / "lib/zig/include"
  (include / "arm_neon.h").rename(to: include / "arm_neon_zig.h", overwrite: true)?
  (Path(configured.resource) / "include/arm_neon.h").copy(to: include / "arm_neon_llvm.h", overwrite: true)?
  let root = common.root()?
  (root / "cmake/arm_neon.h").copy(to: include / "arm_neon.h", overwrite: true)?
  (source / "LICENSE").copy(to: stage / "LICENSE", overwrite: true)?
  let _ = fs.copy_tree(root / "licenses", stage / "share/licenses", parents: true)?
  Ok(StageResult(compiler: compiler, link_inputs: configured.link_inputs))
}

## Reject an installed tree whose files record the checkout path.
export proc require_no_build_paths(prefix: Path, root: Path) -> Result[Unit, Error] {
  let needle = bytes.from_text(root.display())
  let entries = fs.walk(prefix, gitignore: false, hidden: true)? |> collect()
  let ordered = entries |> sort-by { |entry| entry.path.display() } |> collect()
  for entry in ordered {
    if entry.kind != "file" {
      continue
    }
    let data = entry.path.read_bytes()?
    if data.find(needle) != null {
      return Err(BuildFailure.Failed(f"{entry.path} records the build checkout path {root}"))
    }
  }
  Ok(())
}

proc map_sorted_fields(table: Map[Str]) -> jsonutil.Obj {
  let keys = table.keys() |> sort |> collect()
  var fields: List[jsonutil.Field] = []
  for key in keys {
    fields += [jsonutil.Field(key:, value: table.get(key)?)]
  }
  jsonutil.Obj(fields: fields)
}

proc map_ordered_fields(table: Map[Str], keys: List[Str]) -> jsonutil.Obj {
  var fields: List[jsonutil.Field] = []
  for key in keys {
    fields += [jsonutil.Field(key:, value: table.get(key)?)]
  }
  jsonutil.Obj(fields: fields)
}

proc upstream_json(upstream: Upstream) -> jsonutil.Obj {
  jsonutil.Obj(fields: [
    jsonutil.Field(key: "version", value: upstream.version),
    jsonutil.Field(key: "tag", value: upstream.tag),
    jsonutil.Field(key: "tag_object", value: upstream.tag_object),
    jsonutil.Field(key: "revision", value: upstream.revision),
    jsonutil.Field(key: "archive_sha256", value: upstream.archive_sha256),
  ])
}

proc downstream_json(downstream: Downstream) -> jsonutil.Obj {
  jsonutil.Obj(fields: [
    jsonutil.Field(key: "revision", value: downstream.revision),
    jsonutil.Field(key: "sources_lock_sha256", value: downstream.sources_lock_sha256),
    jsonutil.Field(key: "dirty", value: downstream.dirty),
    jsonutil.Field(key: "patches", value: map_sorted_fields(downstream.patches)),
  ])
}

proc artifacts_json(artifacts: List[ArchiveReceipt]) -> List[Any] {
  [jsonutil.Obj(fields: [
    jsonutil.Field(key: "name", value: artifact.name),
    jsonutil.Field(key: "size", value: artifact.size),
    jsonutil.Field(key: "sha256", value: artifact.sha256),
  ]) for artifact in artifacts]
}

proc sdk_receipt_json(receipt: SdkReceipt) -> jsonutil.Obj {
  jsonutil.Obj(fields: [
    jsonutil.Field(key: "repository", value: receipt.repository),
    jsonutil.Field(key: "source_revision", value: receipt.source_revision),
    jsonutil.Field(key: "sources_lock_sha256", value: receipt.sources_lock_sha256),
    jsonutil.Field(key: "artifacts", value: artifacts_json(receipt.artifacts)),
    jsonutil.Field(key: "release_tag", value: receipt.release_tag),
  ])
}

proc host_json(host: Host) -> jsonutil.Obj {
  jsonutil.Obj(fields: [
    jsonutil.Field(key: "os", value: host.os),
    jsonutil.Field(key: "machine", value: host.machine),
    jsonutil.Field(key: "target", value: host.target),
  ])
}

proc build_recipe_json(build: BuildRecipe) -> jsonutil.Obj {
  jsonutil.Obj(fields: [
    jsonutil.Field(key: "stage", value: build.stage),
    jsonutil.Field(key: "builder_sha256", value: build.builder_sha256),
    jsonutil.Field(key: "musl_headers_sha256", value: build.musl_headers_sha256),
    jsonutil.Field(key: "flags", value: build.flags),
    jsonutil.Field(key: "bridge_build_type", value: build.bridge_build_type),
    jsonutil.Field(key: "tools", value: map_ordered_fields(build.tools, EXECUTABLES)),
  ])
}

proc recipe_fields(recipe: Recipe) -> List[jsonutil.Field] {
  [
    jsonutil.Field(key: "schema_version", value: recipe.schema_version),
    jsonutil.Field(key: "upstream", value: upstream_json(recipe.upstream)),
    jsonutil.Field(key: "downstream", value: downstream_json(recipe.downstream)),
    jsonutil.Field(key: "llvm", value: sdk_receipt_json(recipe.llvm)),
    jsonutil.Field(key: "host", value: host_json(recipe.host)),
    jsonutil.Field(key: "build", value: build_recipe_json(recipe.build)),
  ]
}

proc stage_receipts_json(stages: List[StageReceipt]) -> List[Any] {
  [jsonutil.Obj(fields: [
    jsonutil.Field(key: "stage", value: stage.stage),
    jsonutil.Field(key: "build_id", value: stage.build_id),
    jsonutil.Field(key: "builder_sha256", value: stage.builder_sha256),
    jsonutil.Field(key: "compiler_sha256", value: stage.compiler_sha256),
    jsonutil.Field(key: "llvm_link_inputs", value: stage.llvm_link_inputs),
  ]) for stage in stages]
}

proc tool_receipts_json(paths: Map[Str], digests: Map[Str]) -> jsonutil.Obj {
  var fields: List[jsonutil.Field] = []
  for name in EXECUTABLES {
    fields += [jsonutil.Field(key: name, value: jsonutil.Obj(fields: [
      jsonutil.Field(key: "path", value: paths.get(name)?),
      jsonutil.Field(key: "sha256", value: digests.get(name)?),
    ]))]
  }
  jsonutil.Obj(fields: fields)
}

proc retire_failed(work: Path, work_dir: Path) -> Result[Unit, Error] {
  var first: Error? = null
  match fs.children(work) {
    Ok(children_stream) => {
      let children = children_stream |> collect()
      let staged = children
        |> where .kind == "dir" and .name.starts_with("stage")
        |> sort-by .name
        |> collect()
      for child in staged {
        let log = child.path / "zig-build.log"
        if !(log.exists() ?? false) {
          continue
        }
        let preserved = work_dir / f"{work.name()}-{child.name}.log"
        match log.copy(to: preserved, overwrite: true) {
          Ok(_) => {
            eprint f"preserved compiler log: {preserved}"
            match log.read_bytes() {
              Ok(data) => match image_bytes.decode_lossy(data) {
                Ok(text) => {
                  let lines = text.lines()
                  let start = if lines.len() > LOG_TAIL_LINES { lines.len() - LOG_TAIL_LINES } else { 0 }
                  eprint lines[start..].join(separator: "\n")
                }
                Err(failure) => { first = first ?? failure }
              }
              Err(failure) => { first = first ?? failure }
            }
          }
          Err(failure) => { first = first ?? failure }
        }
      }
    }
    Err(failure) => { first = first ?? failure }
  }
  match work.remove() {
    Ok(_) => {}
    Err(failure) => { first = first ?? failure }
  }
  if let failure = first {
    return Err(failure)
  }
  Ok(())
}

## Build the requested stages in a fresh scratch directory.
export proc build_native(
  directory: Path,
  revision: Str,
  stages: List[Str],
  maxrss: Int?,
) -> Result[Unit, Error] {
  let native = native_build_target()?
  let root = common.root()?
  let work_dir = common.work(root)
  let work = common.mkdtemp("zig-build-", work_dir)?
  print f"build directory: {work}"
  let _ = io.flush_stdout()?
  errdefer {
    match retire_failed(work, work_dir) {
      Ok(_) => {}
      Err(failure) => {
        eprint f"could not retire failed build directory {work}: {failure.message}"
      }
    }
  }
  build_into(directory, revision, native, work, stages, maxrss)?
  Ok(())
}

## Build the requested stages into `work`.
export proc build_into(
  directory: Path,
  revision: Str,
  native: NativeTarget,
  work: Path,
  stages: List[Str],
  maxrss: Int?,
) -> Result[Unit, Error] {
  let root = common.root()?
  let target = targets.target_for_triple(native.triple)?
  let sources = locks.load_sources(root / "sources.lock.json")?
  let tool_lock = root / "locks/tools.lock.json"
  let _ = tool_cache.validated_entries(tool_lock)?
  let source_pin = locks.find_input(sources, "zig")?
  let musl = locks.find_input(sources, "musl")?
  let seed_pin = locks.find_input(sources, native.oracle_pin)?
  let opened = open_sdk(directory, revision, target, musl.version, work)?
  let sdk = opened.path
  let sdk_receipt = opened.receipt
  let source_archive = fetch_lib.fetch_pinned(source_pin)?
  let seed_archive = fetch_lib.fetch_pinned(seed_pin)?
  let seed_root = prepare.unpack(seed_archive, work / "seed")?
  let seed = seed_root / "zig"
  var env = build_environment()?
  let seed_version = process_lib.check_output_bytes([seed, "version"], env: env)?
  if seed_version != bytes.from_text(f"{source_pin.version}\n") {
    return Err(BuildFailure.Failed("the pinned seed reports a different Zig version"))
  }
  let cmake = fetch_lib.install_locked("cmake", target.triple)? / "cmake"
  let ninja = fetch_lib.install_locked("gluon", target.triple)? / "ninja"
  let darwin = native.triple == "aarch64-apple-darwin"
  if darwin {
    env = process_lib.environment_set(env, "MACOSX_DEPLOYMENT_TARGET", "13.0")
  }
  let headers = if darwin {
    null
  } else {
    musl_headers(musl, native, sdk, work, env)?
  }
  let downstream_revision = process_lib.check_output_text(["git", "rev-parse", "HEAD"], cwd: root)?.trim()
  let downstream_dirty = process_lib.check_output_text(["git", "status", "--porcelain"], cwd: root)?.trim().byte_len() > 0
  let xsh_path = applet.current_exe()?
  let paths: Map[Str] = {
    cmake: cmake.display(),
    ninja: ninja.display(),
    xsh: xsh_path.display(),
    clang: (sdk / "bin/clang").display(),
    lld: (sdk / "bin" / (if darwin { "ld64.lld" } else { "ld.lld" })).display(),
    llvm_config: (sdk / "bin/llvm-config").display(),
  }
  var tool_digests: Map[Str] = {}
  var tool_paths_by_name: Map[Str] = {}
  for name in EXECUTABLES {
    let path = Path(paths.get(name)?)
    tool_paths_by_name = tool_paths_by_name.set(name, path.display())
    tool_digests = tool_digests.set(name, hashing.sha256_file(path)?)
  }
  let patch_dir = root / "patches"
  var patch_digests: Map[Str] = {}
  let patch_files = fs.children(patch_dir)?
    |> where .name.ends_with(".patch")
    |> sort-by .name
    |> collect()
  for patch in patch_files {
    patch_digests = patch_digests.set(patch.name, hashing.sha256_file(patch.path)?)
  }
  let upstream = Upstream(
    version: source_pin.version,
    tag: extra_text(source_pin, "tag")?,
    tag_object: extra_text(source_pin, "tag_object")?,
    revision: extra_text(source_pin, "revision")?,
    archive_sha256: source_pin.sha256,
  )
  let downstream = Downstream(
    revision: downstream_revision,
    sources_lock_sha256: hashing.sha256_file(root / "sources.lock.json")?,
    dirty: downstream_dirty,
    patches: patch_digests,
  )
  let host = Host(os: target.os, machine: target.machine, target: target.triple)
  var built: List[StageReceipt] = []
  var builder = seed
  var builder_sha256 = hashing.sha256_file(builder)?
  for name in stages {
    let build_recipe = BuildRecipe(
      stage: name,
      builder_sha256: builder_sha256,
      musl_headers_sha256: musl.sha256,
      flags: zig_build_flags(native),
      bridge_build_type: "Release",
      tools: tool_digests,
    )
    let recipe = Recipe(
      schema_version: 1,
      upstream: upstream,
      downstream: downstream,
      llvm: sdk_receipt,
      host: host,
      build: build_recipe,
    )
    let canonical = json.encode(recipe)?
    let build_id = hash.sha256(bytes.from_text(canonical)).hex()
    let compiled = compile_stage(
      native: native, builder: builder, source_archive: source_archive, version: source_pin.version,
      build_id: build_id, sdk: sdk, headers: headers, cmake: cmake, ninja: ninja, work: work / name,
      env: env, maxrss: maxrss,
    )?
    let compiler = compiled.compiler
    let compiler_sha256 = hashing.sha256_file(compiler)?
    let provenance_path = compiler.parent().parent() / "share/zig-build/identity.json"
    provenance_path.parent().mkdir(parents: true)?
    var identity_fields = recipe_fields(recipe)
    identity_fields += [jsonutil.Field(key: "build_id", value: build_id)]
    identity_fields += [jsonutil.Field(key: "compiler_sha256", value: compiler_sha256)]
    write_json(provenance_path, identity_fields)?
    require_no_build_paths(compiler.parent().parent(), root)?
    built += [StageReceipt(
      stage: name,
      build_id: build_id,
      builder_sha256: builder_sha256,
      compiler_sha256: compiler_sha256,
      llvm_link_inputs: compiled.link_inputs,
    )]
    print f"{name}: {compiler}"
    let _ = io.flush_stdout()?
    builder = compiler
    builder_sha256 = compiler_sha256
  }
  var receipt_fields: List[jsonutil.Field] = [
    jsonutil.Field(key: "schema_version", value: 1),
    jsonutil.Field(key: "target", value: target.triple),
    jsonutil.Field(key: "source_sha256", value: source_pin.sha256),
    jsonutil.Field(key: "seed_sha256", value: seed_pin.sha256),
    jsonutil.Field(key: "llvm", value: sdk_receipt_json(sdk_receipt)),
    jsonutil.Field(key: "stages", value: stage_receipts_json(built)),
  ]
  if "stage2" in stages {
    receipt_fields += [jsonutil.Field(key: "packaged_stage", value: "stage2")]
  }
  receipt_fields += [jsonutil.Field(key: "build_tools", value: tool_receipts_json(tool_paths_by_name, tool_digests))]
  write_json(work / "build-receipt.json", receipt_fields)?
  Ok(())
}
