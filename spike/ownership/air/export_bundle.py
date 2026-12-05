import hashlib
import json
import shutil
import sys
import tempfile
from collections.abc import Callable, Iterator
from compression import zstd
from contextlib import contextmanager
from pathlib import Path


MANIFEST = 'manifest.json'
CHUNK = 1 << 20


class BundleError(ValueError):
    pass


def is_sha256(value: object) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(c in '0123456789abcdef' for c in value)


def export_name(export_digest: str) -> str:
    return f'{export_digest}.jsonl.zst'


def check_fields(value: object, fields: set[str], what: str) -> None:
    if not isinstance(value, dict) or set(value) != fields:
        raise BundleError(f'{what} fields differ from {sorted(fields)}')


@contextmanager
def new_capture(directory: Path, program: str) -> Iterator[Path]:
    try:
        directory.mkdir(parents=True)
    except FileExistsError as error:
        raise BundleError(f'capture directory already exists: {directory}') from error
    try:
        yield directory
    except BaseException:
        try:
            shutil.rmtree(directory)
        except OSError as error:
            print(f'{program}: could not remove the unfinished capture {directory}: {error}', file=sys.stderr)
        raise


def capture_export(export: Path, capture: Path, export_digest: str) -> None:
    target = capture / export_name(export_digest)
    if target.exists():
        return
    with tempfile.NamedTemporaryFile(dir=capture, prefix=target.name + '.', suffix='.partial', delete=False) as handle:
        partial = Path(handle.name)
    try:
        digest = hashlib.sha256()
        with export.open('rb') as source, zstd.open(partial, 'wb') as sink:
            while chunk := source.read(CHUNK):
                digest.update(chunk)
                sink.write(chunk)
        if digest.hexdigest() != export_digest:
            raise BundleError(f'{export}: export changed while it was captured')
        partial.replace(target)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise


def restore_export(compressed: Path, export: Path, export_digest: str, label: str, check_cancelled: Callable[[], None]) -> None:
    digest = hashlib.sha256()
    try:
        with zstd.open(compressed, 'rb') as source, export.open('wb') as sink:
            while chunk := source.read(CHUNK):
                check_cancelled()
                digest.update(chunk)
                sink.write(chunk)
    except zstd.ZstdError as error:
        raise BundleError(f'{compressed}: {label}: corrupt export: {error}') from error
    if digest.hexdigest() != export_digest:
        raise BundleError(f'{compressed}: {label}: export digest mismatch: manifest {export_digest}, restored {digest.hexdigest()}')


def write_manifest(capture: Path, manifest: dict) -> None:
    partial = capture / (MANIFEST + '.partial')
    partial.write_text(json.dumps(manifest, indent=1, sort_keys=True) + '\n')
    partial.replace(capture / MANIFEST)


def read_manifest(bundle: Path, fields: set[str]) -> tuple[dict, str]:
    path = bundle / MANIFEST
    if not path.is_file():
        raise BundleError(f'{bundle}: no {MANIFEST}; the capture is missing or incomplete')
    data = path.read_bytes()
    try:
        manifest = json.loads(data)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise BundleError(f'{path}: malformed manifest: {error}') from error
    check_fields(manifest, fields, f'{path}: manifest')
    return manifest, hashlib.sha256(data).hexdigest()
