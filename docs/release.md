# Cut a Zig prerelease

1. Choose a clean source revision on the default branch. Build and qualify all three native archives at that revision, including the reproducibility and extracted-archive checks in the roadmap. Retain each qualified archive's SHA-256 and size and the LLVM producer revision used by all three builds.
2. In a later commit, set `source_revision` and `producer_revision` in `qualified.lock.json` to the full 40-character revisions. Add one `archives` entry per target with `target`, `archive`, `sha256`, and `size` from the qualified archive. Commit the lock on the default branch after the source revision.
3. Run the build workflow for the lock commit and wait for it to succeed. Dispatch the release workflow from the default branch at that commit after all three platforms pass qualification.
4. Inspect the prerelease `release-<source_revision>` and its `SHA256SUMS`. The tag points to the qualified source revision, while the workflow reads the lock and requires green CI at the later dispatch commit.

The workflow refuses an empty or incomplete lock, an invalid revision, or a source revision that is not an ancestor of the dispatch commit. It downloads the LLVM producer release for the locked producer revision and verifies the downloaded archives and manifests against its `SHA256SUMS`. Each native job rebuilds and smokes its archive. Release assembly refuses missing, extra, or symlinked assets, a dirty or differently identified manifest, and an archive with a digest or size different from the lock. An existing release tag blocks publication.

To check an assembled fixture or download locally, place exactly the three archives and their manifests in one directory. Run `make release-check DIST=/path/to/assets QUALIFIED_LOCK=/path/to/qualified.lock.json`. A successful check writes the consolidated `SHA256SUMS` into that directory.
