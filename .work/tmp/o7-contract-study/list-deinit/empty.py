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
args_by_frame={}
def observe(s,n,frame,b):
    if n.number=="0" and n.tag=="arg" and fs[c.active[-1]][0].declaration=="std:array_list.zig::@70897":
        args_by_frame[frame]=s.env["0"]
    out=instruction(s,n,frame,b)
    if fs[c.active[-1]][0].declaration=='std:array_list.zig::@70897' and n.number=='11' and n.tag=='slice':
        base=args_by_frame[frame]
        if len(base.fields)>=2 and base.fields[0].length=='zero' and not base.fields[0].poison and base.fields[1].constant==0:
            assert s.env[n.number].poison and s.env[n.number].length=='zero'
            s.env[n.number]=checker.Value(length='zero')
    return out
c.instruction=observe
for strict in (False,True):
    c.strict=strict
    result=c.check(root)
    print(strict,result['verdict'],result['unproven'],result['violations'],result['contracts'])
