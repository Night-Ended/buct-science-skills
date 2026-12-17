"""python pipeline.py plan.json input_directory new_output_directory"""
import json
import html
import re
import math
import sys
import statistics
import platform
from pathlib import Path
import warnings
from collections import defaultdict, Counter
import matplotlib
matplotlib.use("Agg")
from matplotlib import pyplot as plt
from PIL import Image
from chain import Run, left_lookup
from contract import parse, digest
from source import load, missing_test, measurement


def save(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, allow_nan=False, indent=2))


def canonical(rows, spec, required, plan):
    mapping = spec["columns"]
    if not rows or not set(required) <= set(mapping) or set(mapping)-set(required)-{"unit", "basis"}:
        raise ValueError("empty table or incomplete column map")
    if set(mapping.values()) != set(rows[0]) or len(mapping) != len(rows[0]):
        raise ValueError("schema drift: verify source names and projection")
    if not spec["source"].strip():
        raise ValueError("cite the mapping")
    result = []
    for r in rows:
        record = {k: r[v] for k, v in mapping.items()}
        for k in ("unit", "basis"):
            if not plan[k].strip() or spec[k] != plan[k] or record.get(k, spec[k]) != plan[k]:
                raise ValueError("conflicting " + k)
        result.append({k: record[k] for k in required})
    return result


def _text(value):
    if not isinstance(value, str) or not value.strip() or any(ord(c) < 32 for c in value):
        raise ValueError("require nonempty single-line labels")
    return value


def _groups(rows):
    # Reject bool and numeric coercions before dict lookup (True == 1 == 1.0).
    kinds = {type(r["group"]) for r in rows}
    if len(kinds) != 1 or not kinds <= {str, int}:
        raise ValueError("require group labels of one type, integer or text")
    displayed = {}
    for row in rows:
        raw = _text(str(row["group"]))
        key = " ".join(raw.split())
        if displayed.setdefault(key, raw) != raw:
            raise ValueError("ambiguous group labels after whitespace rendering")


def _metric(plan):
    if "metric" in plan:
        return _text(plan["metric"])
    return _text(plan["fact"]["columns"]["value"])


def _axis(metric, unit):
    return f"Arithmetic mean of {_text(metric)} ({_text(unit)})"


def _tick(row):
    return f"{row['group']}   n={row['n']}"


def _heading(plan):
    return f"# Observed group means of {label(_metric(plan))} ({label(plan['unit'])})"


def aggregate(rows):
    rows = list(rows)
    _groups(rows)
    groups = defaultdict(list)
    for r in rows:
        groups[r["group"]].append(r["value"])
    result = []
    for group, vals in sorted(groups.items()):
        xs = [x for x in vals if x is not None]
        result.append(dict(group=group, n=len(xs), missing=len(vals)-len(xs),
                           mean=statistics.mean(xs) if xs else None,
                           sd=statistics.stdev(xs) if len(xs)>1 else None))
    return result


def _wrap_axis(ax, fig, renderer):
    label = ax.xaxis.label
    width = min(.92 * ax.bbox.width, .86 * fig.bbox.width)
    if label.get_window_extent(renderer).width <= width:
        return
    def measure(s):
        return renderer.get_text_width_height_descent(s, label.get_fontproperties(), False)[0]
    # Keep Latin words and the unit intact. Allow breaks between CJK characters.
    text = label.get_text()
    tokens = re.findall(r"\s+|[一-鿿]|[^\s一-鿿]+", text)
    lines, current = [], ""
    for token in tokens:
        if measure(current + token) > width and token.strip():
            if not current.strip() or measure(token) > width:
                raise ValueError("axis token too wide; check the source name")
            lines.append(current.rstrip())
            current = token
        else:
            current += token
    lines.append(current.rstrip())
    if len(lines)>4:
        raise ValueError("axis needs more than four lines; redesign plot")
    label.set_text("\n".join(lines))
    # Preserve room for each statistical row.
    fig.set_figheight(fig.get_figheight()+.21*(len(lines)-1))
    fig.canvas.draw()


