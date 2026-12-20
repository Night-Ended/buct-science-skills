"""Run a fresh directed chain; a stage writes into its own temporary directory."""

from pathlib import Path
import json
import platform
import time
import os
import tempfile
from contract import digest


def left_lookup(left, right, keys, add, require_match=True, *, locations=None, table=None, locate=None):
    if (not keys or not add or isinstance(keys, str) or isinstance(add, str)
            or len(set(keys) | set(add)) != len(keys) + len(add)):
        raise ValueError("keys and appended fields must be distinct")

    types = set()

    def key(row):
        t = tuple(row[k] for k in keys)
        if any(type(x) not in (int, str) or not str(x).strip() for x in t):
            raise ValueError("missing key")
        types.add(tuple(map(type, t)))
        if len(types) > 1:
            raise ValueError("lookup key type mismatch")
        return t

    left, right = list(left), list(right)
    lookup, positions = {}, {}
    for index, row in enumerate(right, 1):
        k = key(row)
        positions.setdefault(k, []).append(index)
        lookup[k] = row
    conflicts = {k: [] for k, records in positions.items() if len(records) > 1}
    if conflicts:
        from source import short_id
        for index, row in enumerate(left, 1):
            k = key(row)
            if k in conflicts:
                conflicts[k].append(dict(record=index, sample=short_id(row.get("id"))))
        facts, excess = [], 0
        for k, affected in conflicts.items():
            records = positions[k]
            excess += len(affected) * (len(records)-1)
            facts.append(dict(key=dict(zip(keys, map(short_id,k))), lookup_records=records,
                              csv_first_lines=[locations[j-1] for j in records] if locations else None,
                              affected=affected))
        data = dict(table=table, conflicts=facts, left=len(left),
                    action="Check lookup grain and key uniqueness. Resolve conflicts before rerunning.",
                    naive_left_join=len(left)+excess, excess=excess)
        raise ValueError("non-unique lookup key " + json.dumps(data, ensure_ascii=False))
    result = []
    missing = []
    used = set()
    examples = []
    for i, r in enumerate(left,1):
        k = key(r)
        if set(r) & set(add):
            raise ValueError("column collision")
        if k not in lookup:
            missing.append(k)
            if require_match and len(examples)<3:
                examples.append(locate(i,r) if locate else {"record":i})
        else:
            used.add(k)
        result.append(
            {**r, **{col: lookup[k][col] if k in lookup else None for col in add}}
        )
    if missing and require_match:
        info = dict(count=len(missing), examples=examples, omitted=len(missing)-len(examples),
                    action="Check the dictionary version, key types and leading zeros. "
                           "Restore the missing mapping before rerunning. Do not drop rows.")
        raise ValueError(f"{len(missing)} unmatched rows "+json.dumps(info, separators=(",", ":")))
    if len(result) != len(left):
        raise ValueError("join changed row count")
    return result, dict(
        n_left=len(left),
        n_right=len(right),
        n_out=len(result),
        missing=missing,
        unused=[k for k in lookup if k not in used],
    )


class Run:
    def __init__(self, root, entry, params):
        self.root = Path(root)
        self.root.mkdir(exist_ok=False)
        self.log = self.root / "stages.jsonl"
        self.base = dict(
            script=digest(Path(entry)), python=platform.python_version(), params=params
        )
        self.base = json.loads(json.dumps(self.base, allow_nan=False))
        self.sealed = {Path(entry).resolve(): self.base["script"]}

    def audit(self):
        for path, saved in self.sealed.items():
            if digest(path) != saved:
                raise ValueError("changed dependency: " + str(path))

    def step(self, name, inputs, produce, verify, *, recovery=None):
        if not name.isidentifier() or (self.root / name).exists():
            raise ValueError(name)
        dest = Path(tempfile.mkdtemp(dir=self.root, prefix="pending-"))

        inputs = [Path(f).resolve() for f in inputs]

        def snapshot():
            return {str(f): digest(Path(f)) for f in inputs}

        rec = dict(self.base, name=name, status="failed")
        start = time.monotonic()
        try:
            self.audit()
            if not inputs or any(self.root.resolve() in f.parents and f not in self.sealed
                                 for f in inputs):
                raise ValueError("missing or unverified dependencies")
            # A missing dependency is evidence of failure, never a file digest.
            rec["inputs"] = {}
            for f in inputs:
                try:
                    rec["inputs"][str(f)] = digest(f)
                except (FileNotFoundError, IsADirectoryError):
                    rec.setdefault("missing_inputs", []).append(str(f))
            if rec.get("missing_inputs"):
                absent = rec["missing_inputs"] = sorted(set(rec["missing_inputs"]))
                raise FileNotFoundError("Missing required input files " + json.dumps(absent) +
                                        ". Restore the declared files or correct the plan, then rerun in a fresh directory.")
            produce(dest)
            if not verify(dest):
                raise ValueError("stage validation failed")
            self.audit()
            if rec["inputs"] != snapshot():
                raise ValueError("input changed")
            if any(p.is_symlink() for p in dest.rglob("*")):
                raise ValueError("symlink in stage")
            rec["outputs"] = {
                str(p.relative_to(dest)): digest(p)
                for p in dest.rglob("*")
                if p.is_file()
            }
            if not rec["outputs"]:
                raise ValueError("no artifacts")
            os.rename(dest, self.root / name)
            self.sealed.update({Path(f): h for f, h in rec["inputs"].items()})
            self.sealed.update({(self.root/name/f).resolve(): h for f, h in rec["outputs"].items()})
            rec["status"] = "verified"
            return self.root / name
        except Exception as exc:
            rec["error"] = type(exc).__name__
            rec["reason"] = str(exc)
            if recovery and not rec.get("missing_inputs") and rec.get("inputs") == snapshot():
                self.audit()
                fallback = recovery(exc)
                if fallback:
                    rec["recovery"] = fallback
                    self.audit()
            raise
        finally:
            rec["seconds"] = time.monotonic() - start
            with self.log.open("a") as f:
                f.write(json.dumps(rec, allow_nan=False) + "\n")
