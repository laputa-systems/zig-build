##! Owned child processes, interrupts and Python-compatible command errors.

use targets

## A command or host operation failed with a message.
export error ProcessFailure = Failed

## The command an entry script prints when it is interrupted.
export const INTERRUPTED = "zig-build: interrupted. Retry to start a fresh run with the pinned inputs."

## The exit status a process status reports as Python's Popen.returncode does.
export proc status_code(status: Status) -> Result[Int, Error] {
  return Ok(0 - status.signal_number()?) when status.signaled()
  Ok(status.exit_code()?)
}

## The Python repr of a command list, with paths as PosixPath.
export proc command_repr(command: List[Any]) -> Str {
  var parts: List[Str] = []
  for item in command {
    match item {
      path is Path => { parts += [f"PosixPath({targets.quoted(path.display())})"] }
      text is Str => { parts += [targets.quoted(text)] }
      else => { parts += [targets.quoted(json.encode(item) ?? "?")] }
    }
  }
  "[" + parts.join(separator: ", ") + "]"
}

proc signal_name(number: Int) -> Str {
  let found = process.signal(f"{number}")
  match found {
    Ok(named) => if named.name.starts_with("SIG") { named.name } else { f"SIG{named.name}" }
    Err(_) => f"{number}"
  }
}

## The Python subprocess.CalledProcessError text for a command and return code.
export proc called_process_error(command: List[Any], code: Int) -> Error {
  let shown = command_repr(command)
  if code < 0 {
    let number = 0 - code
    return ProcessFailure.Failed(f"Command '{shown}' died with <Signals.{signal_name(number)}: {number}>.")
  }
  ProcessFailure.Failed(f"Command '{shown}' returned non-zero exit status {code}.")
}

proc command_strings(command: List[Any]) -> List[Str] {
  [match item {
    path is Path => path.display()
    text is Str => text
    else => json.encode(item) ?? "?"
  } for item in command]
}

## Read every environment variable into a raw-byte map.
export proc current_environment() [env, error] -> Result[Map[Bytes], Error] {
  var kept: Map[Bytes] = {}
  for entry in env.entries()? {
    kept = kept.set(entry.name.utf8()?, entry.value)
  }
  Ok(kept)
}

## Add or replace a UTF-8 variable in a raw-byte environment map.
export pure environment_set(environment: Map[Bytes], name: Str, value: Str) -> Map[Bytes] {
  environment.set(name, bytes.from_text(value))
}

proc octal(value: Int) -> Str {
  var digits = ""
  var rest = value
  if rest == 0 { return "0" }
  while rest > 0 {
    digits = f"{rest % 8}{digits}"
    rest = rest / 8
  }
  digits
}

proc build_command(command: List[Any], cwd: Path, environment: Map[Bytes], log: Path?, umask: Int?) -> Command {
  let words = command_strings(command)
  let target = words[0]
  let rest = words[1..]
  let plan = if let out = log {
    process.command_argv(target, [target, @rest], cwd:, env: environment, env_clear: true,
                         stdout: out, stderr: out, new_session: true)
  } else {
    process.command_argv(target, [target, @rest], cwd:, env: environment, env_clear: true, new_session: true)
  }
  if let mask = umask {
    let script = f"umask {octal(mask)}; exec \"$@\""
    let argv = ["sh", "-c", script, "zig-build", target, @rest]
    process.command_argv("/bin/sh", argv, cwd:, env: environment, env_clear: true, new_session: true)
  } else {
    plan
  }
}

proc wait_completion(child: ProcessHandle) -> Result[Status, Error] {
  loop {
    let done = process.wait_timeout([child], 200ms)?
    if let completed = done {
      return Ok(completed.status)
    }
  }
  Err(ProcessFailure.Failed("process wait ended unexpectedly"))
}