def chart(stats, unit, d, metric="value"):
    valid = [r for r in stats if r["n"]]
    if not valid:
        raise ValueError("no finite group means")
    with plt.rc_context({"svg.fonttype":"none", "svg.hashsalt":"mean",
                         "text.parse_math":False, "font.family":["DejaVu Sans","Noto Sans CJK JP"]}):
        fig, ax = plt.subplots(figsize=(6, 1.4+.43*len(valid)), layout="constrained")
        try:
            for i, r in enumerate(valid):
                ax.plot(r["mean"], i, "D", color="#136e76", gid=f"mean{i}")
            ax.set_yticks(range(len(valid)), [_tick(r) for r in valid])
            ax.set_ylim(len(valid)-.5, -.5)
            ax.set_xlabel(_axis(metric, unit)).set_gid("measure_label")
            ax.spines[["top","right","left"]].set_visible(False)
            ax.grid(axis="x", color="#dfe5e5")
            with warnings.catch_warnings():
                warnings.filterwarnings("error", message=r"Glyph .* missing from font.*")
                fig.canvas.draw()
                _wrap_axis(ax,fig,fig.canvas.get_renderer())
            renderer = fig.canvas.get_renderer()
            # Tight layout may ignore the length of the x-axis title. Check the
            # rendered label itself, including both ends, before committing.
            boxes = [ax.get_tightbbox(renderer), ax.xaxis.label.get_window_extent(renderer)]
            if not all(fig.bbox.contains(*pt) for box in boxes for pt in box.get_points()):
                raise ValueError("labels outside page; shorten or wrap using the dictionary")
            if ax.bbox.width < fig.bbox.width*.42:
                raise ValueError("labels too wide; redesign plot")
            fig.set_layout_engine("none")
            save(d/"axis.json",dict(box=list(ax.get_position().bounds),
                                    xlim=list(ax.get_xlim()), size=list(fig.get_size_inches()*72)))
            fig.savefig(d/"means.svg", metadata={"Date":None})
            fig.savefig(d/"means.png", dpi=300)
        finally:
            plt.close(fig)


def verify_plot(stats, d, metric=None, unit=None):
    import xml.etree.ElementTree as ET
    with Image.open(d/"means.png") as im:
        im.load()
        if im.width != 1800:
            return False
        import numpy as np
        # Read the opaque cores of the teal diamonds from the rendered PNG.
        width, height = im.size
        pixels = np.asarray(im.convert("RGB"))
        ys, xs = np.nonzero(np.all(pixels == [19, 110, 118], axis=2))
    svg = ET.parse(d/"means.svg")
    def text_at(gid):
        nodes = svg.findall(f".//{{*}}g[@id='{gid}']//{{*}}text")
        return "".join(nodes[0].itertext()) if len(nodes) == 1 else None
    if metric is not None:
        remaining = _axis(metric, unit)
        parts = svg.findall(".//{*}g[@id='measure_label']//{*}text")
        if not 1 <= len(parts) <= 4:
            return False
        for i, part in enumerate(parts):
            line = "".join(part.itertext())
            if i:
                remaining = remaining.lstrip()
            if not line or not remaining.startswith(line):
                return False
            remaining = remaining[len(line):]
        if remaining:
            return False
    valid = [r for r in stats if r["n"]]
    for i, r in enumerate(valid, 1):
        if text_at(f"ytick_{i}") != _tick(r):
            return False
    obj = parse(d/"axis.json")
    x0, y0, w, h = obj["box"]
    lo, hi = obj["xlim"]
    means = [r["mean"] for r in valid]
    if not means or abs(obj["size"][1] * 300/72 - height) > 1:
        return False
    step = h * height / len(means)
    row = np.floor(((ys+.5) - height*(1-y0-h))/step).astype(int)
    if np.any((row < 0) | (row >= len(means))):
        return False
    for i, expected in enumerate(means):
        center_x = width * (x0+w*(expected-lo)/(hi-lo))
        center_y = height * (1-y0-h) + (i+.5)*step
        mask = row == i
        if (mask.sum() < 20 or abs((xs[mask]+.5).mean()-center_x) > 2 or
                abs((ys[mask]+.5).mean()-center_y) > 2 or
                np.max(abs(xs[mask]+.5-center_x)) > 24 or np.max(abs(ys[mask]+.5-center_y)) > 24):
            return False
        mark = svg.find(f".//{{*}}g[@id='mean{i}']//{{*}}use")
        x = (float(mark.get("x")) / obj["size"][0] - x0)/w
        y = (1-float(mark.get("y")) / obj["size"][1] - y0)/h
        if abs(x-(expected-lo)/(hi-lo)) > 1e-6 or abs(y-(1-(i+.5)/len(means))) > 1e-6:
            return False
    return True


