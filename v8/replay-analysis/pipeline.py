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
from contract import parse, digest, checked_plan, PlanError, verify_links
from source import load, missing_test, numeric_at, location


class NoGroupMeans(ValueError):
    """The table remains interpretable, even when no plot can be made."""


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


def reference(stats, zero):
    means = [r["mean"] for r in stats if r["n"]]
    if zero or not means:
        return 0.0
    floor = min(means)
    span = max(means) - floor
    ceiling = max(means)
    if span > 0 and (floor > 0 or ceiling < 0) and min(abs(floor), abs(ceiling)) > span*10000:
        return floor
    return 0.0


def mean_axis(metric, unit, origin):
    text = _axis(metric, unit)
    if origin:
        text = f"Mean of {metric} − ({origin!r}) ({unit})"
    return text


def chart(stats, unit, d, metric="value", plan_zero=False, show_missing=False):
    valid = [r for r in stats if r["n"]]
    if not valid:
        raise NoGroupMeans("no finite group means")
    with plt.rc_context({"svg.fonttype":"none", "svg.hashsalt":"mean",
                         "text.parse_math":False, "font.family":["DejaVu Sans","Noto Sans CJK JP"]}):
        fig, ax = plt.subplots(figsize=(6, 1.4+.43*len(valid)), layout="constrained")
        try:
            origin = reference(stats, plan_zero)
            for i, r in enumerate(valid):
                ax.plot(r["mean"] - origin, i, "D", color="#136e76", gid=f"mean{i}")
            # A reference origin avoids implying a positive change for negative means.
            if not origin and (min(r["mean"] for r in valid) <= 0 or plan_zero):
                ax.axvline(0, lw=1, color="#60666e", gid="zero_reference", zorder=1.7)
            ax.set_yticks(range(len(valid)), [_tick(r) for r in valid])
            ax.set_ylim(len(valid)-.5, -.5)
            absent = [str(r["group"]) for r in stats if not r["n"]]
            if absent and show_missing:
                ax.set_title("No observations (n=0) — "+", ".join(absent),fontsize=9).set_gid("no_data")
            ax.set_xlabel(mean_axis(metric, unit, origin)).set_gid("measure_label")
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
                                    origin=origin, zero=plan_zero, xlim=list(ax.get_xlim()), size=list(fig.get_size_inches()*72)))
            fig.savefig(d/"means.svg", metadata={"Date":None})
            with plt.rc_context({"svg.fonttype":"path"}):
                fig.savefig(d/"means-portable.svg", metadata={"Date":None})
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
    portable = ET.parse(d/"means-portable.svg")
    if portable.find(".//{*}text") is not None or portable.getroot().get("viewBox") != svg.getroot().get("viewBox"):
        return False
    glyphs = {p.get("id") for p in portable.findall(".//{*}path") if p.get("id")}
    for el in portable.findall(".//{*}use"):
        if el.get("{http://www.w3.org/1999/xlink}href", "")[1:] not in glyphs:
            return False

    def text_at(gid):
        nodes = svg.findall(f".//{{*}}g[@id='{gid}']//{{*}}text")
        return "".join(nodes[0].itertext()) if len(nodes) == 1 else None
    axis_info = parse(d/"axis.json")
    origin = reference(stats, axis_info["zero"])
    if axis_info["origin"] != origin:
        return False
    if metric is not None:
        remaining = mean_axis(metric, unit, origin)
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
    means = [r["mean"] - origin for r in valid]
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
        alternate = portable.find(f".//{{*}}g[@id='mean{i}']//{{*}}use")
        if alternate is None or any(mark.get(v) != alternate.get(v) for v in ("x", "y")):
            return False
        x = (float(mark.get("x")) / obj["size"][0] - x0)/w
        y = (1-float(mark.get("y")) / obj["size"][1] - y0)/h
        if abs(x-(expected-lo)/(hi-lo)) > 1e-6 or abs(y-(1-(i+.5)/len(means))) > 1e-6:
            return False
    return True


def label(value):
    return html.escape(_text(value)).replace("|","&#124;").replace("*","&#42;").replace("_","&#95;")


def distinct_values(stats):
    values = {s[k] for s in stats for k in ("mean", "sd") if s[k] is not None}
    buckets = defaultdict(set)
    for x in values:
        buckets[format(x, ".6g")].add(x)
    return {x: repr(x) if len(buckets[format(x, ".6g")]) > 1 else format(x, ".6g") for x in values}


