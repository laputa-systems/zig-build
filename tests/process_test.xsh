##! Process cancellation and child umask behavior.

proc run_cancellation_case(
  ctx: TestContext,
  label: Str,
  signal: Str,
  signal_number: Int,
  shell_code: Int,
) -> Result[Unit, Error] {
  let root = fs.cwd()?.resolve()?
  let dir = test.temp_dir(ctx, name: label)?
  let marker = dir / "interrupted"
  let out = dir / "controller.out"
  let err = dir / "controller.err"
  let plan = process.command_argv("/bin/sh", [
    "sh", "bootstrap/buildlib-tasks", "scripts/fixtures/cancel_controller.xsh", marker.display(),
  ], cwd: root, stdout: out, stderr: err)
  let controller = spawn plan ?
  defer { let _ = controller.cancel(signal: "KILL", kill_after: 0ms) }
  var tries = 0
  var started = false
  while tries < 500 and !started {
    if (out.exists() ?? false) and "\n" in (out.read_text() ?? "") {
      started = true
    } else {
      time.sleep(10ms)?
      tries += 1
    }
  }
  assert started, "the cancellation fixture did not start"
  let line = out.read_text()?.lines()[0]
  let child_pid = line.parse_int() ?? 0
  assert child_pid > 0, line
  process.kill(controller.pid, signal: signal)?
  let status = wait controller ?
  assert status.signaled(), f"the build did not terminate by signal: {status.shell_code()?}"
  assert status.signal_number()? == signal_number
  assert status.shell_code()? == shell_code
  let diagnostic = err.read_text()?
  assert "zig-build: interrupted. Retry to start a fresh run with the pinned inputs." in diagnostic, diagnostic
  match process.stats(child_pid) {
    Ok(_) => test.fail("the cancelled build left an unreaped child process")
    Err(_) => {}
  }
  Ok(())
}

test cancellation_propagates_sigint { |ctx|
  run_cancellation_case(ctx, "sigint", "INT", 2, 130)?
}

test cancellation_propagates_sigterm { |ctx|
  run_cancellation_case(ctx, "sigterm", "TERM", 15, 143)?
}

test functional_matrix_sets_child_umask_and_reads_its_summary { |ctx|
  let root = fs.cwd()?.resolve()?
  let work = test.temp_dir(ctx, name: "umask")?
  let compiler = work / "matrix-compiler"
  compiler.write("#!/bin/sh\nmkdir compiled-fixture\necho 'Build Summary: 3/4 steps succeeded (1 skipped); 5/6 tests passed (1 skipped)' >&2\n")
  compiler.chmod(0o700)?
  let out = work / "out.txt"
  let err = work / "err.txt"
  let script = "umask 077; exec sh bootstrap/buildlib-tasks scripts/fixtures/run_matrix_fixture.xsh \"$1\" \"$2\""
  let plan = process.command_argv(
    "/bin/sh", ["sh", "-c", script, "sh", compiler.display(), work.display()],
    cwd: root, stdout: out, stderr: err,
  )
  let status = process.run(plan)?
  assert status.ok, err.read_text() ?? ""
  let fields = out.read_text()?.trim().split(separator: " ")
  assert fields.len() == 3, out.read_text()?
  assert (fields[0].parse_int() ?? 1) == 0, out.read_text()?
  assert (fields[1].parse_int() ?? 0) == 0o755, out.read_text()?
  assert (fields[2].parse_int() ?? 0) == 5, out.read_text()?
}
