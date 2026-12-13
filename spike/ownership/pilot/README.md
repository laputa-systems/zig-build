# R1–R3 pilot, inventory 1

The [version 19 comparison](v2.md) reuses this inventory and the verified
version 18 candidate replay. The [core replay](v3.md) adds private exports
for all 57 variants and a summary cost profile. The build instructions below describe the
original baseline.

[v1.json](v1.json) freezes an experimental opt-in check for a selected,
single-threaded consumer build. Only `accepted` permits the build. A rejection
must identify the rule and source spans. Unknown provenance or any other
unproven obligation blocks the build. Keep strict controls separate. There is
no preview claim for R4, R5 or R6. A new inventory version needs a case-by-case
comparison and an explanation of the changes.

## Inputs

Paths in the inventory are relative to `spike/ownership` at the candidate
revision. Both checker revisions have identical fixture, client and ownership
patch trees. Use each revision's entire `air/` and `contracts/*.json` together.
The Git trees bind modules beyond the historical receipt hash's file list.
[Composition](../compose.py) applies the ownership patch groups through 0070
over the pinned release. The installed overlay digest is the identity file's
`downstream.patches["9999-ownership.patch"]`.

The six source pairs select four object builds and eight executable builds.
Each matrix manifest binds source hashes, module names and both strip states.
Each receipt's `roots` names every selected instance in its export. The export
header binds the compilation inputs with `inputs_sha256`. The function records
give the instantiated closure by id, declaration, file, source digest and
binding where available. Follow the exact export SHA-256 for each build.
The import roots and complete source trees in the profile pin transitive inputs
even for files with no exported function. The compiler supplies std and builtin.
SQLite is a foreign boundary. These are no-emit compilations without an external
SQLite link or execution.

The wider pilot includes **all** rows of the pinned variants file. Each row
specifies source, digest, module mapping and entry. Keep the type, count and
call-order changes, including the local Pair of two u32 fields. At the BPOZ pin,
`libs/stdx/src/btree/map.zig` sets the default maximum to 31. The 40- and
1,000-key variants force multiple leaves. Their paired invalid control
`btree_free_invalid` uses one key. The archived eight clients alone cannot
establish multi-leaf behavior. The variants use [score.py](../score/score.py)
without corpus permissions. The matrix uses its original reviewed capabilities
and larger visit budget. Keep those results separate.

## Replay on a fresh executor

Use a clone containing both Git objects, Python 3.15 with `compression.zstd`
(tested with 3.15.1), jaq 3.2.0, tar and shasum. Run from the repository root
with `.work/` excluded. Use either private host's copy of the tar at the same
path. Keep all captures private. No compiler or consumer checkout is needed for
replay. The source host's scratch directory is disposable.

```sh
set -eu
export TMPDIR="$PWD/.work/tmp"
umask 077
mkdir -p "$TMPDIR"
p=spike/ownership/pilot
a="$HOME/.local/share/campaign-archives/zig-build/2026-12-05/capture-v18.tar"
printf '%s  %s\n' "$(jaq -r .matrix.sha256 "$p/v1.json")" "$a" | shasum -a 256 -c -
work=$(mktemp -d "$TMPDIR/pilot.XXXXXXXX")
tar -xf "$a" -C "$work"
bundle="$work/capture-v18"
for kind in clients fixtures; do
    printf '%s  %s\n' "$(jaq -r ".matrix.$kind.manifest_sha256" "$p/v1.json")" "$bundle/$kind/manifest.json" \
        "$(jaq -r ".matrix.$kind.receipt_sha256" "$p/v1.json")" "$bundle/$kind.jsonl" | shasum -a 256 -c -
    test "$(cat "$bundle/$kind.exit")" = 0
    test ! -s "$bundle/$kind.err"
done
for rev in recorded candidate; do
    commit=$(jaq -r ".checkers.$rev.revision" "$p/v1.json")
    mkdir "$work/$rev"
    git archive -o "$work/$rev.tar" "$commit" spike/ownership
    tar -xf "$work/$rev.tar" -C "$work/$rev"
    for kind in clients fixtures; do
        out="$work/$rev.$kind.jsonl"
        python3.15 -B "$work/$rev/spike/ownership/air/structured_corpus.py" "$kind" \
            --replay "$bundle/$kind" --jobs 1 --check > "$out"
        jaq -es --slurpfile profile "$p/v1.json" --slurpfile original "$bundle/$kind.jsonl" \
            --arg kind "$kind" --arg revision "$rev" -f "$p/compare.jaq" "$out"
    done
done
```

