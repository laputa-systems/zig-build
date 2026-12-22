##! Move a producer recipe onto the stuff Alpine repository.

use producer_recipe_lib

if args.len() != 1 {
  eprint "usage: producer_recipe.xsh DOCKERFILE"
  exit 2
}

let path = Path(args[0])
match path.read_text() {
  Ok(text) => {
    match producer_recipe_lib.serve_from_alpine_repository(text) {
      Ok(rewritten) => {
        match path.write(rewritten) {
          Ok(_) => { exit 0 }
          Err(failure) => {
            eprint f"zig-build: {failure.message}"
            exit 1
          }
        }
      }
      Err(failure) => {
        eprint f"zig-build: {failure.message}"
        exit 1
      }
    }
  }
  Err(failure) => {
    eprint f"zig-build: {failure.message}"
    exit 1
  }
}
