"""python cells.py source.csv rules.json fresh_dir  |  add --verify for replay."""
import csv
import json
import sys
import unicodedata
import re
from decimal import Decimal, InvalidOperation, Inexact, localcontext
from collections import Counter, defaultdict
from pathlib import Path
from contract import parse, digest


def normalize(s, ops):
    if len(set(ops)) != len(ops) or {"decimal_comma", "grouped_comma"} <= set(ops):
        raise ValueError("ambiguous normalization")
    applied = []
    for op in ops:
        if op == "NFKC":
            x = unicodedata.normalize("NFKC", s)
        elif op == "trim":
            x = s.strip()
        elif op == "minus":
            x = s.replace("−", "-")
        elif op == "decimal_comma":
            x = s.replace(",", ".") if re.fullmatch(r"[+-]?\d+,\d+(?:[eE][+-]?\d+)?", s) else s
        elif op == "grouped_comma":
            x = s.replace(",", "") if re.fullmatch(r"[+-]?\d{1,3}(,\d{3})+(\.\d+)?", s) else s
        else:
            raise ValueError(op)
        if x != s:
            applied.append(op)
        s = x
    return s, applied


def number(s):
    s = str(s)
    if len(s) > 150 or not re.fullmatch(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?", s):
        raise InvalidOperation
    x = Decimal(s)
    if not x.is_finite() or abs(x.adjusted()) > 100:
        raise InvalidOperation
    return x


RESERVED = frozenset({"ok","unit_label","qualified","unknown_metric","unknown_unit",
                      "unknown_note","invalid","range_review","suppressed","empty","formula_review","excel_error"})


def numeric_codes(declared, text, canonical=lambda s:s):
    """Match only declared numeric codes, exactly in decimal space."""
    if not isinstance(declared,dict):raise ValueError('numeric_sentinels requires a code map')
    out={}
    for spelling,label in declared.items():
        token=canonical(spelling)
        try:
            if not token.isascii():raise InvalidOperation
            key=number(token)
        except InvalidOperation as exc:
            raise ValueError('invalid numeric sentinel '+spelling) from exc
        if (not isinstance(label,str) or not label.strip() or label!=label.strip()
                or label in RESERVED or out.setdefault(key,label)!=label):
            raise ValueError('conflicting numeric sentinel '+spelling)
    for spelling,label in text.items():
        try:key=number(canonical(spelling))
        except InvalidOperation:continue
        if key in out and out[key]!=label:
            raise ValueError('conflicting text and numeric sentinels '+spelling)
    return out

def sentinel_map(rule):
    ops=rule.get("normalize",[])
    if type(rule.get('ascii_numbers',False)) is not bool:raise ValueError('ascii_numbers requires Boolean')
    if rule.get('ascii_numbers') and 'NFKC' in ops:
        raise ValueError('strict numeric spelling cannot use NFKC')
    result={}
    for key,label in rule.get("sentinels",{}).items():
        if (rule.get("kind","number")=="number" and "NFKC" in ops
                and any(ch.isnumeric() and not ch.isdecimal() for ch in key)):
            raise ValueError("check annotations in missing code")
        k=normalize(key,ops)[0]
        if (not isinstance(label,str) or not label or label!=label.strip() or
                (label in RESERVED and not (k=="" and label=="empty")) or
                (key and not k) or result.setdefault(k,label)!=label):
            raise ValueError("ambiguous normalized missing code")
    if rule.get('numeric_sentinels') and rule.get('kind')=='text':
        raise ValueError('text fields require literal codes')
    numeric_codes(rule.get('numeric_sentinels',{}),result,lambda s:normalize(s,ops)[0])
    return result


def convert(raw, rule, unknown_unit=False):
    # Outside the structured workflow no note scope was provided. Do not turn
    # superscript footnote numbers into measurement digits via compatibility folding.
    if (rule.get("kind","number")=="number" and "NFKC" in rule.get("normalize",[])
            and any(ch.isnumeric() and not ch.isdecimal() for ch in raw)):
        return "", "invalid", ["check_annotation"]
    s, ops = normalize(raw, rule.get("normalize", []))
    codes = sentinel_map(rule)
    if s in codes:
        if not codes[s] or codes[s] == "ok":
            raise ValueError("ambiguous missing code")
        return "", codes[s], ops
    if not s:
        return "", "empty", ops
    if s in rule.get("aliases", {}):
        s = rule["aliases"][s]
        ops.append("dictionary")
        if not s or s in codes:
            raise ValueError("list missing aliases as sentinels")
    if rule.get("kind", "number") == "text":
        return s, "ok", ops
    if rule.get('ascii_numbers') and not re.sub(r'^(?:<=|>=|<|>|≤|≥|~|≈)\s*','',s).isascii():
        return "", "invalid", ops+["require_ascii"]
    if s.startswith(("<", ">", "≤", "≥", "~", "≈")):
        return "", "qualified", ops
    try:
        value = number(s)
    except InvalidOperation:
        return "", "invalid", ops
    numeric=numeric_codes(rule.get('numeric_sentinels',{}),codes,
                          lambda v:normalize(v,rule.get('normalize',[]))[0])
    if value in numeric:
        if 'dictionary' in ops:raise ValueError('list missing aliases as sentinels')
        return "",numeric[value],ops+['numeric_sentinel']
    if unknown_unit:
        return "", "unknown_unit", ops
    if "factor" in rule or "offset" in rule:
        factor = number(rule.get("factor", 1))
        if not factor:
            raise ValueError("zero unit factor")
        with localcontext() as ctx:
            ctx.prec = 800
            ctx.traps[Inexact] = True
            value = value * factor + number(rule.get("offset", 0))
        ops.append("to_target_unit")
    if ("min" in rule and value < number(rule["min"])) or (
        "max" in rule and value > number(rule["max"])
    ):
        return "", "range_review", ops
    return format(value, "f"), "ok", ops


def read(file, encoding="utf-8-sig", delimiter=","):
    with file.open(encoding=encoding, newline="") as f:
        reader = csv.reader(f, delimiter=delimiter, strict=True)
        header = next(reader, [])
        if not header or not all(c.strip() for c in header) or len(set(header)) != len(header):
            raise ValueError("invalid header")
        data, lines = [], []
        prev = reader.line_num
        for r in reader:
            if len(r) != len(header):
                raise ValueError(f"row width at line {prev+1}")
            data.append(dict(zip(header, r)))
            lines.append([prev + 1, reader.line_num])
            prev = reader.line_num
        if not data:
            raise ValueError("empty data")
    return header, data, lines


def compute(file, rules):
    cfg = parse(rules, preserve_literals=True)
    header, rows, lines = read(file, cfg.get("encoding", "utf-8-sig"), cfg.get("delimiter", ","))
    keys = cfg.get("keys", [])
    if not isinstance(keys, list) or len(set(keys)) != len(keys) or set(keys) - set(header):
        raise ValueError("check keys")
    groups = cfg.get("by_metric", {})
    shared = cfg["fields"]
    specific = {k for sub in groups.values() for k in sub}
    if not (specific or shared) or not (specific | set(shared)) <= set(header):
        raise ValueError("unmapped fields")
    if groups and cfg["metric_column"] not in header:
        raise ValueError("metric column")
    if groups and cfg["metric_column"] in (specific | set(shared)):
        raise ValueError("preserve metric column; use metric_normalize for lookup")
    for field in [shared, *groups.values()]:
        for k, rule in field.items():
            if not rule["source"].strip() or rule.get("kind", "number") not in ("text", "number"):
                raise ValueError("invalid source or kind")
            if 'min' in rule and 'max' in rule and number(rule['min']) > number(rule['max']):
                raise ValueError("reversed bounds")
            normalize("", rule.get("normalize", []))
            sentinel_map(rule)
            if "units" in rule:
                col = rule["unit_column"]
                if (col not in header or col in specific | set(shared)
                    or not rule["target_unit"] or rule.get("kind") == "text"):
                    raise ValueError("split unit columns")
                for mapping in rule["units"].values():
                    if set(mapping) - {"factor", "offset"}:
                        raise ValueError("unit map accepts only factor and offset")
    duplicates = defaultdict(list)
    profile = defaultdict(Counter)
    distinctions = defaultdict(Counter)
    clean, events = [], []
    for i, row in enumerate(rows, 2):
        target = row.copy()
        metric = None
        selected = shared.copy()
        if groups:
            metric = row[cfg["metric_column"]]
            if "metric_normalize" in cfg:
                metric, _ = normalize(metric, cfg["metric_normalize"])
            selected.update(groups.get(metric, {}))
            for k in sorted(specific):
                if k not in selected or metric not in groups:
                    selected[k] = None
        units_used = set()
        for k, rule in selected.items():
            raw = row[k]
            base = dict(record=i, lines=lines[i-2], metric=metric,
                        source=rule["source"] if rule else "unmapped metric",
                        metric_raw=row[cfg["metric_column"]] if groups else None)
            unit, unit_steps, unknown = None, [], False
            if not rule:
                new, status, ops = "", "unknown_metric", []
            else:
                if "units" in rule:
                    col = rule["unit_column"]
                    if col in units_used:
                        raise ValueError("split shared unit columns first")
                    units_used.add(col)
                    unit, unit_steps = normalize(row[col], rule.get("unit_normalize", []))
                    unknown = unit not in rule["units"]
                    rule = {**rule, **rule["units"].get(unit, {})}
                new, status, ops = convert(raw, rule, unknown)
                if unit is not None and status == "ok":
                    target[col] = rule["target_unit"]
                    events.append(dict(**base, column=col, raw=row[col], value=target[col],
                                       status="unit_label", steps=unit_steps + ["unit_map"]))
            target[k] = new
            events.append(dict(**base, column=k, raw=raw, value=new, status=status, steps=ops,
                               unit_raw=row[col] if unit is not None else None,
                               unit=unit, unit_steps=unit_steps, unknown_unit=unknown,
                               target_unit=(rule or {}).get("target_unit")))
            stat = profile[(metric, k)]
            stat[status] += 1
            if unit is not None:
                distinctions[(metric, k)][row[col]] += 1
        if keys:
            duplicates[tuple(target[k] for k in keys)].append(i)
        clean.append(target)

    review, kinds = [], []
    for key, indices in duplicates.items():
        blank = not all(x.strip() for x in key)
        if blank or len(indices) > 1:
            review.append(dict(key=list(key), records=indices))
            same = all(rows[i-2] == rows[indices[0]-2] for i in indices)
            kinds.append("missing_key" if blank else "exact" if same else "nonidentical")
    delta = [(i, k) for i, (a, b) in enumerate(zip(rows, clean), 2) for k in header if a[k] != b[k]]
    report = dict(rows=len(rows), cells=len(events), changed=len(delta),
                  changed_records=len({i for i, k in delta}),
                  status=dict(Counter(e["status"] for e in events)),
                  unknown_unit_cells=sum(e.get("unknown_unit", False) for e in events),
                  key_review=review, key_kind=kinds,
                  by_field=[dict(metric=m, column=k, n=c.total(), valid=c["ok"],
                                 unavailable=c.total()-c["ok"], unavailable_rate=(c.total()-c["ok"])/c.total(),
                                 raw_units=dict(distinctions[(m, k)]),
                                 status=dict(c)) for (m, k), c in profile.items()],
                  sha256=digest(file), rules_sha256=digest(rules))
    return header, rows, clean, events, report


def verify_report(file, rules, out):
    header, rows, clean, expected, report = compute(file, rules)
    cols, final, _ = read(out / "clean.csv")
    with (out / "cells.jsonl").open(encoding="utf8") as f:
        audit = [json.loads(line) for line in f]
    if cols != header or clean != final or expected != audit or parse(out / "qc.json") != report:
        raise ValueError("replay mismatch in schema, result, provenance or QC")
    seen = set()
    for e in audit:
        i, k = e["record"] - 2, e["column"]
        if ((i, k) in seen or rows[i][k] != e["raw"] or final[i][k] != e["value"]):
            raise ValueError("cell mismatch")
        seen.add((i, k))
    for i, (a, b) in enumerate(zip(rows, final)):
        if any(a[k] != b[k] and (i, k) not in seen for k in cols):
            raise ValueError("unaudited change")
    return report


def run(file, rules, out):
    header, _, clean, events, report = compute(file, rules)
    out.mkdir(exist_ok=False)
    with (out / "clean.csv").open("w", newline="", encoding="utf8") as f:
        w = csv.DictWriter(f, fieldnames=header)
        w.writeheader()
        w.writerows(clean)
    (out / "cells.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in events))
    (out / "qc.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(verify_report(file, rules, out))


if __name__ == "__main__":
    if sys.argv[1:2] == ["--verify"]:
        print(verify_report(*map(Path, sys.argv[2:])))
    else:
        run(*map(Path, sys.argv[1:]))
