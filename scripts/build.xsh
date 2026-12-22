##! Build the native Zig toolchain.

use build_lib
use common
use process_lib
use targets

let root = common.root()?
let interrupted = fs.temp_sibling(common.work(root) / "zig-build-interrupted")?
defer process_lib.reraise(interrupted)

on SIGINT [fs, process, error] {
  process_lib.record_signal(interrupted, "INT")?
  exit 130
}

on SIGHUP [fs, process, error] {
  process_lib.record_signal(interrupted, "HUP")?
  exit 129
}

on SIGQUIT [fs, process, error] {
  process_lib.record_signal(interrupted, "QUIT")?
  exit 131
}

on SIGTERM [fs, process, error] {
  process_lib.record_signal(interrupted, "TERM")?
  exit 143
}

proc print_usage() {
  print "Usage: build.xsh LLVM_RELEASE_DIR LLVM_PRODUCER_REVISION ZIG_MAXRSS [--stage1-only]"
  print "Ctrl-C cancels an active child process or stops after the current file operation."
  print "A second Ctrl-C forces exit. The shell reports 130 after Ctrl-C and 143 after SIGTERM."
}

proc build_main(argv: List[Str]) -> Result[Int, Error] {
  if argv.len() < 3 {
    return Err(build_lib.BuildFailure.Failed(
      f"not enough values to unpack (expected at least 3, got {argv.len()})"))
  }
  let directory = argv[0]
  let revision = argv[1]
  let maxrss_text = argv[2]
  let mode = argv[3..]
  if directory == "" {
    return Err(build_lib.BuildFailure.Failed(
      "set LLVM_RELEASE_DIR to the verified local producer artifact directory"))
  }
  if mode.len() > 0 and !(mode.len() == 1 and mode[0] == "--stage1-only") {
    return Err(build_lib.BuildFailure.Failed(f"unknown build mode {mode.join(separator: " ")}"))
  }
  if maxrss_text != "" and !rx"^[0-9]+$".matches(maxrss_text) {
    return Err(build_lib.BuildFailure.Failed(
      f"ZIG_MAXRSS must be a byte count, not {targets.quoted(maxrss_text)}"))
  }
  let stages = if mode.len() == 1 { ["stage1"] } else { ["stage1", "stage2"] }
  var maxrss: Int? = null
  if maxrss_text != "" {
    maxrss = match maxrss_text.parse_int() {
      Ok(limit) => limit
      Err(_) => {
        return Err(build_lib.BuildFailure.Failed(
          f"ZIG_MAXRSS must be a byte count, not {targets.quoted(maxrss_text)}"))
      }
    }
  }
  let build_dir = Path(directory).resolve()?
  build_lib.build_native(build_dir, revision, stages, maxrss)?
  Ok(0)
}

if args == ["--help"] {
  print_usage()
  exit 0
}

match build_main(args) {
  Ok(code) => { exit code }
  Err(failure) => {
    eprint f"zig-build: {failure.message}"
    exit 1
  }
}
