from pathlib import Path
import sys
import checker
from structured import read_export, select_roots
src=Path('spike/ownership/fixtures/container/element_valid.zig').resolve()
fs,digest=read_export('../../tmp/o7-contract-study/list-deinit/strip.jsonl')
root,=select_roots(fs,src,b'pub fn main(')
orig=checker.structured_contract
def match(*a,**kw):
    c=orig(*a,**kw)
    return None if c and c[1]=='list-byte-deinit' else c
checker.structured_contract=match
c=checker.Checker(fs,[],lambda _: '',False,2000000,4,corpus=checker.CorpusCapability(digest,print_safe=True,default_panic=True,reviewed_fixtures=True))
instruction=c.instruction
printed=set()
def observe(s,n,frame,b):
    if fs[c.active[-1]][0].declaration!='std:array_list.zig::@70897':
        return instruction(s,n,frame,b)
    before=set(c.unproven)
    out=instruction(s,n,frame,b)
    value=s.env.get(n.number)
    key=(n.number,repr(value))
    if key not in printed and len(printed)<80:
        printed.add(key)
        print(n.number,n.tag,str(value)[:420], sorted(c.unproven-before), flush=True)
    return out
c.instruction=observe
print(c.check(root)['unproven'])