def label(value):
    return html.escape(_text(value)).replace("|","&#124;").replace("*","&#42;").replace("_","&#95;")


def render(stats, plan):
    basis = label(plan["basis"])
    n = sum(r["n"] for r in stats)
    missing = sum(r["missing"] for r in stats)
    lines = [_heading(plan), "",
             f"Basis — {basis}. {n} measured observations, {missing} missing.",
             "Each observation contributes once. Means exclude missing values.",
             "The table uses six significant digits. See the [full estimates](../analysis/stats.json).",
             "", "| Group | Observed | Missing | Mean | Sample SD |", "|---|---:|---:|---:|---:|"]
    fmt = lambda x: "—" if x is None else format(x,".6g")
    for r in stats:
        lines.append(f"| {label(str(r['group']))} | {r['n']} | {r['missing']} | {fmt(r['mean'])} | {fmt(r['sd'])} |")
    lines.extend(["", "![Group means](../plots/means.png)", "",
                  "Diamonds show arithmetic means. Groups with no measurements stay in the table.",
                  "A dash marks an unavailable estimate. Sample SD requires two or more observations.",
                  "These descriptive summaries do not establish causality or population differences.",
                  "", "[Join and exclusion checks](../clean/qc.json)"])
    return "\n".join(lines)+"\n"


def read_report(text, stats, plan=None):
    if plan is not None and not text.startswith(_heading(plan)+"\n"):
        return False
    n = sum(r["n"] for r in stats)
    missing = sum(r["missing"] for r in stats)
    total = f"{n} measured observations, {missing} missing."
    if plan is not None and text.splitlines().count(f"Basis — {label(plan['basis'])}. {total}") != 1:
        return False
    rows = [x.split("|")[1:-1] for x in text.splitlines() if x.startswith("| ")][1:]
    if len(rows) != len(stats):
        return False
    for fields, r in zip(rows, stats):
        g, n, missing, mean, sd = [v.strip() for v in fields]
        if (g, int(n), int(missing)) != (label(str(r["group"])).strip(), r["n"], r["missing"]):
            return False
        for shown, expected in [(mean, r["mean"]), (sd, r["sd"])]:
            if expected is None:
                if shown != "—":
                    return False
            elif float(shown) != float(f"{expected:.6g}"):
                return False
    return "](../plots/means.png)" in text


