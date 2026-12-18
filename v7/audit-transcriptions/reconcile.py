"""Cross-check row membership from the serialized long-form handoff, without a second cleaning pass."""
from collections import Counter, defaultdict
from decimal import Decimal
import csv
import json


def require(value, why):
    if not value:
        raise ValueError("row reconciliation: " + why)


def disposition(output, columns):
    def load(name):
        with (output / name).open(encoding="utf-8-sig", newline="") as file:
            reader = csv.DictReader(file)
            return reader.fieldnames, list(reader)

    header, all_rows = load("clean.csv")
    projected, kept = load("usable.csv")
    require(projected == header, "column order")
    raw = json.loads((output / "transcribed.json").read_text(encoding="utf8"))
    counts = defaultdict(Counter)
    groups = defaultdict(list)
    point = {}
    value, unit = columns["value"], columns["unit"]
    with (output / "cells.jsonl").open(encoding="utf8") as stream:
        for line in stream:
            event = json.loads(line)
            if event["column"] != value:
                continue
            row = event["record"]
            require(row not in point, "multiple readings for one row")
            point[row] = event
    require(len(raw) == len(all_rows) and set(point) == set(range(2, len(raw) + 2)), "row coverage")
    observed = []
    for i, (original, clean) in enumerate(zip(raw, all_rows), 2):
        e = point[i]
        metric = original[columns["metric"]]
        f = counts[metric]
        f["rows"] += 1
        require(e["metric"] == metric and e["raw"] == original[value]
                and e["unit_raw"] == original[unit] and e["source_ref"] == original[columns["ref"]],
                f"input at row {i}")
        require(clean[value] == e["value"] and clean[columns["metric"]] == metric, f"output at row {i}")
        key = tuple(e["key"])
        require(len(key) == 2 and key[1] == metric, f"key at row {i}")
        groups[key].append(i)
        state, action = e["status"], e["action"]
        if state != "ok":
            require(not clean[value] and clean[unit] == original[unit] and action != "use", f"nonpoint at row {i}")
            continue
        require(clean[value] and clean[unit] == e["target_unit"], f"unit at row {i}")
        f["valid"] += 1
        if action == "use":
            observed.append(clean)
            f["usable"] += 1
            if Decimal(clean[value]).is_zero():
                f["retained_zero"] += 1
        elif action == "copy":
            f["repeat"] += 1
        else:
            require(action == "review" and e["key_kind"] in ("missing", "conflict"), f"disposition at row {i}")
            f[e["key_kind"]] += 1
    for key, ids in groups.items():
        rows = [point[i] for i in ids]
        category = rows[0]["key_kind"]
        if not all(part.strip() for part in key):
            expected = "missing"
        elif len(ids) == 1:
            expected = "unique"
        else:
            require(category in ("exact", "conflict"), "unresolved repeated key")
            expected = category
        for offset, e in enumerate(rows):
            action = ("review" if expected in ("missing", "conflict") else "copy" if offset
                      else "use" if e["status"] == "ok" else "hold")
            require(e["key_kind"] == expected and e["action"] == action, f"group at row {e['record']}")
            if action == "copy":
                require(e["copy_of"] == ids[0], "repeat origin")
    require(kept == observed, "usable membership or order")
    for f in counts.values():
        require(f["valid"] == sum(f[x] for x in ("usable", "repeat", "conflict", "missing")),
                "qualified point denominator")
    return {m: {key: f[key] for key in ("rows", "valid", "usable", "repeat", "conflict", "missing", "retained_zero")}
            for m, f in counts.items()}
