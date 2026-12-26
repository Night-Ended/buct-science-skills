"""Resolve authorized changes on an existing, restricted outline."""
from pathlib import Path
import sys
from finish import finish
from photo import prepare
from contract import parse

def run(root,dest):
    dest.mkdir(parents=True,exist_ok=True)
    if any(dest.iterdir()):
        raise ValueError('use a fresh output directory')
    from mandate import preflight
    preflight(root,parse(root/'case.json'),parse(root/'artifacts/slide-workorder.json'),'finish')
    plan=prepare(root,dest)
    finish(plan,root,dest,decision=parse(dest/'source-decision.json'))

if __name__=='__main__':
    args=sys.argv[1:] or ['/input','/app/output']
    run(*(Path(s).resolve() for s in args))
