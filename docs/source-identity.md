# Zig source identity

`sources.lock.json` pins the official Zig 0.17.1 source archive by size and SHA-256. Zig publishes both values in its [download index](https://ziglang.org/download/index.json).

The lock records the annotated [Codeberg tag](https://codeberg.org/ziglang/zig/src/tag/0.17.1) object and the commit to which the tag peels. Compare both IDs with `git ls-remote https://codeberg.org/ziglang/zig.git refs/tags/0.17.1 'refs/tags/0.17.1^{}'`.

The release tree matches the [tag's commit archive](https://codeberg.org/ziglang/zig/archive/be248cc1fdc3cc654f9ec8ba68514bcb93b204fe.tar.gz) with two packaging differences. The release omits the repository metadata and CI entries `.forgejo`, `.gitattributes`, `.gitignore`, `.mailmap`, and `ci`. In `bootstrap.c`, the release sets the bootstrap version to `0.17.1` in place of `0.17.1-bootstrap`.

Keep the upstream `LICENSE` and the notices in the shipped resource tree with the distribution. The compiler, bundled runtime sources, and qualification tests all come from the pinned source archive.

The license directory contains verbatim notices from the LLVM producer's pinned LLVM 23.1.5, musl 1.2.6, and zlib 1.3.2 source archives. The build copies them into the installation's `share/licenses` directory for the components linked into the compiler.
