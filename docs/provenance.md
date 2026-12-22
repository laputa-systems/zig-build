# Compiler provenance

`zig version` prints `0.17.1`. `zig env` prints ZON and includes the compiler's `build_id` and the absolute `provenance` path. The compiler derives that path from its executable so it follows a relocated installation.

The provenance file is `share/zig-build/identity.json` relative to the install prefix. Schema 1 contains the following fields.

| Field | Meaning |
| --- | --- |
| `schema_version` | Integer `1` |
| `build_id` | Lowercase SHA-256 identifying the build inputs |
| `compiler_sha256` | Digest of the installed `bin/zig` |
| `upstream` | Zig version, tag, tag object, peeled commit, and source archive digest |
| `downstream` | zig-build commit, source lock digest, dirty-state flag, and ordered patch digests |
| `llvm` | Producer repository and revision, source lock digest, archive names, sizes, and digests. Local producer builds have a null release tag |
| `host` | Host OS, machine, and fleet target |
| `build` | Bootstrap stage, builder digest, musl headers digest, flags, and digests of the build executables (`cmake`, `ninja`, `xsh`, `clang`, `lld`, `llvm_config`) |

The build ID includes content digests and excludes local executable paths. The compiler adds the ID to its compilation and intermediate representation cache keys. Default local caches, global caches, and build-runner caches have build-ID subdirectories. An explicit local compiler `--cache-dir` keeps the caller's path. The incremental compiler protocol reports an artifact digest, and its clients resolve that digest inside the path they supplied.
