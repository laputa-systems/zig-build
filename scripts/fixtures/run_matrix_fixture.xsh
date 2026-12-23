use qualify

let compiler = Path(args[0])
let work = Path(args[1])
match qualify.run_matrix(compiler: compiler, source: work, args: [], work: work / "matrix") {
  Ok(measurement) => {
    let mode = match fs.stat(work / "compiled-fixture") {
      Ok(info) => info.mode.bit_and(0o777)
      Err(_) => -1
    }
    let tests_passed = measurement.summary.get("tests_passed") ?? 0
    print f"{measurement.exit_code} {mode} {tests_passed}"
  }
  Err(failure) => {
    eprint f"zig-build: {failure.message}"
    exit 1
  }
}