## Run one owned command to completion, returning Python's return code.
export proc run_owned(
  command: List[Any],
  cwd: Path? = null,
  env: Map[Bytes]? = null,
  log: Path? = null,
  check: Bool = true,
  umask: Int? = null,
) -> Result[Int, Error] {
  let working = cwd ?? Path(".")
  let environment = env ?? current_environment()?
  let plan = build_command(command, working, environment, log, umask)
  let child = spawn plan ?
  let status = wait_completion(child)?
  let code = status_code(status)?
  if check and code != 0 {
    return Err(called_process_error(command, code))
  }
  Ok(code)
}

## Run a command and capture its stdout as bytes, leaving stderr inherited.
export proc check_output_bytes(
  command: List[Any],
  cwd: Path? = null,
  env: Map[Bytes]? = null,
) -> Result[Bytes, Error] {
  let working = cwd ?? Path(".")
  let environment = env ?? current_environment()?
  let output = fs.tempfile()?
  let output_path = output.root.host_path()? / output.path
  let words = command_strings(command)
  let plan = process.command_argv(words[0], words, cwd: working, env: environment, env_clear: true,
                                  stdout: output_path, new_session: true)
  let child = spawn plan ?
  let status = wait_completion(child)?
  let code = status_code(status)?
  if code != 0 {
    return Err(called_process_error(command, code))
  }
  Ok(output_path.read_bytes()?)
}

## Run a command and capture its stdout as UTF-8 text, leaving stderr inherited.
export proc check_output_text(
  command: List[Any],
  cwd: Path? = null,
  env: Map[Bytes]? = null,
) -> Result[Str, Error] {
  Ok(check_output_bytes(command, cwd:, env:)?.utf8()?)
}

## Run a command with stdout discarded and stderr inherited.
export proc check_quiet(
  command: List[Any],
  cwd: Path? = null,
  env: Map[Bytes]? = null,
) -> Result[Unit, Error] {
  let working = cwd ?? Path(".")
  let environment = env ?? current_environment()?
  let words = command_strings(command)
  let plan = process.command_argv(words[0], words, cwd: working, env: environment, env_clear: true,
                                  stdout: p"/dev/null", new_session: true)
  let child = spawn plan ?
  let status = wait_completion(child)?
  let code = status_code(status)?
  if code != 0 {
    return Err(called_process_error(command, code))
  }
  Ok(())
}

## Run a command with inherited stdio, optional stdin file, and check its status.
export proc run_checked(
  command: List[Any],
  cwd: Path? = null,
  env: Map[Bytes]? = null,
  stdin: Path? = null,
) -> Result[Unit, Error] {
  let working = cwd ?? Path(".")
  let environment = env ?? current_environment()?
  let words = command_strings(command)
  let plan = if let source = stdin {
    process.command_argv(words[0], words, cwd: working, env: environment, env_clear: true, stdin: source,
                         new_session: true)
  } else {
    process.command_argv(words[0], words, cwd: working, env: environment, env_clear: true, new_session: true)
  }
  let child = spawn plan ?
  let status = wait_completion(child)?
  let code = status_code(status)?
  if code != 0 {
    return Err(called_process_error(command, code))
  }
  Ok(())
}

## Record a handled signal for the deferred re-raise; a repeat kills this process at once.
export proc record_signal(marker: Path, signal: Str) [fs, process, error] -> Result[Unit, Error] {
  if marker.exists()? {
    process.set_signal_action(signal, "default")?
    unix.exec(process.command_argv("kill", ["kill", "-s", signal, f"{process.current_pid()?}"]))
  }
  marker.write(signal)?
  Ok(())
}

## Print the interruption note and end this process by the recorded signal.
export proc reraise(marker: Path) [fs, process, error] -> Result[Unit, Error] {
  if !(marker.exists() ?? false) {
    return Ok()
  }
  let signal = marker.read_text()?
  marker.remove()?
  eprint $INTERRUPTED
  process.set_signal_action(signal, "default")?
  unix.exec(process.command_argv("kill", ["kill", "-s", signal, f"{process.current_pid()?}"]))
}