The existing runner verifies the source inventory, decompressed exports and
compiler identity. The comparison checks complete ordered inputs, root identities,
both mode verdicts and every root's verdict and full violation tuples, including
cleanup markers, and per-root unproven reasons. Exit 1 reports unexpected
diagnostic differences or a missing candidate correction. Preserve the
original and classify each change as a correction, regression or unresolved
difference against the source. A known wrong acceptance must still be fixed.
An input error blocks comparison. Trust changes are reported across builds.
Visits and trust counts use stripped rows per mode. Seconds sum checker process
times across both strip states and peak bytes are the largest worker observation.

## Reading the baseline

The recorded replay matches all 112 exports. The candidate preserves all
case verdicts. One root changes in both modes and strip states.
In [callback_context_invalid](../fixtures/escape/callback_context_invalid.zig#L8),
`set` stores its local's address into the caller's live context. The archived
checker rejected `set` but accepted `main`, which reads that dangling pointer.
Commit `766ff8b` corrects the missed escape. The candidate also rejects
`main` with R3 at 8:39, 8:61 and 8:61. The comparison requires that exact
transition on both pinned main instances and checks every other record unchanged.

In each strip state and mode the six valid paired builds are accepted and the
six invalid ones reject under R1. Three other fixtures remain unproven.
`arena/copy_deinit_unproven` lacks an arena origin.
`calls/runtime_pointer_unproven` reports an unresolved callee, an unsupported
structured operand and unsupported assembly. `disjoint/dynamic_index_unproven`
reports unsupported assembly. The candidate replaces three trusted B-tree
declarations with DebugAllocator.allocator, Alignment.fromByteUnits and
Allocator.VTable. Both checkers trust 23 distinct stripped client declarations
per mode, above the ceiling of 16.

The [governing checkpoint](https://github.com/laputa-systems/zig-build/blob/87935b51270e68f03a9768a58d918775002dcaa5/docs/roadmap.md#status)
records 5/10 development and 26/47 held-out variants accepted. The separate
scoreboard captures are absent from this bundle. The known default R1 block
scope miss and five strict R4 wrong acceptances remain open. Replaying the
two matrices supplies no new scoreboard result or preview qualification.

## Candidate selection

The capture checkout on threadripper was at `7107467`. The archived Python and
contract digests match that revision. Select `6e9eea3` for comparison because
it contains the integrated stack at `768c8fb` with the same exporter and
consumer inputs. Keep the older intern replay at `5c56979` separate. Its
revision check must remain intact.

| Other branch | Revision | Disposition |
| --- | --- | --- |
| spike/o7-export-v19 | `0c1b5d7cbab6c29ebc8f0479bf811552bcb79774` | Patches 0071 and 0072 add the compiler flag and borrow and lifetime facts. Requires a native v19 compiler and fresh captures. |
| spike/o7-loop-acceleration | `821ad081732c459607c4d74beb2ad0a1f8e9a27b` | Unverified loop transfer changes, outside the selected stack. |
| spike/o7-summaries | `df3bc3027b6a4ecb032d8cd80829017a1d5e1ecf` | Unverified exit handling and poison keys, outside the selected stack. |
| spike/o8-values | `9610a9107b6b0028dd306d974c58704e6c5739a7` | Unverified Zig contract effects. The recorded 625-root agreement applies only to the earlier in-scope comparison. |

For v19, use [the build entry](../build-entry.md) at the v19 revision on Lisa
with the whole repository mounted at its host path in the pinned offline
x86-64 Linux container (10 GiB, zero swap). Supply the profile's release and
LLVM producer, both verified SDK packages and manifests, locked Zig archive,
seed, musl headers and build tools. The Stage 1 recipe is
`python3.15 -B spike/ownership/build.py "$LLVM_RELEASE_DIR" --patched --stage1-only --maxrss 9663676416`.
It requires a separate build allocation. Use the printed Stage 1 executable
for [both live matrices](../README.md#capture-and-replay-the-matrices) in new
directories with the 4 GiB process cap. Keep the v18 archive immutable.
