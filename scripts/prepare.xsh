##! Extract a source archive and apply this repository's patch series.

use common
use process_lib
use safe_extract

## The archive does not have the expected source layout.
export error PrepareError = Failed

## Extract `archive` into `directory` and return its one top-level directory.
export proc unpack(archive: Path, directory: Path) -> Result[Path, Error] {
  directory.mkdir()?
  safe_extract.extract(archive, directory)?
  let entries = fs.children(directory)? |> collect()
  if entries.len() != 1 or entries[0].kind != "dir" {
    return Err(PrepareError.Failed(f"{archive}: expected one top-level directory"))
  }
  Ok(entries[0].path)
}

## Extract the pinned Zig source archive and apply the committed patch series in order.
export proc prepare_source(archive: Path, directory: Path) -> Result[Path, Error] {
  let source = unpack(archive, directory)?
  let root = common.root()?
  let patch_dir = root / "patches"
  var patches: List[Path] = []
  if patch_dir.exists()? {
    patches = fs.children(patch_dir)?
      |> where .name.ends_with(".patch")
      |> sort-by .name
      |> map .path
      |> collect()
  }
  if patches.len() == 0 {
    return Err(PrepareError.Failed("the Zig source patch series is empty"))
  }
  for patch in patches {
    process_lib.run_checked(["patch", "--batch", "--forward", "--fuzz=0", "-p1"], cwd: source, stdin: patch)?
  }
  Ok(source)
}
