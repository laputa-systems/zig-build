##! Run and compare the native Zig functional test matrix.

use build_lib
use common
use fetch_lib
use hashing
use image_bytes
use jsonutil
use locks
use prepare
use process_lib

const RETAINED_ARCHITECTURES = ["x86", "aarch64", "bpf", "wasm"]
const EXCLUDED_LINUX = ["darwin", "freebsd", "netbsd", "openbsd", "spirv", "windows"]
const EXCLUDED_MACOS = ["freebsd", "linux", "netbsd", "openbsd", "spirv", "windows"]
const DEBUGGER_LINUX = "gdb"
const DEBUGGER_MACOS = "lldb"

const SUMMARY_PATTERN = rx"^Build Summary: ([0-9]+)/([0-9]+) steps succeeded.*; ([0-9]+)/([0-9]+) tests passed"
const STEP_PATTERN = rx"^([ |]*)\+- (.*)$"
const STEP_STATUS_PATTERN = rx" (success|failure|skipped|transitive skip|transitive failure|cached|\(reused\)|[0-9]+ (?:pass|fail|skip|crash|leak|timeout)\b.*?)(?: [0-9]+(?:\.[0-9]+)?(?:ns|us|µs|ms|s|m|h))?(?: MaxRSS:\S+)?$"
const FAILED_STATUS_PATTERN = rx"^failure$|\b[1-9][0-9]* (?:fail|crash|leak|timeout)\b"
const FAILED_TEST_PATTERN = rx"^error: '(.+)' failed:$"
const NOT_A_ROOT = ["error:", "warning:", "info:", "note:", "Build Summary:"]

## One lane of the native functional matrix.
export type MatrixRun = {
  exit_code: Int,
  summary: Map[Int],
  failed_steps: List[Str],
  compiler_sha256: Str,
  started_at: Str,
  finished_at: Str,
}

type PathEntry = {depth: Int, name: Str}

## The UTC timestamp format the matrix receipts use.
export proc utc_now() -> Result[Str, Error] {
  time.format_ms(time.now(), "%Y-%m-%dT%H:%M:%SZ", utc: true)
}

pure hex_bytes(hex: Str) -> Result[Bytes, Error] {
  let digits = "0123456789abcdef"
  var values: List[Int] = []
  var index = 0
  while index < hex.byte_len() {
    let high = digits.find(hex.byte_slice(index, length: 1)) ?? 0
    let low = digits.find(hex.byte_slice(index + 1, length: 1)) ?? 0
    values += [high * 16 + low]
    index += 2
  }
  bytes.from_ints(values)
}

## The content digest of a source tree, following qualify.py's format.
export proc tree_digest(source: Path) -> Result[Str, Error] {
  let entries = fs.walk(source, gitignore: false, hidden: true)? |> collect()
  let ordered = entries |> sort-by { |entry| entry.path.relative_to(source).display() } |> collect()
  var chunks: List[Bytes] = []
  for entry in ordered {
    let relative = entry.path.relative_to(source).bytes()
    if entry.kind == "symlink" {
      chunks += [bytes.concat([
        relative, bytes.from_text("\u{0}link\u{0}"), entry.path.readlink()?.bytes(), bytes.from_text("\u{0}"),
      ])]
    } else if entry.kind == "file" {
      let digest = hash.digest_file(entry.path, "sha256")?
      chunks += [bytes.concat([relative, bytes.from_text("\u{0}file\u{0}"), hex_bytes(digest.hex())?])]
    }
  }
  Ok(hash.sha256(bytes.concat(chunks)?).hex())
}

pure starts_whitespace(line: Str) -> Bool {
  for prefix in [" ", "\t", "\n", "\r", "\u{b}", "\u{c}"] {
    return true when line.starts_with(prefix)
  }
  false
}

pure starts_not_a_root(line: Str) -> Bool {
  for prefix in NOT_A_ROOT {
    return true when line.starts_with(prefix)
  }
  false
}

## Return each failing step and test as its path through the build step tree.
export proc failed_steps(log: Path) -> Result[List[Str], Error] {
  let text = image_bytes.decode_lossy(log.read_bytes()?)?
  var failures: Set[Str] = set.empty()
  var path: List[PathEntry] = []
  for line in text.lines() {
    var node = ""
    var depth = 0
    let step = STEP_PATTERN.captures(line)
    if step.len() >= 3 {
      depth = step[1].byte_len()
      node = step[2]
    } else if line != "" and !starts_whitespace(line) and !starts_not_a_root(line) {
      depth = -1
      node = line
    } else {
      let failed_test = FAILED_TEST_PATTERN.captures(line)
      if failed_test.len() >= 2 and path.len() > 0 {
        var names = [entry.name for entry in path]
        names += [failed_test[1]]
        failures = failures.add(names.join(separator: " > "))
      }
      continue
    }
    let status_match = STEP_STATUS_PATTERN.find(node)
    var name = node
    var failed = false
    if status_match.len() > 0 {
      let found = status_match[0]
      name = node.byte_slice(0, length: found.start)
      let captured = STEP_STATUS_PATTERN.captures(found.text)
      if captured.len() >= 2 and FAILED_STATUS_PATTERN.find(captured[1]).len() > 0 {
        failed = true
      }
    }
    path = [entry for entry in path if entry.depth < depth]
    path += [PathEntry(depth:, name:)]
    if failed {
      failures = failures.add([entry.name for entry in path].join(separator: " > "))
    }
  }
  Ok(failures.to_list() |> sort |> collect())
}

