##! Fetch pinned source inputs and owned build tools into this checkout's cache.

use common
use locks
use targets
use tool_cache
use tool_install

# XSH #136 rejects the imported downloader when passed directly as a callback.
proc fetch_release(url: Str, size: Int, dest: Path) -> Result[Unit, Error] {
  tool_install.fetch_release(url, size, dest)
}

## The input cache directory under the repository scratch tree.
export proc cache_directory(root: Path) -> Path {
  common.work(root) / "inputs"
}

## Fetch one pinned source input into the download cache and return its path.
export proc fetch_source(item: locks.Input, cache: Path) -> Result[Path, Error] {
  locks.fetch_input(item, cache / "downloads" / item.sha256)
}

## Install one locked tool into the tool cache and return its program directory.
export proc install_tool(lock: Path, name: Str, cache: Path, triple: Str) -> Result[Path, Error] {
  tool_install.install(lock, name, cache, triple, fetch_release)
}

## Fetch one pinned source input using this checkout's cache.
export proc fetch_pinned(item: locks.Input) -> Result[Path, Error] {
  let root = common.root()?
  fetch_source(item, cache_directory(root))
}

## Install one locked tool using this checkout's lock and cache.
export proc install_locked(name: Str, triple: Str) -> Result[Path, Error] {
  let root = common.root()?
  install_tool(root / "locks/tools.lock.json", name, cache_directory(root) / "tools", triple)
}

## The tool names recorded in a tools lock, in sorted key order.
export proc tool_names(lock: Path) -> Result[List[Str], Error] {
  let entries = tool_cache.validated_entries(lock)?
  Ok(entries.keys())
}