def render(stats, plan, extra=None, command=None, flow=None):
    basis = label(plan["basis"])
    n = sum(r["n"] for r in stats)
    missing = sum(r["missing"] for r in stats)
    origin = reference(stats, plan.get("show_zero") is True)
    special = any(v != format(x, ".6g") for x,v in distinct_values(stats).items())
    display = ("Six significant digits unless that would merge distinct values. "
               "Extra digits preserve computed differences, not measurement precision."
               if special else "The table uses six significant digits.")
    lines = [_heading(plan), "",
             f"Basis — {basis}. {n} measured observations, {missing} missing.",
             "Each observation contributes once. Means exclude missing values.",
             display + " See the [full estimates](../analysis/stats.json).",
             "", "| Group | Observed | Missing | Mean | Sample SD |", "|---|---:|---:|---:|---:|"]
    text_for = distinct_values(stats)
    fmt = lambda x: "—" if x is None else text_for[x]
    for r in stats:
        lines.append(f"| {label(str(r['group']))} | {r['n']} | {r['missing']} | {fmt(r['mean'])} | {fmt(r['sd'])} |")
    lines.extend(["", "![Group means](../plots/means.png)", "",
                  "Diamonds show arithmetic means. Groups with no measurements stay in the table.",
                  "A dash marks an unavailable estimate. Sample SD requires two or more observations.",
                  "Descriptive summaries alone do not establish causality or population differences.",
                  "", "[Join and exclusion checks](../clean/qc.json)"])
    if origin:
        lines.extend(["", f"The horizontal axis shows mean minus ({origin!r}) {label(plan['unit'])}. "
                     "This reference is the smallest observed group mean. "
                     "Add it back to read the absolute means in the table."])
    if n:
        lines.extend(["", "[Editable labels](../plots/means.svg) · "
                      "[Outlined labels for sharing](../plots/means-portable.svg)"])
    if not n:
        lines.remove("![Group means](../plots/means.png)")
        lines[lines.index("Diamonds show arithmetic means. Groups with no measurements stay in the table.")] = (
            "No observed values in any group. Means and sample SD are unavailable. "
            "No plot was produced. Review missing codes and collection records.")
    if plan.get("mode")=="grouped":
        removed = len(flow["duplicates"])
        lines.extend(["", "## Sample flow", "",
                      f"{flow['n_left']} source records, {removed} exact duplicate{'s' if removed != 1 else ''} excluded, "
                      f"{flow['n_out']} unique samples, {missing} missing, {n} observed.",
                      "[Raw rows](../ingest/fact.json), [observed samples](../clean/observed.json) "
                      "and [excluded records](../clean/excluded.json)."])
        if flow["mirror_checked"]:
            lines.append("The second source matched the same samples, values and multiplicities. It was not appended.")
    if extra:
        from options import describe_extra
        lines.extend(["", *describe_extra(extra)])
    if command:
        lines.extend(["", "## Reproduce in a fresh work directory", "", "~~~sh", command, "~~~"])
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
    text_for = distinct_values(stats)
    for fields, r in zip(rows, stats):
        g, n_cell, missing_cell, mean, sd = [v.strip() for v in fields]
        if (g, int(n_cell), int(missing_cell)) != (label(str(r["group"])).strip(), r["n"], r["missing"]):
            return False
        for shown, expected in [(mean, r["mean"]), (sd, r["sd"])]:
            if expected is None:
                if shown != "—":
                    return False
            elif shown != text_for[expected]:
                return False
    if not n:
        return "No observed values" in text and "../plots/" not in text
    return "](../plots/means.png)" in text