## The operating system name of a Zig target triple.
export proc native_os(zig_target: Str) -> Str {
  zig_target.split(separator: "-")[1]
}

## The functional matrix arguments for one host OS.
export proc native_matrix_args(version: Str, debugger: Path, host_os: Str) -> List[Str] {
  let debugger_option = if host_os == "linux" { DEBUGGER_LINUX } else { DEBUGGER_MACOS }
  let filters = [f"-Dtest-target-filter={arch}" for arch in RETAINED_ARCHITECTURES]
  let excluded = if host_os == "linux" { EXCLUDED_LINUX } else { EXCLUDED_MACOS }
  let skips = [f"-Dskip-{platform}=true" for platform in excluded]
  [
    "-j2", "-Denable-llvm=true", f"-Dversion-string={version}",
    f"-D{debugger_option}={debugger.display()}",
    @filters,
    @skips,
  ]
}

proc summary_map(matches: List[Str]) -> Result[Map[Int], Error] {
  let steps_passed = matches[1].parse_int() ?? 0
  let steps_total = matches[2].parse_int() ?? 0
  let tests_passed = matches[3].parse_int() ?? 0
  let tests_total = matches[4].parse_int() ?? 0
  var summary: Map[Int] = {}
  summary = summary.set("steps_passed", steps_passed)
  summary = summary.set("steps_total", steps_total)
  summary = summary.set("tests_passed", tests_passed)
  summary = summary.set("tests_total", tests_total)
  Ok(summary)
}

## Run one compiler through the upstream functional test matrix.
export proc run_matrix(
  compiler: Path,
  source: Path,
  args: List[Str],
  work: Path,
) -> Result[MatrixRun, Error] {
  work.mkdir()?
  var environment = build_lib.build_environment()?
  environment = process_lib.environment_set(
    environment, "ZIG_GLOBAL_CACHE_DIR", (work / "global-cache").display())
  let log = work / "matrix.log"
  log.write("")
  let started_at = utc_now()?
  let command: List[Any] = [
    compiler, "build", f"--zig-lib={source / "lib"}", "test-functional",
    "--cache-dir", work / "local-cache", "--color", "off", "--summary", "all",
    @args,
  ]
  let exit_code = process_lib.run_owned(
    command, cwd: source, env: environment, log: log, check: false, umask: 0o022)?
  var summary: Map[Int] = {}
  let text = image_bytes.decode_lossy(log.read_bytes()?)?
  for line in text.lines() {
    let matches = SUMMARY_PATTERN.captures(line)
    if matches.len() >= 5 {
      summary = summary_map(matches)?
      break
    }
  }
  Ok(MatrixRun(
    exit_code: exit_code,
    summary: summary,
    failed_steps: failed_steps(log)?,
    compiler_sha256: hashing.sha256_file(compiler)?,
    started_at: started_at,
    finished_at: utc_now()?,
  ))
}

proc summary_object(summary: Map[Int]) -> jsonutil.Obj {
  var fields: List[jsonutil.Field] = []
  for key in ["steps_passed", "steps_total", "tests_passed", "tests_total"] {
    if key in summary {
      fields += [jsonutil.Field(key:, value: summary.get(key)?)]
    }
  }
  jsonutil.Obj(fields: fields)
}

proc run_object(entry: MatrixRun) -> jsonutil.Obj {
  jsonutil.Obj(fields: [
    jsonutil.Field(key: "exit_code", value: entry.exit_code),
    jsonutil.Field(key: "summary", value: summary_object(entry.summary)),
    jsonutil.Field(key: "failed_steps", value: entry.failed_steps),
    jsonutil.Field(key: "compiler_sha256", value: entry.compiler_sha256),
    jsonutil.Field(key: "started_at", value: entry.started_at),
    jsonutil.Field(key: "finished_at", value: entry.finished_at),
  ])
}

proc inputs_fields(
  lane: Str,
  compiler_sha256: Str,
  archive_sha256: Str?,
  fixture_tree_sha256: Str,
  debugger_sha256: Str,
  args: List[Str],
  started_at: Str,
) -> List[jsonutil.Field] {
  [
    jsonutil.Field(key: "schema_version", value: 1),
    jsonutil.Field(key: "lane", value: lane),
    jsonutil.Field(key: "compiler_sha256", value: compiler_sha256),
    jsonutil.Field(key: "archive_sha256", value: archive_sha256),
    jsonutil.Field(key: "fixture_tree_sha256", value: fixture_tree_sha256),
    jsonutil.Field(key: "debugger_sha256", value: debugger_sha256),
    jsonutil.Field(key: "test_umask", value: "022"),
    jsonutil.Field(key: "args", value: args),
    jsonutil.Field(key: "started_at", value: started_at),
  ]
}

