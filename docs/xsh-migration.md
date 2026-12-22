# XSH migration record

The Python scripts at base revision `b76d529fb1b37ec94e719cb172d54100a262bfff` and the XSH scripts were run with the same fixtures, working directory, environment and cache roots, and their exit statuses, stdout, stderr and written bytes were compared. The base revision was extracted with `git archive`; the XSH side used the pinned `bootstrap/buildlib-tasks` runtime and Buildlib module archive, and the Python side used the repository's pinned `bootstrap/buildlib-run` and buildlib wheel. The one-off differential runner lived under `.work/tmp` and is not part of the repository.

All 20 differential cases passed:

- `producer_pin`: valid revision, empty revision, invalid revision and missing revision, checking stdout, stderr, exit status and the appended `GITHUB_OUTPUT` bytes.
- `producer_recipe`: accepted recipe and the two-FROM, other-repository and no-install refusals, checking output and the rewritten Dockerfile bytes.
- `prepare`: accepted archive with a synthetic patch series (checking the prepared tree), and an empty patch series refusal.
- `package`: the small synthetic stage 2 build directory, comparing the archive, manifest and `SHA256SUMS` bytes.
- `verify`: the same synthetic package, comparing output after normalising only the random temporary directory name.
- `repro`: two independent copies of the same synthetic build directory, comparing the reported result.
- `release-check`: accepted three-target fixture and one corrupted asset, comparing output and the presence and bytes of `SHA256SUMS`.
- `fetch`: warm cache with no server request, a wrong digest served over a local HTTPS server, and a response larger than the pinned size, comparing the diagnostics and the absent cache file.
- Process cancellation: `SIGINT` and `SIGTERM` delivered to a controller running an owned child, comparing the signal exit status, the interruption message and that the child was gone.

`make lint` (all `.xsh` files checked with `xsht check`, ShellCheck on the shell fixtures) and `make test` (the native `xsht` suite, which ports every case from the removed `scripts/test_inputs.py`) pass on the pinned runtime.
