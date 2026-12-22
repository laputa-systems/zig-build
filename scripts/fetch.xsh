##! Fetch pinned source inputs and owned build tools into this checkout's cache.

use common
use fetch_lib
use locks
use targets

proc fetch_all() -> Result[Unit, Error] {
  let root = common.root()?
  let cache = fetch_lib.cache_directory(root)
  let target = targets.native_target()?
  let sources = locks.load_sources(root / "sources.lock.json")?
  let lock_path = root / "locks/tools.lock.json"
  let tool_names = fetch_lib.tool_names(lock_path)?
  for item in sources.inputs {
    if item.target == null or item.target == target.triple {
      let destination = fetch_lib.fetch_source(item, cache)?
      print f"{item.name}: {destination}"
    }
  }
  for name in tool_names {
    let directory = fetch_lib.install_tool(lock_path, name, cache / "tools", target.triple)?
    print f"{name}: {directory}"
  }
  Ok(())
}

match fetch_all() {
  Ok(_) => { exit 0 }
  Err(failure) => {
    eprint f"zig-build: {failure.message}"
    exit 1
  }
}