def execute(plan_file, source, out):
    plan_file, source = Path(plan_file), Path(source).resolve()
    try:
        plan = checked_plan(plan_file, source)
    except PlanError as exc:
        # Only a rejected plan has this stage. Bind the bytes and available evidence,
        # without claiming to have loaded the data or inventing unavailable inputs.
        failure = Run(out, __file__, dict(plan_sha256=digest(plan_file)))
        deps = [plan_file, Path(__file__).with_name("contract.py"), Path(__file__).with_name("chain.py")]
        deps += sorted(p for p in source.rglob("*") if p.is_file())
        def stop(d):
            raise exc
        failure.step("plan", deps, stop, lambda d: False)
        raise
    is_missing = missing_test(plan["missing"])
    run = Run(out, __file__, dict(plan=plan, matplotlib=matplotlib.__version__,
                                 python=platform.python_version()))
    mode = plan.get("mode","lookup")
    if mode not in ("lookup","grouped"):
        raise ValueError("unknown table mode")
    direct = mode=="grouped"
    if direct and "lookup" in plan or not direct and ("mirror" in plan or "remove_exact" in plan):
        raise ValueError("conflicting table declarations")
    roles = {"fact":("id","key","value"), "lookup":("key","group")}
    if direct:
        roles = {"fact":("id","group","value")}
        if "locator" in plan["fact"]["columns"]:
            roles["fact"] += ("locator",)
        if "mirror" in plan:
            roles["mirror"] = ("id","group","value")
    extra = any(k in plan for k in ("sensitivity","inference","verify_sql"))
    if direct or extra:
        from options import direct_rows, secondary
    files = {k:(source / plan[k]["file"]).resolve() for k in roles
             if isinstance(plan.get(k),dict) and isinstance(plan[k].get("file"),str) and plan[k]["file"].strip()}
    if any(source not in f.parents for f in files.values()):
        raise ValueError("source outside input")

    references = plan.get("reference_files", [])
    if not isinstance(references, list) or any(
            not isinstance(v, str) or not v.strip() or Path(v).is_absolute()
            for v in references):
        raise ValueError("require a list of relative reference files")
    evidence = [(source / v).resolve() for v in references]
    if any(source not in p.parents for p in evidence):
        raise ValueError("outside reference file")

    def ingest(d):
        if roles.keys() != files.keys():
            raise ValueError(f"Missing file declaration for {sorted(roles.keys()-files.keys())}. "
                             "Correct the plan and rerun in a fresh directory.")
        for ref in evidence:
            if not ref.stat().st_size:
                raise ValueError(f"Empty reference file {ref.name}. Restore the dictionary and rerun.")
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
    if direct or extra:
        paths.append(Path(__file__).with_name("options.py"))
    a = run.step("ingest", [plan_file, *files.values(), *paths, *evidence], ingest, aligned)
    facts, dim = a/"fact.json", a/"lookup.json"

    def clean(d):
        raw = parse(facts)
        observations = raw["mapped"]
        if direct:
            if len({type(r["id"]) for r in observations}) != 1:
                raise ValueError("observation id type differs across rows")
            _groups(observations)
            mirror = parse(a/"mirror.json") if "mirror" in roles else None
            rows, qc = direct_rows(raw,mirror,plan,source,evidence,is_missing)
            save(d/"rows.json", rows)
            save(d/"qc.json", qc)
            observed = [r for r in rows if r["value"] is not None]
            excluded = {v["excluded"]:"exact duplicate" for v in qc["duplicates"]}
            excluded.update({v:"declared missing" for v in qc["missing_records"]})
            save(d/"observed.json",observed)
            save(d/"excluded.json",[dict(source_record=i,reason=excluded[i],raw=record)
                  for i,record in enumerate(parse(facts)["raw"],1) if i in excluded])
            return
        categories = parse(dim)["mapped"]
        if len({type(r["id"]) for r in observations}) != 1:
            raise ValueError("observation id type differs across rows")
        _groups(categories)
        meta = parse(dim)["meta"]
        def locate(i,row):
            return dict(location(plan["fact"],raw["meta"],i,row,"key"),
                        lookup_file=plan["lookup"]["file"], lookup_field=plan["lookup"]["columns"]["key"])
        rows, qc = left_lookup(observations, categories, ["key"], ["group"], locate=locate,
                               locations=meta.get("csv_first_lines"), table=meta["file"])
        _groups(rows)
        positions = {row["key"]: j for j, row in enumerate(categories, 1)}
        seen, missing = {}, []
        for ix, r in enumerate(rows, 1):
            key = r["id"]
            if type(key) not in (str,int) or not str(key).strip() or key in seen:
                info = location(plan["fact"], raw["meta"], ix, r, "id")
                if type(key) in (str,int) and key in seen:
                    j = seen[key]
                    info["first_seen"] = location(plan["fact"], raw["meta"], j, observations[j-1], "id")
                info["action"] = ("Verify the source identifier and observation grain. "
                                  "Resolve duplicates with source evidence before rerunning.")
                raise ValueError("invalid or duplicate observation id " + json.dumps(info, ensure_ascii=False))
            seen[key] = ix
            original = r["value"]
            pos = positions[r["key"]]
            r.update(raw=original, source_record=ix, lookup_record=pos)
            for attr, obj, idx in (("source_csv_line", raw["meta"], ix), ("lookup_csv_line", meta, pos)):
                if obj.get("csv_first_lines"):
                    r[attr] = obj["csv_first_lines"][idx-1]
            if is_missing(original):
                missing.append(ix)
                r["value"] = None
            else:
                r["value"] = numeric_at(r,ix,plan["fact"],raw["meta"])
        save(d/"rows.json",rows)
        save(d/"qc.json",dict(qc,missing_records=missing))
    def checked(d):
        data, qc = parse(d/"rows.json"), parse(d/"qc.json")
        if direct:
            kept = parse(d/"observed.json")
            dropped = parse(d/"excluded.json")
            seq = [r["source_record"] for r in kept+dropped]
            if sorted(seq)!=list(range(1,qc["n_left"]+1)) or kept!=[r for r in data if r["value"] is not None]:
                return False
        else:
            verify_links(parse(facts), parse(dim), data, qc, is_missing)
        return (len(data) == len(parse(facts)["raw"])-len(qc.get("duplicates",[])) == qc["n_out"] and
                sum(r["value"] is None for r in data) == len(qc["missing_records"]))
    inputs = [a/(k+".json") for k in roles]
    if direct:
        inputs.extend([plan_file,*evidence])
    b = run.step("clean", inputs, clean, checked)
    rows = b/"rows.json"

    def compute(d):
        data = parse(rows)
        stats = aggregate(data)
        save(d/"stats.json",stats)
        if extra:
            save(d/"extras.json",secondary(plan,data,stats,source,evidence,files["fact"]))
    def reconcile(d):
        data, stats = parse(rows), parse(d/"stats.json")
        _groups(stats)
        if extra and parse(d/"extras.json") != secondary(plan,data,stats,source,evidence,files["fact"]):
            return False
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
    analysis_deps = [rows]
    if extra:
        analysis_deps.extend([plan_file,*evidence,files["fact"]])
        if "inference" in plan and (source/"case.json").is_file():
            analysis_deps.append(source/"case.json")
    c = run.step("analysis", analysis_deps, compute, reconcile)
    summary = c/"stats.json"
    metric, unit = _metric(plan), plan["unit"]
    aux = [c/"extras.json"] if (c/"extras.json").is_file() else []
    def extras():
        return parse(c/"extras.json") if extra else None
    import shlex
    # The plan is a required replay input, including the exact table, query and mapping.
    command = shlex.join(["python3", "-B", str(Path(__file__).resolve()),
                          str(plan_file.resolve()), str(source), "replay-output"])
    def content(ref):
        return render(ref,plan,extras(),command,parse(b/"qc.json"))
    if direct:
        aux.extend([facts,b/"observed.json",b/"excluded.json"])
    def recover_table(exc):
        if not isinstance(exc, NoGroupMeans):
            return None
        import tempfile
        from contract import digest
        tmp = Path(tempfile.mkdtemp(dir=run.root, prefix="pending-"))
        ref = parse(summary)
        file = tmp/"report.md"
        file.write_text(content(ref))
        if any(s["n"] for s in ref) or not read_report(file.read_text(), ref, plan):
            raise ValueError("invalid no-data report")
        dest = run.root/"report"/"report.md"
        tmp.rename(dest.parent)
        deps = [summary, plan_file, b/"qc.json", *aux]
        run.sealed[dest.resolve()] = digest(dest)
        return dict(reason=str(exc), inputs={str(p.resolve()):digest(p) for p in deps},
                    outputs={"report/report.md":digest(dest)})

    graph = run.step("plots", [summary, plan_file],
                     lambda d:chart(parse(summary),unit,d,metric,plan.get("show_zero") is True,plan.get("show_missing") is True),
                     lambda d:verify_plot(parse(summary),d,metric,unit), recovery=recover_table)

    def report(d):
        (d/"report.md").write_text(content(parse(summary)))
    def verify(d):
        text = (d/"report.md").read_text()
        stats = parse(summary)
        return (read_report(text,stats,plan) and text == content(stats)
                and verify_plot(stats,graph,metric,unit))
    run.step("report", [summary, plan_file, b/"qc.json", graph/"means.png", graph/"means.svg",
                        graph/"axis.json", graph/"means-portable.svg", *aux], report, verify)
    run.audit()
    return run


if __name__ == "__main__":
    execute(*sys.argv[1:])
