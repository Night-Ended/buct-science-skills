"""Inspect the live case or check real output. No generated answers."""

import hashlib
from decimal import Decimal
import json
import math
import sys
from pathlib import Path


def parse(p):
    def pairs(items):
        out = {}
        for key, value in items:
            if key in out:
                raise ValueError("duplicate key " + json.dumps(key[:64]) + " in " + p.name)
            out[key] = value
        return out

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


class PlanError(ValueError):
    """Plan could not be interpreted. Keep the original bytes, not a guessed mapping."""


def checked_plan(path, source):
    def stop(field, why):
        raise PlanError(f"{path.name} {field}: {why}. Check the task and source dictionary, "
                        "correct the plan without guessing and rerun in a fresh directory.") from None
    try:
        p = parse(path)
    except json.JSONDecodeError as exc:
        stop(f"line {exc.lineno} column {exc.colno}", exc.msg)
    except UnicodeDecodeError as exc:
        stop("encoding", f"invalid UTF-8 at byte offset {exc.start}")
    except (ValueError, RecursionError) as exc:
        stop("JSON", str(exc)[:180])
    if not isinstance(p, dict):
        stop("root", "expected a JSON object")
    def text(v):
        return isinstance(v, str) and v.strip()
    def check_file(name, key):
        if not text(name) or Path(name).is_absolute() or "\x00" in name or source not in (source/name).resolve().parents:
            stop(key, "expected a relative input file")
    for key in ("unit", "basis"):
        if not text(p.get(key)):
            stop(key, "required nonempty text")
    if not isinstance(p.get("missing"), list) or any(type(x) not in (str,int,float,type(None)) for x in p["missing"]):
        stop("missing", "explicit list of text, numeric or null codes required")
    refs = p.get("reference_files", [])
    if not isinstance(refs, list):
        stop("reference_files", "expected a list of relative paths")
    for i,f in enumerate(refs):
        check_file(f, f"reference_files[{i}]")
    mode = p.get("mode","lookup")
    if mode == "grouped":
        if "lookup" in p:
            stop("mode", "grouped conflicts with lookup")
        roles = {"fact":("id","group","value")}
        if "mirror" in p:
            roles["mirror"] = roles["fact"]
    elif mode == "lookup":
        if "mirror" in p or "remove_exact" in p:
            stop("mode", "lookup conflicts with mirror or remove_exact")
        roles = {"fact":("id","key","value"), "lookup":("key","group")}
    else:
        stop("mode", "expected grouped or lookup")
    for role,required in roles.items():
        spec = p.get(role)
        if not isinstance(spec,dict):
            stop(role, "missing required block" if role not in p else "expected a source object")
        check_file(spec.get("file"), role+".file")
        name = spec["file"]
        for key in ("source","unit","basis"):
            if not text(spec.get(key)):
                stop(role+"."+key, f"required mapping metadata for {name}")
            if key!="source" and spec[key]!=p[key]:
                stop(role+"."+key, f"{name} conflicts with plan.{key}, reconcile both declarations")
        cols = spec.get("columns")
        if not isinstance(cols,dict):
            stop(role+".columns", f"expected a column map for {name}")
        for key in required:
            if not text(cols.get(key)):
                stop(role+".columns."+key, f"missing required field mapping for {name}")
        if any(not text(v) for v in cols.values()) or len(set(cols.values())) != len(cols):
            stop(role+".columns", f"empty or repeated column mapping for {name}")
    metric = p.get("metric", p["fact"]["columns"]["value"])
    if not text(metric) or any(ord(c)<32 for c in metric):
        stop("metric", "required nonempty single-line label")
    return p


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1048576), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_links(left, right, rows, qc, is_missing):
    """Reconstruct a one-to-one or many-to-one link from both recorded projections."""
    from source import measurement
    source, lookup = left["mapped"], right["mapped"]
    positions = {r["key"]: i for i, r in enumerate(lookup, 1)}
    if len(positions) != len(lookup) or len(rows) != len(source):
        raise ValueError("source cardinality drift")
    used, missing, ids = set(), [], set()
    for i, (f, actual) in enumerate(zip(source, rows), 1):
        j = positions.get(f["key"])
        if j is None or f["id"] in ids:
            raise ValueError("unresolved record link")
        ids.add(f["id"])
        used.add(f["key"])
        value = f["value"]
        if is_missing(value):
            missing.append(i)
            y = None
        else:
            y = measurement(value)
        expected = dict(f, group=lookup[j-1]["group"], raw=value, value=y, source_record=i, lookup_record=j)
        for attr, obj, idx in (("source_csv_line",left,i), ("lookup_csv_line",right,j)):
            if obj["meta"].get("csv_first_lines"):
                expected[attr] = obj["meta"]["csv_first_lines"][idx-1]
        if json.dumps(actual, sort_keys=True, allow_nan=False) != json.dumps(expected, sort_keys=True, allow_nan=False):
            raise ValueError("source link drift at record "+str(i))
    unused = [[k] for k in positions if k not in used]
    if (qc["unused"] != unused or qc["missing_records"] != missing or qc["missing"] or
            (qc["n_left"], qc["n_right"], qc["n_out"]) != (len(source),len(lookup),len(rows))):
        raise ValueError("quality counts differ from source links")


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
    # Packaging must be checked on both paths, even when the plan was never parsed.
    root = Path(__file__).resolve().parent
    plan_path = out/"plan.json"
    if (out/"execution.json").is_file() and (out/"result.json").exists():
        need((out/"receipt.json").is_file(), "missing packaging receipt")
    if (out/"receipt.json").is_file():
        need(parse(out/"receipt.json")==dict(result_sha256=digest(out/"result.json"),
                  plan_sha256=digest(plan_path), execution_sha256=digest(out/"execution.json"),
                  entry_sha256=digest(root/"deliver.py")), "receipt differs from packaged files")
    if records and records[0]["name"]=="plan":
        # Reproduce the failure against the original bytes. Never accept a generic
        # failure ticket for a plan which actually passes validation.
        event = records[0]
        need(len(records)==1 and event["status"]=="failed" and event["error"]=="PlanError"
             and set(files)=={"chain/stages.jsonl"} and not event.get("outputs")
             and not event.get("missing_inputs") and "recovery" not in event, "invalid plan stage")
        need(envelope.get("status")=="partial" and set(result)=={"artifacts"}
             and not envelope.get("group_table") and envelope.get("change_log")==[dict(stage="plan",status="failed")],
             "analysis claimed on invalid plan")
        dependencies = {str(inp/k):v for k,v in h.items()}
        dependencies.update({str(root/n):digest(root/n) for n in ("contract.py","chain.py")})
        dependencies[str(plan_path)] = digest(plan_path)
        need(event["script"]==digest(root/"pipeline.py") and event["inputs"]==dependencies
             and event["params"]==dict(plan_sha256=digest(plan_path)), "plan dependencies changed")
        attempt = parse(out/"execution.json")
        need(type(attempt["exit"]) is int and attempt["exit"]!=0, "missing failed execution")
        try:
            checked_plan(plan_path, inp)
        except PlanError as exc:
            need(str(exc)==event["reason"] and envelope.get("exceptions")==[str(exc)],
                 "incorrect plan failure diagnosis")
        else:
            raise ValueError("valid plan recorded as failed")
        return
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
    withheld = []
    if pending:
        withheld.append("Welch contrast not estimated. "+result["extras"]["inference"]["reason"])
    if not failed:
        need(envelope["exceptions"] == withheld, "missing or inconsistent inference disclosure")
    if failed:
        reason = records[-1]["reason"]
        need(envelope["exceptions"] in ([reason]+withheld, [records[-1]["error"]+": "+reason]+withheld),
             "failed stage and exception differ")
        if records[-1]["name"]=="clean" and reason.startswith("mirror mismatch before cleaning "):
            from options import mirror_issue
            from source import missing_test
            need(reason==mirror_issue(parse(chain/"ingest/fact.json"),parse(chain/"ingest/mirror.json"),
                                      plan,missing_test(plan["missing"])), "mirror diagnosis differs")
    if plan_path.is_file():
        need(exact(plan,parse(plan_path)), "plan content differs")
    rows_path = chain/"clean/rows.json"
    if rows_path.is_file() and plan.get("mode", "lookup") == "lookup":
        from source import missing_test
        verify_links(parse(chain/"ingest/fact.json"), parse(chain/"ingest/lookup.json"),
                     parse(rows_path), parse(chain/"clean/qc.json"), missing_test(plan["missing"]))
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
