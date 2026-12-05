"""The digest of the declared contracts as the reference loads them: SHA-256 of canonical JSON of every contract,
interface and span anchor, in load order, with sets sorted. checker/contracts/set.zig writes the same text for the
contracts the port embeds; `ownership-checker contracts` prints its digest. Name contracts serve only the textual
checker and are left out. Given a directory, loads the contract files there instead of spike/ownership/contracts."""

import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'air'))

from declared_contracts import CONTRACT_DIRECTORY, Contract, Declaration, Interface, SpanAnchor, load_contracts, load_span_anchors


def text(item: object) -> str:
    return json.dumps(item, sort_keys=True, separators=(',', ':'), ensure_ascii=True)


def declaration(item: Declaration) -> dict:
    return {'declaration_sha256': item.declaration_sha256, 'qualified_name': item.qualified_name, 'source': item.source,
            'source_sha256': item.source_sha256}


def contract(item: Contract) -> dict:
    policy = item.table_policy
    return {
        'call': None if item.call is None else {'origin': item.call.origin, 'tag': item.call.tag},
        'callers': sorted((declaration(caller) for caller in item.callers), key=text),
        'capability': item.capability,
        'declaration': declaration(item.declaration),
        'effect': item.effect,
        'reason': item.reason,
        'shape': item.shape,
        'signatures': None if item.signatures is None else sorted(item.signatures),
        'table_policy': None if policy is None else {'growth_factor': policy.growth, 'initial_buckets': policy.initial,
                                                     'load': list(policy.load)},
        'target': item.target,
    }


def interface(item: Interface) -> dict:
    return {
        'declaration': declaration(item.declaration),
        'fields': [{'effect': field.effect, 'index': field.index, 'name': field.name, 'pointer_type': field.pointer_type}
                   for field in item.fields],
        'handle': item.handle,
        'implementations': [{'context': implementation.context, 'declaration': declaration(implementation.declaration),
                             'reason': implementation.reason, 'target': implementation.target}
                            for implementation in item.implementations],
        'reason': item.reason,
        'target': item.target,
    }


def anchor(item: SpanAnchor) -> dict:
    return {'reason': item.reason, 'source': item.source, 'source_sha256': item.source_sha256, 'target': item.target}


def canonical(directory: Path = CONTRACT_DIRECTORY) -> str:
    contracts, _, interfaces = load_contracts(directory)
    anchors = load_span_anchors(directory)
    return text({'contracts': [contract(item) for item in contracts], 'interfaces': [interface(item) for item in interfaces],
                 'span_anchors': [anchor(item) for item in anchors]})


def digest(directory: Path = CONTRACT_DIRECTORY) -> str:
    return hashlib.sha256(canonical(directory).encode()).hexdigest()


if __name__ == '__main__':
    print('contracts ' + digest(Path(sys.argv[1]) if len(sys.argv) > 1 else CONTRACT_DIRECTORY))
