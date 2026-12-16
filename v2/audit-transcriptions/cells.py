"""python cells.py source.csv rules.json new_dir   (UTF8 or declared encoding)"""

import csv
import hashlib
import json
import sys
import unicodedata
import re
from decimal import Decimal, InvalidOperation
from collections import Counter, defaultdict
from pathlib import Path


def convert(raw, rule):
    operations = []
    s = raw
    for op in rule.get("normalize", []):
        if op == "NFKC":
            x = unicodedata.normalize("NFKC", s)
        elif op == "trim":
            x = s.strip()
        elif op == "minus":
            x = s.replace("−", "-")
        elif op == "decimal_comma" and re.fullmatch(r"[+-]?\d+,\d+", s):
            x = s.replace(",", ".")
        elif op == "decimal_comma":
            continue
        elif op == "grouped_comma" and re.fullmatch(
            r"[+-]?\d{1,3}(,\d{3})+(\.\d+)?", s
        ):
            x = s.replace(",", "")
        elif op == "grouped_comma":
            continue
        else:
            raise ValueError(op)
        if x != s:
            operations.append(op)
        s = x
    if s in rule.get("sentinels", {}):
        return "", rule["sentinels"][s], operations
    if not s:
        return "", "empty", operations
    if s in rule.get("aliases", {}):
        s = rule["aliases"][s]
        operations.append("dictionary")
    if rule.get("kind", "number") == "text":
        return s, "ok", operations
    if s.startswith(("<", ">", "≤", "≥", "~", "≈")):
        return "", "qualified", operations
    try:
        if not re.fullmatch(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?", s):
            raise InvalidOperation
        value = Decimal(s)
        if not value.is_finite() or abs(value.adjusted()) > 100:
            raise InvalidOperation
    except InvalidOperation:
        return "", "invalid", operations
    if "factor" in rule or "offset" in rule:
        value = value * Decimal(str(rule.get("factor", 1))) + Decimal(
            str(rule.get("offset", 0))
        )
        operations.append("to_target_unit")
    if ("min" in rule and value < Decimal(str(rule["min"]))) or (
        "max" in rule and value > Decimal(str(rule["max"]))
    ):
        return "", "range_review", operations
    return format(value, "f"), "ok", operations


def run(file, rules, out):
    out.mkdir(exist_ok=False)
    cfg = json.loads(rules.read_text())
    with file.open(encoding=cfg.get("encoding", "utf-8-sig"), newline="") as f:
        header, *rows = list(csv.reader(f, delimiter=cfg.get("delimiter", ",")))
    assert len(header) == len(set(header)) and all(len(r) == len(header) for r in rows)
    keys = cfg.get("keys", [])
    counts = Counter()
    duplicates = defaultdict(list)
    log = []
    clean = []
    for i, record in enumerate(rows, 2):
        row = dict(zip(header, record))
        target = row.copy()
        ruleset = cfg["fields"]
        if "by_metric" in cfg:
            metric = row[cfg["metric_column"]]
            ruleset = (
                {**ruleset, **cfg["by_metric"][metric]}
                if metric in cfg["by_metric"]
                else {
                    **ruleset,
                    **{
                        field: {"unknown": True, "source": "unmapped metric"}
                        for group in cfg["by_metric"].values()
                        for field in group
                    },
                }
            )
        for k, rule in ruleset.items():
            raw = row[k]
            if rule.get("unknown"):
                new, status, ops = "", "unknown_metric", []
            elif "units" in rule:
                unit = row[rule["unit_column"]]
                if unit not in rule["units"]:
                    new, status, ops = "", "unknown_unit", []
                else:
                    new, status, ops = convert(raw, {**rule, **rule["units"][unit]})
                    if status == "ok":
                        col = rule["unit_column"]
                        if (
                            col in ruleset
                            or sum(
                                sub.get("unit_column") == col
                                for sub in ruleset.values()
                            )
                            != 1
                        ):
                            raise ValueError("split shared unit columns first")
                        target[col] = rule["target_unit"]
                        counts["unit_label"] += 1
                        log.append(
                            dict(
                                record=i,
                                column=col,
                                raw=unit,
                                value=target[col],
                                status="unit_label",
                                steps=["unit_map"],
                                source=rule["source"],
                            )
                        )
            else:
                new, status, ops = convert(raw, rule)
            target[k] = new
            counts[status] += 1
            log.append(
                dict(
                    record=i,
                    column=k,
                    raw=raw,
                    value=new,
                    status=status,
                    steps=ops,
                    source=rule["source"],
                    target_unit=rule.get("target_unit"),
                )
            )
        if keys:
            duplicates[tuple(target[k] for k in keys)].append(i)
        clean.append(target)
    with (out / "clean.csv").open("w", newline="", encoding="utf8") as f:
        w = csv.DictWriter(f, fieldnames=header)
        w.writeheader()
        w.writerows(clean)
    (out / "cells.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in log)
    )
    with (out / "clean.csv").open(newline="") as f:
        check = list(csv.DictReader(f))
    assert check == clean and len(check) == len(rows)
    audit = [json.loads(x) for x in (out / "cells.jsonl").read_text().splitlines()]
    assert Counter(a["status"] for a in audit) == counts
    for a in audit:
        i = a["record"] - 2
        assert (
            check[i][a["column"]] == a["value"]
            and rows[i][header.index(a["column"])] == a["raw"]
        )
    report = dict(
        rows=len(rows),
        cells=len(log),
        changed_records=len({a["record"] for a in log if a["value"] != a["raw"]}),
        status=counts,
        changed=sum(a["value"] != a["raw"] for a in log),
        key_review=[
            dict(key=k, records=v)
            for k, v in duplicates.items()
            if len(v) > 1 or not all(k)
        ],
        sha256=hashlib.sha256(file.read_bytes()).hexdigest(),
        rules_sha256=hashlib.sha256(rules.read_bytes()).hexdigest(),
    )
    (out / "qc.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
    verify_report(file, rules, out)
    print(report)


def verify_report(file, rules, out):
    cfg = json.loads(rules.read_text())
    with file.open(encoding=cfg.get("encoding", "utf-8-sig"), newline="") as f:
        records = list(csv.DictReader(f, delimiter=cfg.get("delimiter", ",")))
    with (out / "clean.csv").open(encoding="utf-8", newline="") as f:
        final = list(csv.DictReader(f))
    meta = json.loads((out / "qc.json").read_text())
    events = [json.loads(s) for s in (out / "cells.jsonl").read_text().splitlines()]
    if len(records) != len(final) or any(
        r.keys() != s.keys() for r, s in zip(records, final)
    ):
        raise ValueError("row or schema mismatch")
    actual = {
        (i, k)
        for i, (r, s) in enumerate(zip(records, final), 2)
        for k in r
        if r[k] != s[k]
    }
    observed = {(a["record"], a["column"]) for a in events if a["value"] != a["raw"]}
    if actual != observed or len({(a["record"], a["column"]) for a in events}) != len(
        events
    ):
        raise ValueError("unaudited or duplicate change")
    for a in events:
        i = a["record"] - 2
        if (
            not 0 <= i < len(records)
            or records[i][a["column"]] != a["raw"]
            or final[i][a["column"]] != a["value"]
        ):
            raise ValueError("audit data mismatch")
    expected = dict(
        rows=len(records),
        cells=len(events),
        changed=len(actual),
        changed_records=len({i for i, k in actual}),
        status=dict(Counter(a["status"] for a in events)),
        sha256=hashlib.sha256(file.read_bytes()).hexdigest(),
        rules_sha256=hashlib.sha256(rules.read_bytes()).hexdigest(),
    )
    for k, v in expected.items():
        if meta.get(k) != v:
            raise ValueError("invalid report field " + k)
    return expected


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
