##! Validate qualified release assets and write their checksums.

use release_lib

if args.len() != 2 {
  eprint "zig-build: usage: release.xsh DIST QUALIFIED_LOCK"
  exit 1
}

match release_lib.assemble(Path(args[0]), Path(args[1])) {
  Ok(_) => { exit 0 }
  Err(failure) => {
    eprint f"zig-build: {failure.message}"
    exit 1
  }
}
