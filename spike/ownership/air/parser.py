import collections
import dataclasses
import gzip
import re
from pathlib import Path


@dataclasses.dataclass(frozen=True)
class DefinitionBinding:
    qualified_name: str
    signature: str
    declaration_sha256: str


@dataclasses.dataclass(frozen=True)
class ExternalFunction:
    symbol: str
    library: str | None
    signature: str
    declaration_sha256: str


@dataclasses.dataclass(frozen=True, order=True)
class FunctionPointer:
    target: str
    pointer_type: str


@dataclasses.dataclass(frozen=True, order=True)
class FunctionTable:
    pointer_type: str
    fields: tuple[FunctionPointer, ...]
    declaration: str = ''


@dataclasses.dataclass(frozen=True)
class ConstantPointer:
    base: str
    target: str | Operand | None
    index: int | None
    offset: int


@dataclasses.dataclass(frozen=True)
class Operand:
    kind: str
    value: str | int | bool | None | ExternalFunction | FunctionTable | ConstantPointer | tuple[Operand, ...]
    type_name: str | None = None


UNINTERPRETED_OPERAND_KINDS = frozenset(('unsupported', 'optional', 'float', 'integer', 'bytes', 'union', 'bitpack',
                                         'pointer', 'slice'))


@dataclasses.dataclass(frozen=True)
class SourceSpan:
    file: str
    line: int
    column: int
    end_line: int | None = None
    end_column: int | None = None


@dataclasses.dataclass(frozen=True)
class SourceLocation(SourceSpan):
    inline_calls: tuple[SourceSpan, ...] = ()
    cleanup: bool = False


@dataclasses.dataclass(frozen=True)
class IntegerCast:
    bits: int
    signed: bool

    def contains(self, number: int) -> bool:
        if self.bits == 0:
            return number == 0
        if self.signed:
            return -(1 << (self.bits - 1)) <= number < (1 << (self.bits - 1))
        return 0 <= number < (1 << self.bits)


type SwitchCases = tuple[tuple[tuple[int, int], ...], ...]


@dataclasses.dataclass(frozen=True, order=True)
class FieldOrigin:
    container: str
    index: int


@dataclasses.dataclass(frozen=True)
class CompareExchangeOrder:
    success: str
    failure: str


@dataclasses.dataclass(frozen=True, order=True)
class UnionField:
    index: int
    payload_type: str


@dataclasses.dataclass
class Instruction:
    number: str
    tag: str
    text: str
    arms: list[list[Instruction]]
    last_use: bool = False
    operands: tuple[Operand, ...] | None = None
    source: SourceLocation | None = None
    result_type: str | None = None
    origin: str | None = None
    switch_cases: SwitchCases | None = None
    integer_cast: IntegerCast | None = None
    field_origin: FieldOrigin | None = None
    parameter_index: int | None = None
    payload_fields: int | None = None
    vector_operation: str | None = None
    alignment_bytes: int | None = None
    atomic_order: CompareExchangeOrder | None = None
    union_field: UnionField | None = None
    union_member: int | None = None


@dataclasses.dataclass
class Function:
    name: str
    lines: list[str]
    _body: list[Instruction] | None = None
    declaration: str | None = None
    source_file: str | None = None
    source_digest: str | None = None
    unsupported_identity: bool = False
    binding: DefinitionBinding | None = None
    target: str | None = None

    @property
    def body(self) -> list[Instruction]:
        if self._body is None:
            self._body = parse_body(self.lines)
        return self._body


def parse_body(lines: list[str]) -> list[Instruction]:
    def level(pos: int, indent: int) -> tuple[list[list[Instruction]], int]:
        arms = [[]]
        while pos < len(lines):
            line = lines[pos]
            width = len(line) - len(line.lstrip())
            if width < indent:
                break
            text = line.strip()
            if width == indent and not text.startswith('%'):
                if '},' in text and '{' in text:
                    arms.append([])
                pos += 1
                continue
            match = re.match(r'%([0-9]+)(!)?\s*=\s*([\w]+)\((.*)', text)
            if not match:
                unsupported = re.match(r'%([0-9]+)!?\s*=', text)
                if unsupported:
                    arms[-1].append(Instruction(unsupported[1], 'unparsed', text, []))
                pos += 1
                continue
            node = Instruction(match[1], match[3], match[4], [], bool(match[2]))
            pos += 1
            if pos < len(lines):
                next_width = len(lines[pos]) - len(lines[pos].lstrip())
                if next_width > width:
                    node.arms, pos = level(pos, next_width)
                    while pos < len(lines):
                        marker = lines[pos]
                        mark_width = len(marker) - len(marker.lstrip())
                        if not width <= mark_width < next_width or not re.match(r'\s*},.*\{\s*$', marker):
                            break
                        pos += 1
                        extra, pos = level(pos, next_width)
                        node.arms.extend(extra)
            arms[-1].append(node)
        return arms, pos
    return level(0, 2)[0][0]


def parse_dump(path: str | Path) -> dict[str, list[Function]]:
    functions = collections.defaultdict(list)
    name = None
    body = []
    read = gzip.open if Path(path).suffix == '.gz' else open
    with read(path, 'rt', encoding='utf-8', errors='replace') as stream:
        for line in stream:
            if line.startswith('# Begin Function AIR: '):
                name = line[len('# Begin Function AIR: '):].rstrip('\n')[:-1]
                body = []
            elif line.startswith('# End Function AIR: '):
                if name is not None:
                    functions[name].append(Function(name, body))
                name = None
            elif name is not None and not line.startswith('#') and line.strip():
                body.append(line.rstrip('\n'))
    if name is not None:
        raise ValueError('unterminated AIR function: ' + name)
    return functions
