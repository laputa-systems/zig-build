##! Package, verify and compare the native Zig build.

use build_lib
use common
use package_lib
use process_lib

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
  print "Usage: package.xsh OPERATION BUILD_DIR ARGUMENT"
  print "Ctrl-C cancels an active child process or stops after the current file operation."
  print "A second Ctrl-C forces exit. The shell reports 130 after Ctrl-C and 143 after SIGTERM."
}

proc package_main(argv: List[Str]) -> Result[Int, Error] {
  if argv.len() != 3 {
    let message = if argv.len() < 3 {
      f"not enough values to unpack (expected 3, got {argv.len()})"
    } else {
      "too many values to unpack (expected 3)"
    }
    return Err(package_lib.PackageFailure.Failed(message))
  }
  let command = argv[0]
  let directory = argv[1]
  let argument = argv[2]
  if directory == "" {
    return Err(package_lib.PackageFailure.Failed("set BUILD_DIR to the build directory printed by make build"))
  }
  let build = Path(directory).resolve()?
  match command {
    "package" => package_lib.package(build, common.resolve_loose(Path(argument))?)?
    "verify" => package_lib.verify(build, Path(argument).resolve()?, false, null)?
    "qualify-extracted" => package_lib.verify(build, Path(argument).resolve()?, true, null)?
    "qualify" => {
      let debugger = env.get_or("QUALIFY_DEBUGGER", "")?
      if debugger == "" or !debugger.starts_with("/")
         or !(fs.access(Path(debugger), execute: true) ?? false) {
        return Err(package_lib.PackageFailure.Failed(
          "set DEBUGGER to the absolute path of the native debugger"))
      }
      let native = build_lib.native_build_target()?.zig
      if env.get_or("QUALIFY_TARGET", "")? != native {
        return Err(package_lib.PackageFailure.Failed(
          f"the native qualification path on this host requires TARGET={native}"))
      }
      package_lib.verify(build, Path(argument).resolve()?, false, Path(debugger))?
    }
    "repro" => {
      if argument == "" {
        return Err(package_lib.PackageFailure.Failed("set REPRO_BUILD_DIR to a second independent build"))
      }
      package_lib.repro(build, Path(argument).resolve()?)?
    }
    "clean" => package_lib.clean(build)?
    else => {
      return Err(package_lib.PackageFailure.Failed(f"unknown operation {command}"))
    }
  }
  Ok(0)
}

if args == ["--help"] {
  print_usage()
  exit 0
}

match package_main(args) {
  Ok(code) => { exit code }
  Err(failure) => {
    eprint f"zig-build: {failure.message}"
    exit 1
  }
}