def execute(plan_file, source, out):
    plan_file, source = Path(plan_file), Path(source).resolve()
    plan = parse(plan_file)
    if not isinstance(plan["missing"], list) or any(isinstance(x, bool) for x in plan["missing"]):
        raise ValueError("explicit missing code list required")
    is_missing = missing_test(plan["missing"])
    run = Run(out, __file__, dict(plan=plan, matplotlib=matplotlib.__version__,
                                 python=platform.python_version()))
    roles = {"fact":("id","key","value"), "lookup":("key","group")}
    files = {k:(source / plan[k]["file"]).resolve() for k in roles}
    if any(source not in f.parents for f in files.values()):
        raise ValueError("source outside input")

    references = plan.get("reference_files", [])
    if not isinstance(references, list) or any(
            not isinstance(v, str) or not v.strip() or Path(v).is_absolute()
            for v in references):
        raise ValueError("require a list of relative reference files")
    evidence = [(source / v).resolve() for v in references]
    if any(source not in p.parents or not p.is_file() or not p.stat().st_size for p in evidence):
        raise ValueError("missing, empty or outside reference file")

    def ingest(d):
        for k, required in roles.items():
            spec = plan[k]
            raw, meta = load(files[k], spec.get("sql"), spec.get("params", []),
                             spec.get("delimiter", ","))
            save(d/(k+".json"), dict(raw=raw, meta=meta,
                                     mapped=canonical(raw, spec, required, plan)))
    def aligned(d):
        for k in roles:
            data = parse(d/(k+".json"))
            if (data["meta"]["sha256"] != digest(files[k]) or
                    len(data["mapped"]) != len(data["raw"]) or not data["mapped"]):
                return False
        return True
    paths = [Path(__file__).with_name(k+".py") for k in ("source","contract","chain")]
    a = run.step("ingest", [plan_file, *files.values(), *paths, *evidence], ingest, aligned)
    facts, dim = a/"fact.json", a/"lookup.json"

    def clean(d):
        observations = parse(facts)["mapped"]
        categories = parse(dim)["mapped"]
        if len({type(r["id"]) for r in observations}) != 1:
            raise ValueError("observation id type differs across rows")
        _groups(categories)
        rows, qc = left_lookup(observations, categories, ["key"], ["group"])
        _groups(rows)
        seen, missing = set(), []
        for ix, r in enumerate(rows, 1):
            key = r["id"]
            if type(key) not in (str,int) or not str(key).strip() or key in seen:
                raise ValueError("invalid or duplicate observation id")
            seen.add(key)
            original = r["value"]
            r.update(raw=original, source_record=ix)
            if is_missing(original):
                missing.append(ix)
                r["value"] = None
            else:
                r["value"] = measurement(original)
        save(d/"rows.json",rows)
        save(d/"qc.json",dict(qc,missing_records=missing))
    def checked(d):
        data, qc = parse(d/"rows.json"), parse(d/"qc.json")
        return (len(data) == len(parse(facts)["raw"]) == qc["n_out"] and
                sum(r["value"] is None for r in data) == len(qc["missing_records"]))
    b = run.step("clean", [facts, dim], clean, checked)
    rows = b/"rows.json"

    def compute(d):
        save(d/"stats.json",aggregate(parse(rows)))
    def reconcile(d):
        data, stats = parse(rows), parse(d/"stats.json")
        _groups(stats)
        if type(stats[0]["group"]) is not type(data[0]["group"]):
            return False
        if len({s["group"] for s in stats}) != len(stats):
            return False
        if Counter(x["group"] for x in data) != {s["group"]:s["n"]+s["missing"] for s in stats}:
            return False
        for s in stats:
            xs = [x["value"] for x in data if x["group"] == s["group"] and x["value"] is not None]
            if len(xs) != s["n"] or type(s["n"]) is not int or type(s["missing"]) is not int:
                return False
            for name, expected in (("mean", math.fsum(xs)/len(xs) if xs else None),
                                   ("sd", statistics.stdev(xs) if len(xs)>1 else None)):
                measured = s[name]
                if expected is None:
                    if measured is not None:
                        return False
                elif type(measured) not in (int,float) or not math.isclose(
                        expected, measured, rel_tol=1e-12, abs_tol=1e-12 if name=="mean" else 0.0):
                    return False
        return True
    c = run.step("analysis", [rows], compute, reconcile)
    summary = c/"stats.json"
    metric, unit = _metric(plan), plan["unit"]
    graph = run.step("plots", [summary, plan_file],
                     lambda d:chart(parse(summary),unit,d,metric),
                     lambda d:verify_plot(parse(summary),d,metric,unit))

    def report(d):
        (d/"report.md").write_text(render(parse(summary),plan))
    def verify(d):
        text = (d/"report.md").read_text()
        stats = parse(summary)
        return read_report(text,stats,plan) and verify_plot(stats,graph,metric,unit)
    run.step("report", [summary, plan_file, b/"qc.json", graph/"means.png", graph/"means.svg",
                        graph/"axis.json"], report, verify)
    run.audit()
    return run


if __name__ == "__main__":
    execute(*sys.argv[1:])
