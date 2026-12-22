# zig-build

Custom Zig 0.17.1 toolchain built against the owned `laputa-systems/llvm-prebuilt-musl` LLVM/Clang/LLD implementation.

The build, package, qualification and release scripts are XSH. Both the scripts and the tests run on the pinned XSH runtime and Buildlib modules, without Python.

Run `make lint` and `make test` for the static checks and offline tests; `make fetch`, `make build`, `make package`, `make verify`, `make repro`, `make qualify` and `make release-check` implement the release path. The [bootstrap guide](docs/bootstrap.md) describes the inputs and the pinned XSH bootstrap, [packaging](docs/packaging.md) the archive and reproducibility gates, [qualification](docs/qualification.md) the native matrix, [release](docs/release.md) the qualification lock and prerelease procedure, [provenance](docs/provenance.md) the compiler identity, and [evidence](docs/evidence.md) the qualification results.

See [AGENTS.md](AGENTS.md) for the repository conventions, [the XSH migration record](docs/xsh-migration.md) for the parity run, and [docs/roadmap.md](docs/roadmap.md) for the plan and resume point.
