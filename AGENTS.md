# zig-build

Custom Zig 0.17.1 toolchain built against the owned `laputa-systems/llvm-prebuilt-musl` LLVM/Clang/LLD implementation.

The roadmap, [docs/roadmap.md](docs/roadmap.md), holds all current and future work; its **Status** is the resume point. "Resume the roadmap" means continue from Status. Read it before editing this repository.

See [evidence](docs/evidence.md) for qualification results.
See [Zig source identity](docs/source-identity.md) for the upstream tag and release archive.
See [Linux x86-64 bootstrap](docs/bootstrap.md) for the SDK and compiler build commands.
See [compiler provenance](docs/provenance.md) for the installed identity and cache namespace.
See [packaging](docs/packaging.md) for archive creation, verification, and reproducibility.
See [qualification](docs/qualification.md) for native matrix and oracle checks.
See [release](docs/release.md) for the qualification lock and prerelease procedure.

The backlog, [work/tickets](work/tickets), holds deferred items. File and close them with [usr intake](https://github.com/joshuarli/usr/blob/main/tools/work/README.md#ticket-intake), not by hand.
