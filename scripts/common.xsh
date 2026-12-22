##! Shared paths and small helpers for this repository's scripts.

## The repository root, resolved from the entry script or the current directory.
export proc root() [fs, process, error] -> Result[Path, Error] {
  match process.script_path() {
    Ok(script) => Ok(script.resolve()?.parent().parent())
    Err(_) => fs.cwd()
  }
}

## The repository scratch directory.
export pure work(root: Path) -> Path {
  root / ".work/tmp"
}

## Resolve a path as Python's Path.resolve(strict=False) does: symlinks where they exist.
export proc resolve_loose(input: Path) [fs, error] -> Result[Path, Error] {
  if let Ok(found) = input.resolve() {
    return Ok(found)
  }
  let absolute = path.absolute(input)?
  var pending: List[Str] = []
  var current = absolute
  while true {
    if let Ok(resolved) = current.resolve() {
      var result = resolved
      var index = pending.len()
      while index > 0 {
        index -= 1
        let part = pending[index]
        if part == ".." {
          result = result.parent()
        } else if part != "." and part != "" {
          result = result / part
        }
      }
      return Ok(result)
    }
    let parent = current.parent()
    if parent == current {
      return Ok(absolute)
    }
    pending += [current.name()]
    current = parent
  }
  Ok(absolute)
}

## Make a fresh scratch directory named after Python's tempfile.mkdtemp(prefix, dir).
export proc mkdtemp(prefix: Str, dir: Path) [fs, env, error] -> Result[Path, Error] {
  var attempt = 0
  while attempt < 100 {
    let nonce = hash.sha256(random.bytes(16)?).hex()[0..12]
    let candidate = dir / f"{prefix}{nonce}"
    match candidate.mkdir() {
      Ok(_) => { return Ok(candidate) }
      Err(failure) if failure.errno == 17 => {}
      Err(failure) => { return Err(failure) }
    }
    attempt += 1
  }
  Err(error.failure("could not create a temporary directory"))
}
