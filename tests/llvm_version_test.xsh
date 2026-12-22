##! The pinned Zig source extracts, patches, and configures with the version fixture.

use common
use fetch_lib
use locks
use prepare
use process_lib
use targets

test llvm_version_fixture { |ctx|
  let root = fs.cwd()?.resolve()?
  let native = targets.native_target()?
  let sources = locks.load_sources(root / "sources.lock.json")?
  let _ = fetch_lib.tool_names(root / "locks/tools.lock.json")?
  let cmake = fetch_lib.install_locked("cmake", native.triple)? / "cmake"
  let ninja = fetch_lib.install_locked("gluon", native.triple)? / "ninja"
  let source_pin = locks.find_input(sources, "zig")?
  let archive = fetch_lib.fetch_pinned(source_pin)?
  let work = test.temp_dir(ctx, name: "llvm-version")?
  let source = prepare.prepare_source(archive, work / "source")?
  let _ = process_lib.run_checked([
    "sh", root / "tests/llvm-version.sh", cmake, ninja, source,
  ])?
}
