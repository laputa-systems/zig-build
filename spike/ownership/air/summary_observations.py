import dataclasses
import json
from pathlib import Path
import sys


def observe(air: Path, export: Path, roots: list[str]) -> None:
    air.joinpath('checker.py').resolve(strict=True)
    sys.path.insert(0, str(air))
    from checker import Canonical, Checker, State, Value, canonical
    from parser import Function
    from structured import read_export

    class Observer(Checker):
        returned: list[Canonical]
        failed: list[Canonical]

        def function(self, fn: Function, state: State, args: list[Value], frame: str) -> tuple[list[tuple[State, Value]], list[State]]:
            normal, errors = super().function(fn, state, args, frame)
            if frame == fn.name:
                self.returned = sorted((canonical(value) for _, value in normal), key=repr)
                self.failed = sorted((canonical(error.result) for error in errors), key=repr)
            return normal, errors

    functions, _ = read_export(export)
    for strict in (False, True):
        for root in roots:
            checker = Observer(functions, [], lambda _: '', strict)
            report = checker.check(root)
            observed = {key: report[key] for key in ('verdict', 'violations', 'unproven', 'unresolved', 'requirements',
                        'missing', 'contracts', 'contract_instances', 'trusted_only_instances', 'reached_instances')}
            observed.update(returned=checker.returned, failed=checker.failed)
            print(json.dumps([root, strict, observed], default=dataclasses.asdict, sort_keys=True))


if __name__ == '__main__':
    try:
        observe(Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2]), sys.argv[3:])
    except (OSError, RuntimeError, ValueError) as error:
        sys.exit(f'summary observations: {error}')
