##! Print the qualified lock's LLVM producer revision for CI.

use producer_pin_lib

proc pin() -> Result[Unit, Error] {
  let lock = producer_pin_lib.load_producer_revision(Path("qualified.lock.json"))?
  let output_name = env.get_or("GITHUB_OUTPUT", "")?
  if output_name == "" {
    return Err(producer_pin_lib.ProducerPinError.Failed("GITHUB_OUTPUT is required"))
  }
  let output = Path(output_name)
  let revision = lock ?? ""
  let line = f"producer={revision}\n"
  let existing = if output.exists()? { output.read_text()? } else { "" }
  output.write_atomic(existing + line)?
  if lock == null {
    print "::notice::qualified.lock.json pins no LLVM producer release yet; native build is skipped"
  }
  Ok(())
}

match pin() {
  Ok(_) => { exit 0 }
  Err(failure) => {
    eprint f"zig-build: {failure.message}"
    exit 1
  }
}