type LaneResult = {inputs: List[jsonutil.Field], outcome: MatrixRun}

proc run_lane(
  name: Str,
  compiler: Path,
  source_archive: Path,
  args: List[Str],
  work: Path,
  archive_sha256: Str?,
  debugger_sha256: Str,
) -> Result[LaneResult, Error] {
  let source = prepare.prepare_source(source_archive, work / f"{name}-source")?
  let fixture = tree_digest(source)?
  let inputs = inputs_fields(
    lane: name, compiler_sha256: hashing.sha256_file(compiler)?, archive_sha256:,
    fixture_tree_sha256: fixture, debugger_sha256:, args:, started_at: utc_now()?,
  )
  let _ = jsonutil.write_json(work / f"{name}-inputs.json", inputs)?
  print f"running the {name} matrix: fixture {fixture}"
  let _ = io.flush_stdout()?
  let measurement = run_matrix(compiler: compiler, source: source, args: args, work: work / name)?
  var full = inputs
  full += [
    jsonutil.Field(key: "exit_code", value: measurement.exit_code),
    jsonutil.Field(key: "summary", value: summary_object(measurement.summary)),
    jsonutil.Field(key: "failed_steps", value: measurement.failed_steps),
    jsonutil.Field(key: "finished_at", value: measurement.finished_at),
  ]
  let _ = jsonutil.write_json(work / f"{name}.json", full)?
  let summary_text = locks.python_repr(measurement.summary)?
  print f"{name}: exit {measurement.exit_code}, {summary_text}"
  let _ = io.flush_stdout()?
  Ok(LaneResult(inputs: inputs, outcome: measurement))
}

## Run the oracle and candidate matrices and compare their results.
export proc compare_native(
  compiler: Path,
  archive_sha256: Str,
  version: Str,
  debugger: Path,
) -> Result[Unit, Error] {
  let root = common.root()?
  let work = common.mkdtemp("qualify-zig-", common.work(root))?
  print f"native matrix directory: {work}"
  let _ = io.flush_stdout()?
  let sources = locks.load_sources(root / "sources.lock.json")?
  let source_pin = locks.find_input(sources, "zig")?
  let source_archive = fetch_lib.fetch_pinned(source_pin)?
  let native = build_lib.native_build_target()?
  let oracle_pin = locks.find_input(sources, native.oracle_pin)?
  let oracle_archive = fetch_lib.fetch_pinned(oracle_pin)?
  let oracle_root = prepare.unpack(oracle_archive, work / "oracle-binary")?
  let oracle = oracle_root / "zig"
  let reported = process_lib.check_output_bytes([oracle, "version"])?
  if reported != bytes.from_text(f"{version}\n") {
    return Err(build_lib.BuildFailure.Failed("the behavior oracle reports a different Zig version"))
  }
  let args = native_matrix_args(version, debugger, native_os(native.zig))
  let debugger_sha256 = hashing.sha256_file(debugger)?
  let oracle_lane = run_lane(
    "oracle", oracle, source_archive, args, work, null, debugger_sha256)?
  let candidate_lane = run_lane(
    "candidate", compiler, source_archive, args, work, archive_sha256, debugger_sha256)?
  let oracle_run = oracle_lane.outcome
  let candidate_run = candidate_lane.outcome
  let oracle_tests = oracle_run.summary.get("tests_passed") ?? 0
  let passed = oracle_run.exit_code == 0
    and candidate_run.exit_code == 0
    and oracle_tests > 0
    and oracle_run.summary == candidate_run.summary
    and oracle_run.failed_steps == candidate_run.failed_steps
  let candidate_set = candidate_run.failed_steps.to_set()
  let oracle_set = oracle_run.failed_steps.to_set()
  let candidate_only = [item for item in candidate_set.to_list() if !(item in oracle_set)] |> sort |> collect()
  let report = [
    jsonutil.Field(key: "schema_version", value: 1),
    jsonutil.Field(key: "archive_sha256", value: archive_sha256),
    jsonutil.Field(key: "debugger_sha256", value: debugger_sha256),
    jsonutil.Field(key: "args", value: args),
    jsonutil.Field(key: "runs", value: jsonutil.Obj(fields: [
      jsonutil.Field(key: "oracle", value: run_object(oracle_run)),
      jsonutil.Field(key: "candidate", value: run_object(candidate_run)),
    ])),
    jsonutil.Field(key: "candidate_only_failures", value: candidate_only),
    jsonutil.Field(key: "matrix_passed", value: passed),
  ]
  let path = work / "results.json"
  let _ = jsonutil.write_json(path, report)?
  print f"{path}"
  let _ = io.flush_stdout()?
  if !passed {
    return Err(build_lib.BuildFailure.Failed(
      "the native functional matrix is incomplete or differs from the oracle"))
  }
  Ok(())
}
