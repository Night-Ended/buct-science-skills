"""Inspect the live case or check real output. No generated answers."""

import hashlib
from decimal import Decimal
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
        if not math.isfinite(x) or (x == 0 and Decimal(t) != 0):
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


def verify_delivery(inp, out, envelope):
    """Reconcile a pipeline delivery including a partial one, from actual files."""
    chain = out/"chain"
    result = envelope.get("result", {})
    if not (chain/"stages.jsonl").exists() and not (
            isinstance(result,dict) and isinstance(result.get("artifacts"),dict) and
            any(k.startswith("chain/") for k in result["artifacts"])):
        return  # other task-specific formats still use structural checks
    def need(ok, issue):
        if not ok:
            raise ValueError(issue)
    def exact(a,b):
        return json.dumps(a,sort_keys=True,allow_nan=False)==json.dumps(b,sort_keys=True,allow_nan=False)
    def inventory(root):
        return {str(p.relative_to(root)):digest(p) for p in root.rglob("*") if p.is_file()}
    need(chain.is_dir() and not chain.is_symlink() and not any(p.is_symlink() for p in chain.rglob("*")),
         "missing chain or unexpected link")
    need(isinstance(result,dict), "missing result object for pipeline")
    sources = envelope.get("sources",[])
    need(isinstance(sources,list) and all(isinstance(s,dict) for s in sources),"source manifest required")
    h = {s['path']:s['sha256'] for s in sources}
    need(len(sources)==len(h) and h==inventory(inp), "input changed or wrong source manifest")
    files = {"chain/"+k:v for k,v in inventory(chain).items()
             if not k.split("/")[0].startswith("pending-")}
    claimed = result.get("artifacts",{})
    need(files==claimed, "artifact manifest differs from current chain")
    records = [json.loads(line) for line in (chain/"stages.jsonl").read_text().splitlines()]
    stages = ["ingest","clean","analysis","plots","report"]
    need(records and [s["name"] for s in records]==stages[:len(records)],"unexpected stage order")
    need(all(x["status"]=="verified" for x in records[:-1]),"unverified upstream stage")
    failed = records[-1]["status"]=="failed"
    need(failed or (len(records)==len(stages) and records[-1]["status"]=="verified"),"incomplete chain")
    pending = result.get("extras",{}).get("inference",{}).get("status")=="not estimated"
    need(envelope.get("status")==("partial" if failed or pending else "complete"),"incorrect completion status")
    need(envelope.get("change_log")==[dict(stage=x["name"],status=x["status"]) for x in records],
         "stage summary differs")
    need(bool(envelope.get("exceptions"))==(failed or pending),"failure disclosure differs")
    root = Path(__file__).resolve().parent
    current = {str(inp/k):v for k,v in h.items()}
    current.update({str(p):digest(p) for p in root.glob("*.py")})
    if (out/"plan.json").is_file():
        current[str(out/"plan.json")] = digest(out/"plan.json")
    bound = {}
    plan = records[0]["params"]["plan"]
    # Check declared dependencies against the observed inventory, even on early failure.
    declared = list(plan.get("reference_files", []))
    for role in (("fact","mirror") if plan.get("mode")=="grouped" else ("fact","lookup")):
        spec = plan.get(role)
        if isinstance(spec,dict) and isinstance(spec.get("file"),str) and spec["file"].strip():
            declared.append(spec["file"])
    wanted = {str((inp/k).resolve()) for k in declared}
    ingest = records[0]
    absent = sorted(wanted-current.keys())
    seen = ingest.get("inputs")
    need(isinstance(seen,dict) and seen and (wanted & current.keys()) <= seen.keys(),
         "missing source binding in ingest")
    need(ingest.get("missing_inputs",[])==absent and (not absent or ingest["status"]=="failed"),
         "incorrect missing file declaration")
    if absent:
        need(any(str(p) in seen and exact(plan,parse(p)) for p in (out/"plan.json",inp/"plan.json") if p.is_file()),
             "missing plan binding")
        reason = ingest["reason"]
        need(envelope["exceptions"] in ([reason], [ingest["error"]+": "+reason]), "missing evidence for recovery")
    for r in records:
        need(r["script"]==digest(root/"pipeline.py") and exact(plan,r["params"]["plan"]),
             "entry or plan drift")
        for entry in [r]+([r["recovery"]] if "recovery" in r else []):
            for k,v in entry["inputs"].items():
                need(current.get(k)==v,"changed or unbound dependency "+k)
            prefix = "" if entry is not r else r["name"]+"/"
            for k,v in entry.get("outputs",{}).items():
                rel = "chain/"+prefix+k
                need(files.get(rel)==v and rel not in bound,"changed stage artifact "+rel)
                bound[rel]=v
                current[str(out/rel)] = v
    need(set(bound)==set(files)-{"chain/stages.jsonl"},"unlogged chain output")
    if (out/"execution.json").is_file() and (out/"result.json").exists():
        need((out/"receipt.json").is_file(),"missing packaging receipt")
    if (out/"receipt.json").is_file():
        rec = parse(out/"receipt.json")
        need(exact(plan,parse(out/"plan.json")), "plan content differs")
        need(rec==dict(result_sha256=digest(out/"result.json"),plan_sha256=digest(out/"plan.json"),
                       execution_sha256=digest(out/"execution.json"),entry_sha256=digest(root/"deliver.py")),
             "receipt differs from packaged files")
    stats = chain/"analysis/stats.json"
    if stats.is_file():
        import statistics
        groups = {}
        for row in parse(chain/"clean/rows.json"):
            groups.setdefault(row["group"],[]).append(row["value"])
        ref = []
        for g,values in sorted(groups.items()):
            x = [v for v in values if v is not None]
            ref.append(dict(group=g,n=len(x),missing=len(values)-len(x),
                            mean=statistics.mean(x) if x else None,
                            sd=statistics.stdev(x) if len(x)>1 else None))
        need(exact(parse(stats),ref) and exact(result.get("estimates"),ref),"stale estimates")
        if "group_table" in envelope:
            need(exact(envelope["group_table"],ref),"stale group table")
    else:
        need("estimates" not in result and not envelope.get("group_table"),"estimates without an analysis")
    extra = chain/"analysis/extras.json"
    if extra.is_file():
        need(exact(result.get("extras"),parse(extra)),"additional analyses differ")
    else:
        need("extras" not in result,"unverified extra analysis")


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
    for p in sorted(out.rglob("*")):
        if p.is_symlink():
            errors.append("link " + str(p))
        elif p.is_file():
            print(p.relative_to(out), p.stat().st_size, digest(p)[:16])
    try:
        verify_delivery(inp, out, r)
    except (ValueError, KeyError, TypeError, OSError) as exc:
        errors.append(str(exc))
    if errors:
        raise SystemExit(json.dumps(errors, ensure_ascii=False))
    print("Fields, declared paths and applicable pipeline bindings verified. Review meaning separately.")


if __name__ == "__main__":
    main()
