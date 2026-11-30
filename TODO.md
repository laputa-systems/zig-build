Prefix: ZIG
Next: 3

# Open work
### ZIG-1 · P3 · Define numeric build-time and binary-size gates for the distributed Zig

- **Area:** Performance
- **Where:** docs/roadmap.md (D17); docs/evidence.md
- **Problem:** The build-repo contract defines no numeric performance gates, so the campaign can only measure and log build time, binary size and startup rather than gate on them. A later regression in compile time or artifact size has no threshold to fail against, and each future change must re-derive a baseline.
- **Recommendation:** After the first verified prerelease, record median build time and binary size per target in docs/evidence.md and add explicit thresholds to the root Makefile.
- **Fix with:** make-it-fast
- **Effort:** S

