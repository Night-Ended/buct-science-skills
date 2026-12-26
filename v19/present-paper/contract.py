"""Inspect the live case or check real output. No generated answers."""

import hashlib
import json
import math
import sys
from pathlib import Path


def parse(p):
    def pairs(items):
        if len(items) != len(dict(items)):
            raise ValueError("duplicate key: " + str(p))
        return dict(items)

    def invalid(t):
        raise ValueError(t)

    def finite(t):
        x = float(t)
        if not math.isfinite(x):
            raise ValueError("number out of range in " + str(p))
        return x

    return json.loads(
        p.read_text(encoding="utf-8-sig"),
        object_pairs_hook=pairs,
        parse_constant=invalid,
        parse_float=finite,
    )


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1048576), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    inp = Path("/input")
    out = Path("/app/output")
    c = parse(inp / "case.json")
    spec = c.get("output_contract", {})
    if sys.argv[1:] != ["check"]:
        print("case", c["case_id"], "contract", json.dumps(spec, ensure_ascii=False))
        for p in sorted(inp.rglob("*"))[:100]:
            if p.is_file():
                print(p, p.stat().st_size)
        return
    r = parse(out / "result.json")
    errors = []
    if not isinstance(r, dict):
        raise ValueError("expected result object")
    if ("case_id" not in r or type(r["case_id"]) is not type(c["case_id"])
            or r["case_id"] != c["case_id"]):
        errors.append("case_id")

    def path(v):
        if not isinstance(v, str):
            raise ValueError("not a path")
        f = (out / v).resolve()
        if out not in f.parents or not f.is_file() or not f.stat().st_size:
            raise ValueError("missing or outside output " + v)
        if f == out / "result.json":
            raise ValueError("result.json cannot serve as its own attachment")
        if f.suffix.lower() == ".json":
            parse(f)
        return f

    if r.get('status')=='partial' and (r.get('editable_source') or r.get('export_artifact') or r.get('previews')):
        from mandate import may_issue_partial
        def obj(name):
            return parse(inp/name) if (inp/name).is_file() else {}
        task=(inp/'task.md').read_text(encoding='utf-8-sig') if (inp/'task.md').is_file() else ''
        grant=may_issue_partial(c,obj('artifacts/slide-workorder.json'),obj('material.json'),obj('plan.json'),task)
        if grant is not True:errors.append(str(grant))
    for k in spec:
        s = spec[k] if isinstance(spec, dict) and isinstance(spec[k], dict) else {}
        if k not in r:
            if s.get("required", True):
                errors.append("missing " + k)
            continue
        try:
            if s.get("type") == "path" or (k in ["editable_source", "export_artifact"]):
                path(r[k])
                expected = s.get("value")
                if isinstance(expected, str) and expected and r[k] != expected:
                    errors.append("wrong path " + k)
            else:
                types = {"array": (list,), "object": (dict,), "string": (str,),
                         "boolean": (bool,), "integer": (int,), "number": (int, float),
                         "null": (type(None),)}
                kind = s.get("type")
                if isinstance(kind, str) and kind in types and type(r[k]) not in types[kind]:
                    errors.append("wrong type " + k)
            if 'minItems' in s or 'maxItems' in s:
                from mandate import bounds
                bounds(k,s,type(r[k]),len(r[k]) if type(r[k])is list else None)
            if isinstance(s.get("enum"), list):
                def same(x, y):
                    if type(x) in (int, float) and type(y) in (int, float):
                        return x == y
                    if type(x) is not type(y):
                        return False
                    if isinstance(x, list):
                        return len(x) == len(y) and all(same(v, w) for v, w in zip(x, y))
                    if isinstance(x, dict):
                        return x.keys() == y.keys() and all(same(x[i], y[i]) for i in x)
                    return x == y
                if not any(same(r[k], item) for item in s["enum"]):
                    errors.append("not in enum " + k)
        except (OSError, ValueError) as e:
            errors.append(str(e))
    if not errors and r.get('editable_source') and r.get('export_artifact'):
        source, export = path(r['editable_source']), path(r['export_artifact'])
        if source.suffix.lower()=='.pptx' and export.suffix.lower()=='.pdf':
            from frames import check
            for issue in check(source, export):
                print('review', *issue)
    for p in sorted(out.rglob("*")):
        if p.is_symlink():
            errors.append("link " + str(p))
        elif p.is_file():
            print(p.relative_to(out), p.stat().st_size, digest(p)[:16])
    if errors:
        raise SystemExit(json.dumps(errors, ensure_ascii=False))
    print("Root fields and declared paths verified. Inspect content separately.")


if __name__ == "__main__":
    main()
