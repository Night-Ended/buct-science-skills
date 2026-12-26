"""Common-scale panels and Pearson contrasts. This file also serves as replay."""
import argparse
import csv
from collections import Counter
from decimal import Decimal, localcontext
from fractions import Fraction as Q
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import tempfile
from xml.etree import ElementTree as ET

FILES = dict(svg="figure.svg", pdf="figure.pdf", png="figure.png",
             statistics="statistics.json", caption="caption.md",
             trace="trace.csv", replay="replay.py")
NUM = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?")
INK, GRID, MUTED = "#162A40", "#D4DEE3", "#375263"
COLORS = ["#006260", "#974522", "#573F86", "#155982", "#8E3053", "#465D16"]
MM = 72 / 25.4


def require(condition, message):
    if not condition:
        raise ValueError(message)


def dump(dst, obj):
    dst.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                   encoding="utf-8")


def unique(obj):
    result = {}
    for k, v in obj:
        require(k not in result, f"duplicate JSON key {k!r}")
        result[k] = v
    return result


def read(path, exact=False):
    return json.loads(path.read_text("utf-8-sig"), object_pairs_hook=unique,
                      parse_float=Decimal if exact else float,
                      parse_constant=lambda x: require(False, f"invalid JSON number {x}"))


def number(v, where):
    s = str(v)
    require(type(v) in (int, float, str, Decimal) and NUM.fullmatch(s),
            f"{where}: invalid decimal {v!r}")
    d = Decimal(s)
    require(len(s) <= 240 and abs(d.adjusted()) <= 350, f"{where}: unsupported precision {s}")
    return Q(d)


def textvalue(s, name, empty=False):
    require(isinstance(s, str) and (s.strip() or empty) and s.isprintable(),
            f"dictionary.json {name}: expected printable text, got {s!r}")
    return s


def inputs(root, case, plan):
    contract = case.get("output_contract")
    if isinstance(contract, list):
        known = set(FILES) | {"case_id","status","output_contract","audit","exceptions"}
        require(set(contract) <= known, "Map extra output fields before running this renderer")
    if isinstance(contract, dict):
        for name, dest in FILES.items():
            target = contract.get(name)
            if isinstance(target, str) and Path(target).suffix:
                require(target == dest, f"Required output differs: {name} -> {target}")

    task = (root / "task.md").read_text("utf-8-sig")
    supplied = root / "dictionary.json"
    if plan is not None:
        require(not os.path.lexists(supplied), "An input dictionary exists. Do not override it.")
        require(plan.is_file(), "No local mapping file")
        supplied = plan
    d = read(supplied, True)
    require(d.get("key_type", "text") in ("text", "integer"), "Unknown key_type")
    require(d.get("group_type", "text") in ("text", "integer"), "Unknown group_type")
    require(d.get("allow_facets", True) is True, "Dictionary does not allow facets")
    for field in ("point_pt", "point_size", "fixed_diameter_pt"):
        require(field not in d, "Use a fixed-diameter renderer for " + field)
    for axis in "xy":
        require(d[axis].get("scale", "linear") == "linear", f"{axis}: need linear scale")
    for k in ("file", "table", "key", "group", "group_label", "title", "source"):
        textvalue(d[k], k)
    require(isinstance(d["levels"], list) and d["levels"], "dictionary.json levels: empty or invalid")
    levels = [textvalue(v, "levels") for v in d["levels"]]
    require(len(set(levels)) == len(levels), "dictionary.json levels: duplicate group")
    require(isinstance(d["missing"], list) and all(
        v is None or type(v) in (int, Decimal, str) for v in d["missing"]),
        "dictionary.json missing: expected array of exact markers")
    axes = {}
    for k in ("x", "y"):
        spec = d[k]
        for name in ("field", "label", "unit"):
            textvalue(spec[name], f"{k}.{name}", name == "unit")
        lim = spec["limits"]
        require(isinstance(lim, list) and len(lim) == 2, f"dictionary.json {k}.limits")
        a, b = [number(t, f"dictionary.json {k}.limits") for t in lim]
        require(b > a, f"dictionary.json {k}.limits must increase: {lim}")
        axes[k] = a, b
    cols = [d["key"], d["group"], d["x"]["field"], d["y"]["field"]]
    require(len(set(cols)) == 4, f"dictionary.json repeated column: {cols}")
    for k in ("width_mm", "height_mm", "dpi"):
        d[k] = float(number(d[k], f"dictionary.json {k}"))
        require(0 < d[k] < math.inf, f"dictionary.json {k} must be positive")
    d["dpi"] = max(300, d["dpi"])
    require(d["width_mm"] * d["height_mm"] * (d["dpi"] / 25.4)**2 <= 60e6,
            "dictionary.json width_mm x height_mm x dpi: PNG exceeds 60 million pixels")
    for origin, rules in [("case.json", case), ("output_contract", case.get("output_contract"))]:
        if not isinstance(rules, dict):
            continue
        for field in ("point_pt", "point_size", "fixed_diameter_pt"):
            require(field not in rules, f"{origin}: fixed point size requires a different renderer")
        for field in ("dpi", "min_dpi"):
            if field in rules:
                require(float(rules[field]) <= d["dpi"], f"{origin} {field} above PNG target")
        for axis in "xy":
            if isinstance(rules.get(axis), dict):
                require(rules[axis].get("scale", "linear") == "linear", f"{origin} {axis}: nonlinear scale")
        for k in ("width_mm", "height_mm", "levels", "table", "group", "key"):
            if k in rules:
                require(rules[k] == d[k], f"{origin} {k} conflicts with dictionary.json")
        for k in ("x", "y"):
            if isinstance(rules.get(k), dict):
                for a in ("field", "limits", "unit"):
                    if a in rules[k]:
                        require(rules[k][a] == d[k][a] if a != "limits" else
                                list(map(Q, map(str, rules[k][a]))) == list(axes[k]),
                                f"{origin} {k}.{a} conflicts with dictionary.json")
        for k in ("allow_facets", "allow_faceting", "allow_panels"):
            require(rules.get(k) is not False, f"{origin} {k} forbids facets")
        if "min_font_pt" in rules:
            require(float(rules["min_font_pt"]) <= 7.25, f"{origin} min_font_pt exceeds 7.25 pt")
    for pattern in (r"(?:禁止|不得|不能|不可|不许|不允许|严禁)(?:使用|画|做|采用)?(?:分面|多面板|子图)",
                    r"\b(?:no|without|forbid(?:den)?|do not use)\s+(?:facets?|faceting|subplots?)\b",
                    r"(?:必须|只允许|仅可|限于)(?:使用|绘制|画)?(?:单面板|单一坐标系|单轴图|对数坐标)",
                    r"\b(?:single[- ]panel only|must use log scale)\b"):
        m = re.search(pattern, task, re.I)
        if m:
            raise ValueError(f"task.md: incompatible instruction near character {m.start()}: {m[0]}")
    source = Path(d["file"])
    db = (root / source).resolve()
    require(not source.is_absolute() and db.is_relative_to(root.resolve()) and db.is_file(),
            f"dictionary.json file outside input or absent: {source}")
    for suffix in ("-wal", "-journal"):
        extra = Path(str(db) + suffix)
        require(not extra.exists() or not extra.stat().st_size,
                f"{extra.name}: consolidate SQLite snapshot first")
    return d, axes, cols, db


def collect(db, d, axes, cols):
    def ident(s):
        return '"' + s.replace('"', '""') + '"'

    def missing(value):
        for marker in d["missing"]:
            if marker is None or value is None:
                if marker is value:
                    return True
            elif isinstance(marker, str) or isinstance(value, str):
                if value == marker:
                    return True
            elif type(value) in (int, float) and Decimal(str(value)) == marker:
                return True
        return False

    rows, pairs, seen, problems = [], [], {}, []
    groups = {k: [] for k in d["levels"]}
    conn = sqlite3.connect(db.as_uri() + "?mode=ro&immutable=1", uri=True)
    table = ident(d["table"])
    try:
        conn.execute("PRAGMA trusted_schema=OFF")
        schema = list(conn.execute(f"PRAGMA table_xinfo({table})"))
        actual = [v[1] for v in schema]
        for col in cols:
            require(col in actual, f"{d['file']}/{table}: missing column {col!r}")
        # Hidden rowid aliases may be shadowed. WITHOUT ROWID tables use the actual primary key.
        aliases = [s for s in ("rowid", "_rowid_", "oid") if s not in {v.lower() for v in actual}]
        keys = [name for _, name in sorted((v[5], v[1]) for v in schema if v[5])]
        selectors = list(map(ident, keys))
        if aliases:
            try:
                conn.execute(f"SELECT {aliases[0]} FROM {table} LIMIT 0")
                selectors, keys = [aliases[0]], ["rowid"]
            except sqlite3.OperationalError as exc:
                if "no such column" not in str(exc):
                    raise
        fields = list(map(ident, cols)) + selectors
        query = f"SELECT {', '.join(fields)} FROM {table} ORDER BY 1 COLLATE BINARY"
        if selectors:
            query += ", " + ", ".join(selectors)
        for i, (key, g, x, y, *pk) in enumerate(conn.execute(query), 1):
            source = ", ".join(f"{k}={v!r}" for k, v in zip(keys, pk)) or "no exposed row key"
            loc = (f"{d['file']}/{table} {source} (ID-sorted index {i}), "
                   f"{cols[0]}={key!r}, {cols[1]}={g!r}, {cols[2]}={x!r}, {cols[3]}={y!r}")
            try:
                if d.get("key_type") == "integer":
                    require(type(key) is int, f"{loc}: expected integer ID")
                    key = str(key)
                else:
                    require(isinstance(key, str) and key.strip(), f"{loc}: invalid text ID")
                if d.get("group_type") == "integer":
                    require(type(g) is int, f"{loc}: expected integer category")
                    g = str(g)
                require(key not in seen, f"{loc}: duplicate ID, also at {seen.get(key)}")
                seen[key] = loc
                require(g in groups, f"{loc}: unknown {cols[1]}={g!r}")
                absent, xy = [], []
                for axis, v in zip(("x", "y"), (x, y)):
                    field = d[axis]["field"]
                    if missing(v):
                        absent.append(field)
                    else:
                        t = number(v, f"{loc} {field}")
                        lo, hi = axes[axis]
                        require(lo <= t <= hi, f"{loc} {field}={v!r} outside {d[axis]['limits']}")
                        xy.append(t)
                row = dict(record=i, source_locator=source, id=key, group=g, raw_x=x, raw_y=y,
                           raw_x_json=json.dumps(x, ensure_ascii=False),
                           raw_y_json=json.dumps(y, ensure_ascii=False),
                           valid=int(not absent), reason="missing " + ", ".join(absent) if absent else "")
                rows.append(row)
                if not absent:
                    p = (row, tuple(xy))
                    pairs.append(p)
                    groups[g].append(p)
            except ValueError as exc:
                problems.append(str(exc))
    finally:
        conn.close()
    require(not problems, "\n".join(problems))
    require(pairs, f"{d['table']}: no complete x,y pairs among {len(rows)} records")
    return rows, pairs, groups


def moments(pairs):
    n = len(pairs)
    sx = sum((p[0] for _, p in pairs), Q(0))
    sy = sum((p[1] for _, p in pairs), Q(0))
    a, b = sx / max(n, 1), sy / max(n, 1)
    return tuple(sum(((p[i] - u) * (p[j] - v) for _, p in pairs), Q(0))
                 for i, j, u, v in [(0, 0, a, a), (1, 1, b, b), (0, 1, a, b)])


def decimal(q):
    return Decimal(q.numerator) / Decimal(q.denominator)


def coefficient(n, cross):
    xx, yy, xy = cross
    result = dict(n=n, r=None, sign=None, Sxx=str(xx), Syy=str(yy), Sxy=str(xy))
    reason = []
    if n < 3:
        reason.append("fewer than 3 complete pairs")
    if n and (xx == 0 or yy == 0):
        reason.append("constant " + " and ".join(k for k, v in zip("xy", (xx, yy)) if not v))
    if reason:
        result.update(reason=", ".join(reason))
    else:
        with localcontext() as ctx:
            ctx.prec = 55
            value = float(decimal(xy) / decimal(xx * yy).sqrt())
            require(value or not xy, "r underflows numeric output")
            result.update(r=value, sign=int(xy > 0) - int(xy < 0))
    return result


def stats(rows, pairs, groups):
    total = moments(pairs)
    by = {g: moments(p) for g, p in groups.items()}
    within = [sum(col) for col in zip(*by.values())]
    between = {k: str(a - b) for k, a, b in zip(("Sxx", "Syy", "Sxy"), total, within)}
    grouped = {g: coefficient(len(groups[g]), v) for g, v in by.items()}
    pooled = coefficient(len(pairs), total)
    centered = coefficient(len(pairs), within)
    known = [v["sign"] for v in grouped.values() if v["r"] is not None]
    counts = Counter(xy for _, xy in pairs)
    bygroup = Counter((r["group"], xy) for r, xy in pairs)
    shared = set()
    for row, xy in pairs:
        a, b = counts[xy], bygroup[row["group"], xy]
        row.update(pooled_count=a, group_count=b, cross_group=int(a > b))
        if a > b:
            shared.add(xy)
    return dict(pooled=pooled, centered=centered, groups=grouped, between=between,
                n_records=len(rows), n_missing=len(rows) - len(pairs),
                overlaps=dict(repeated_sites=sum(c > 1 for c in counts.values()),
                              rows_at_repeated_sites=sum(c for c in counts.values() if c > 1),
                              cross_group_sites=len(shared), max_multiplicity=max(counts.values()),
                              repeated_group_sites=sum(c > 1 for c in bygroup.values())),
                defined_groups=len(known),
                same_sign_as_pooled=(known.count(pooled["sign"]) if pooled["r"] is not None else None),
                method="Descriptive Pearson; exact rational Sxx, Syy and Sxy around means. "
                       "Centered uses sums of group moments, including n<3 and constant groups. "
                       "Between = pooled minus centered for each moment.")


def fmt(v):
    r = v["r"]
    if r is None:
        if v["n"] < 3:
            return "NA (n<3)"
        fixed = "".join(k for k in "xy" if v["S" + k + k] == "0")
        return f"NA ({fixed} const)"
    if r == 0:
        return "0"
    if Q(v["Sxy"]) ** 2 == Q(v["Sxx"]) * Q(v["Syy"]):
        return "+1" if r > 0 else "-1"
    if abs(r) >= .9995:
        return ">+.999" if r > 0 else "<-.999"
    return f"{r:+.3f}" if abs(r) >= .0005 else f"{r:+.0e}"


def axis_label(spec):
    return spec["label"] + (" (" + spec["unit"] + ")" if spec["unit"] else "")


def direction(s):
    a, b = s["pooled"], s["centered"]
    if a["sign"] is None or b["sign"] is None:
        return "Direction comparison unavailable"
    if a["sign"] * b["sign"] == -1:
        return "Opposite signs after centering"
    return "Sign retained after centering" if a["sign"] == b["sign"] else "One coefficient is zero"


def group_summary(s):
    if s["same_sign_as_pooled"] is None or not s["defined_groups"]:
        return "No group-to-pooled sign comparison"
    return f"{s['same_sign_as_pooled']}/{s['defined_groups']} defined groups match the pooled sign"

def draw(folder, d, axes, pairs, groups, s):
    import matplotlib as mpl
    mpl.use("Agg")
    from matplotlib import font_manager as fm
    from matplotlib.ft2font import FT2Font
    from matplotlib.textpath import TextToPath
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    from matplotlib.patches import Rectangle
    from functools import lru_cache

    mpl.rcParams.update({"svg.fonttype": "none", "pdf.fonttype": 42, "svg.hashsalt": "contrast",
                         "text.usetex": False, "savefig.bbox": None, "figure.autolayout": False})
    W, H = d["width_mm"] * MM, d["height_mm"] * MM
    levels = list(groups)
    nplots = len(levels) + 1
    labels = [axis_label(d[k]) for k in "xy"]
    chars = set(map(ord, "".join(labels + levels + [d["title"], d["group_label"]]) +
                    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+-=_., ()/|#<>*~"))
    for entry in sorted(fm.fontManager.ttflist,
                        key=lambda f: (f.name != "DejaVu Sans", f.style != "normal",
                                       f.weight not in ("normal", "regular", 400), f.fname)):
        if chars <= set(FT2Font(entry.fname).get_charmap()):
            font = fm.FontProperties(fname=entry.fname)
            break
    else:
        raise ValueError(f"font coverage missing for dictionary text. Supply a Unicode TTF for {labels}, {levels}")
    mpl.rcParams["font.family"] = [font.get_name()]
    textpath = TextToPath()

    @lru_cache(None)
    def width(t, size=7.25):
        fp = font.copy()
        fp.set_size(size)
        return textpath.get_text_width_height_descent(t, fp, False)[0] + 1.3

    def wrap(t, limit, size=7.25):
        out = []
        while t:
            if width(t, size) <= limit:
                out.append(t)
                break
            i = min(len(t), math.ceil(limit * 2 / size) + 1)
            while i and width(t[:i], size) > limit:
                i -= 1
            require(i > 0, f"cannot fit {t!r} in {limit:.1f} pt")
            space = t.rfind(" ", 0, i + 1)
            if space > 0:
                i = space
            out.append(t[:i].rstrip())
            t = t[i:].lstrip()
        return out

    def tick(q):
        with localcontext() as ctx:
            ctx.prec = 260
            a = decimal(q).normalize()
            plain = format(a, "f")
            return plain if len(plain) <= 8 else str(a).replace("E+", "e").replace("E", "e")

    ticks = {k: [tick(a), tick((a + b) / 2), tick(b)] for k, (a, b) in axes.items()}
    pad = 9
    title = wrap(d["title"], W - 2 * pad, 10.5)
    topnotes = wrap(direction(s) + "   /   " + group_summary(s), W - 2 * pad, 7.5)
    o = s["overlaps"]
    foot = "Centered = both variables minus group means."
    if o["repeated_sites"]:
        foot += (f" P has {o['rows_at_repeated_sites']} rows at {o['repeated_sites']} shared site(s)"
                 f" (max {o['max_multiplicity']}).")
        if o["repeated_group_sites"]:
            foot += " + = same group."
        if o["cross_group_sites"]:
            foot += f" x = mixed groups at {o['cross_group_sites']} site(s)."
    bottomnotes = wrap(foot, W - 2 * pad)
    y0 = pad + 13.5 * len(title) + 10 * len(topnotes) + 9
    y1 = H - pad - 10 * len(bottomnotes) - 6
    inner = W - 2 * pad
    height = y1 - y0
    rows = [("P", "Pooled", s["pooled"], INK),
            ("C", "Centered", s["centered"], "#562E52")]
    rows.extend(("G" + str(i + 1), g, s["groups"][g], COLORS[i % len(COLORS)])
                for i, g in enumerate(levels))
    ni = max(width(tag) for tag, *_ in rows) + 5
    nn = max(width(str(rec["n"])) for _, _, rec, _ in rows) + 5
    nr = max(width(fmt(rec)) for _, _, rec, _ in rows) + 6
    maxname = max(width(t) for _, t, *_ in rows)
    yw = max(width(t) for t in ticks["y"]) + 8
    tickmin = width(ticks["x"][0]) + width(ticks["x"][-1]) + 7
    sizes = []
    for side in (True, False):
        candidates = [ni + nn + nr + r + 18 for r in (80, 95, 114, 133, 158, maxname + 66)]
        for tab in candidates if side else [inner]:
            tab = min(tab, inner)
            room = tab - ni - nn - nr - 18
            if room < 68:
                continue
            namew = min(maxname, max(29, room - max(39, room * .46)))
            names = [wrap(t, namew) for _, t, *_ in rows]
            head = wrap(d["group_label"], ni + namew)
            headh = max(22, len(head) * 9.5 + 6)
            minimum = [len(v) * 9.5 + 6 for v in names]
            tabh = headh + sum(minimum) + 6
            if tabh > height:
                continue
            pw = inner - (tab + 13 if side else 0)
            ph = height - (0 if side else tabh + 8)
            if pw < 65 or ph < 65:
                continue
            ylabels = wrap(labels[1], ph - 22, 8)
            left = yw + 11 * len(ylabels) + 3
            if pw - left < 50:
                continue
            xlabels = wrap(labels[0], pw - left, 8)
            for cols in range(1, nplots + 1):
                lines = math.ceil(nplots / cols)
                fw = (pw - left + 12) / cols - 12
                fh = (ph - len(xlabels) * 11 - 20 + 7) / lines - 21
                if fw < max(tickmin, 47) or fh < 40:
                    continue
                score = (fw * fh)**.5 * (min(fw, fh) / max(fw, fh))**.32
                score *= 1 - .35 * (cols * lines - nplots) / nplots
                score *= .95 ** (sum(map(len, names)) - len(names))
                if side:
                    score *= 1.10
                sizes.append((score, (side, tab, namew, names, head, headh, minimum,
                                      tabh, pw, ph, left, xlabels, ylabels, cols, lines, fw, fh)))
    require(sizes, f"layout {d['width_mm']} x {d['height_mm']} mm, {nplots} facets: "
            f"need at least {max(47, tickmin):.1f} x 40 pt per plot plus labels, "
            f"{len(rows)}-row r panel and 7.25 pt text. Increase page or authorize another layout.")
    # Compare projected site positions, not the number of repeated rows.
    def normalized(subset):
        (x0, x1), (y0, y1) = axes["x"], axes["y"]
        return [(float((x - x0) / (x1 - x0)), float((y - y0) / (y1 - y0)))
                for x, y in sorted({xy for _, xy in subset})]

    panels = [normalized(sub) for sub in [pairs, *groups.values()]]
    total_sites = sum(map(len, panels))

    @lru_cache(None)
    def contacts(w, h, size):
        count = 0
        for panel in panels:
            for index, (x, y) in enumerate(panel):
                for k in range(index + 1, len(panel)):
                    dx = (panel[k][0] - x) * w
                    if dx >= size:
                        break
                    if math.hypot(dx, (panel[k][1] - y) * h) < size:
                        count += 1
        return count

    best = max(t[0] for t in sizes)
    plans = [t for t in sizes if t[0] >= .9 * best]
    score, chosen = min(plans, key=lambda t: (contacts(*t[1][-2:], 3), -t[0]))
    (side, tab, namew, names, head, headh, minimum, tabh, pw, ph, left,
     xlabels, ylabels, cols, lines, fw, fh) = chosen
    diameter = max(1.8, min(3.4, .53 * math.sqrt(fw * fh / len(pairs))))
    initial = diameter
    while diameter > 2.2 and contacts(fw, fh, diameter) > .08 * total_sites:
        diameter = max(2.2, round(diameter - .2, 6))
    fig = Figure(figsize=(W / 72, H / 72), dpi=144, facecolor="white")
    canvas = FigureCanvasAgg(fig)
    ax = fig.add_axes([0, 0, 1, 1], xlim=(0, W), ylim=(H, 0))
    ax.set_axis_off()
    texts, points, repeats = [], {}, {}

    def label(x, y, t, size=7.25, color=INK, ha="left", rotation=0):
        fp = font.copy()
        fp.set_size(size)
        texts.append(ax.text(x, y, t, va="center", ha=ha,
                             fontproperties=fp, color=color, rotation=rotation, parse_math=False,
                             clip_on=False, zorder=9))

    def line(x1, y1, x2, y2, c=GRID, lw=.5):
        ax.plot([x1, x2], [y1, y2], c=c, lw=lw, solid_capstyle="butt", clip_on=False, zorder=1)

    def dot(x, y, c, size, gid=None, hollow=False, marker="o"):
        ax.plot([x], [y], lw=0, marker=marker, color=c, markersize=size,
                markeredgewidth=.8 if hollow else 0, markerfacecolor="none" if hollow else c,
                clip_on=False, gid=gid, zorder=5 if hollow else 4)

    for i, t in enumerate(title):
        label(pad, pad + i * 13.5 + 6, t, 10.5)
    for i, t in enumerate(topnotes):
        label(pad, pad + len(title) * 13.5 + i * 10 + 6, t, 7.5, MUTED)
    line(pad, y0 - 5, W - pad, y0 - 5, INK, .9)
    line(pad, y1 + 2, W - pad, y1 + 2)
    for i, t in enumerate(bottomnotes):
        label(pad, y1 + 11 + i * 10, t, color=MUTED)
    for i, t in enumerate(xlabels):
        label(pad + (pw + left) / 2, y0 + ph - (len(xlabels) - i) * 11 + 5, t, 8, ha="center")
    for i, t in enumerate(ylabels):
        label(pad + 5 + i * 11, y0 + (ph - len(xlabels) * 11 - 8) / 2, t, 8,
              ha="center", rotation=90)

    diagnostics = []
    for j, subset in enumerate([pairs] + list(groups.values())):
        tag, name, record, color = rows[0 if not j else j + 1]
        c, r = j % cols, j // cols
        l, u = pad + left + c * (fw + 12), y0 + r * (fh + 21) + 14
        b, right = u + fh, l + fw
        full = tag + "   " + name
        titleline = full if width(full, 8) <= fw else tag
        label(l, u - 9, titleline, 8, color)
        if width(titleline, 8) + width("n = " + str(record["n"])) + 5 <= fw:
            label(right, u - 9, "n = " + str(record["n"]), color=MUTED, ha="right")
        for f in [0, .5, 1]:
            x, y = l + f * fw, b - f * fh
            idx = int(f * 2)
            line(x, u, x, b, GRID, .45 if idx == 1 else .7)
            line(l, y, right, y, GRID, .45 if idx == 1 else .7)
            if not c:
                label(l - 5, y, ticks["y"][idx], ha="right", color=MUTED)
            if j + cols >= nplots and (idx != 1 or fw > 2 * max(width(ticks["x"][k]) for k in (0,2))
                                      + width(ticks["x"][1]) + 9):
                label(x, b + 8.5, ticks["x"][idx], ha=("left", "center", "right")[idx], color=MUTED)
        if not subset:
            label(l + fw / 2, u + fh / 2, "n = 0", ha="center", color=MUTED)
        sites = {}
        role = "pooled" if not j else "group"
        for row, (x, y) in subset:
            ux = l + float((x - axes["x"][0]) / (axes["x"][1] - axes["x"][0])) * fw
            uy = b - float((y - axes["y"][0]) / (axes["y"][1] - axes["y"][0])) * fh
            gid = f"{role}_{row['record']}"
            points[gid] = (ux, uy)
            row[role + "_svg_id"] = gid
            row[role + "_x_pt"], row[role + "_y_pt"] = round(ux, 6), round(uy, 6)
            dot(ux, uy, color, diameter, gid)
            sites.setdefault((x, y), []).append(row)
        centers = []
        marks = []
        for site in sites.values():
            ux, uy = points[site[0][role + "_svg_id"]]
            centers.append((ux, uy))
            if len(site) > 1:
                gid = "repeat_" + site[0][role + "_svg_id"]
                shape = "x" if not j and site[0]["cross_group"] else "+"
                dot(ux, uy, INK, diameter + 2.5, gid, True, shape)
                repeats[gid] = [p["record"] for p in site]
                marks.append((ux, uy, site, gid))
                for row in site:
                    row[role + "_repeat"] = gid
                    row[role + "_symbol"] = shape
        # Keep the whole outer stroke on the page even at the exact axis endpoints.
        extent = (diameter + 2.5 + .8) / 2
        require(min(l, u, W - right, H - b) > extent, f"marker clipping in facet {tag}")
        near = 0
        obscured = []
        for mx, my, records, gid in marks:
            adjacent = sum(math.hypot(ix - mx, iy - my) <= extent + diameter / 2
                           for ix, iy in centers) - 1
            if adjacent:
                row = records[0]
                obscured.append(dict(mark=gid, x=str(row["raw_x"]), y=str(row["raw_y"]),
                                     n=len(records), adjacent_sites=adjacent,
                                     trace_records=repeats[gid]))
        centers.sort()
        for k, (cx, cy) in enumerate(centers):
            for j2 in range(k + 1, len(centers)):
                xx, yy = centers[j2]
                if xx - cx >= diameter:
                    break
                if math.hypot(xx - cx, yy - cy) < diameter:
                    near += 1
        diagnostics.append(dict(facet=tag, label=name, n=record["n"], sites=len(sites),
                                distinct_site_pairs_closer_than_dot_diameter=near,
                                nearby_repeats=obscured, max_marker_extent_pt=extent, dot_diameter_pt=diameter,
                                plot_box_pt=[l, u, right, b]))

    extra = min(15, (height - tabh) / len(rows)) if side else 0
    left = W - pad - tab
    top = y0 + (height - tabh - extra * len(rows)) / 2 if side else y0 + ph + 8
    rnum = left + ni + namew + nn + nr
    low, high = rnum + 10, W - pad - 8
    mid = (low + high) / 2
    for i, t in enumerate(head):
        label(left, top + headh / 2 + (i + .5 - len(head)/2) * 9.5, t, color=MUTED)
    label(rnum - nr, top + headh / 2, "n", ha="right", color=MUTED)
    label(rnum, top + headh / 2, "r", ha="right", color=MUTED)
    for x, t in zip((low, mid, high), ("-1", "0", "+1")):
        label(x, top + headh - 5, t, ha="center", color=MUTED)
    label(mid, top + headh - 15, "Pearson r", ha="center")
    y = top + headh
    table_end = y + sum(minimum) + extra * len(rows) + 6
    for x in (low, mid, high):
        line(x, y, x, table_end, MUTED if x == mid else GRID, .8 if x == mid else .5)
    for i, (tag, name, rec, col) in enumerate(rows):
        h = minimum[i] + extra
        if i == 2:
            y += 6
        line(left, y, W - pad, y, MUTED if i == 0 or i == 2 else GRID)
        if i < 2:
            ax.add_patch(Rectangle((left, y), tab, h, ec="none", fc="#EDF3F4", zorder=0))
        cy = y + h / 2
        label(left, cy, tag, color=col)
        for k, t in enumerate(names[i]):
            label(left + ni, cy + (k + .5 - len(names[i]) / 2) * 9.5, t)
        label(rnum - nr, cy, str(rec["n"]), ha="right")
        label(rnum, cy, fmt(rec), ha="right", color=col)
        if rec["r"] is not None:
            x = mid + (high - mid) * rec["r"]
            line(mid, cy, x, cy, col, 1.1)
            dot(x, cy, col, 4.3, gid="pearson_" + tag, marker="D" if i == 1 else "o")
        y += h

    canvas.draw()
    bounds = []
    for item in texts:
        box = item.get_window_extent(canvas.get_renderer())
        require(box.x0 > 0 and box.y0 > 0 and box.x1 < 2*W and box.y1 < 2*H,
                f"text outside {W:.1f} x {H:.1f} pt: {item.get_text()}")
        for prior, name in bounds:
            require(not prior.overlaps(box), f"layout conflict at 7.25 pt: {name!r} and {item.get_text()!r}")
        bounds.append((box, item.get_text()))
    floor = min(t.get_fontsize() for t in texts)
    require(floor >= 7, f"font too small: {floor}")
    for ext in ("svg", "pdf"):
        fig.savefig(folder / FILES[ext], format=ext, dpi=144)
    # Pixels per metre are integers. Select physical resolution first,
    # then render directly to the nearest native grid. Do not resample.
    res = math.ceil(d["dpi"] / .0254) * .0254
    nx, ny = [round(pt * res / 72) for pt in (W, H)]
    fig.set_size_inches((nx + 1e-6) / res, (ny + 1e-6) / res, forward=False)
    fig.savefig(folder / FILES["png"], format="png", dpi=res)
    result = verify(folder, d, points, repeats, W, H)
    result.update(layout_candidates=len(plans), contacts_at_3pt=contacts(fw, fh, 3),
                  before_contacts=contacts(fw, fh, initial), initial_diameter_pt=initial)
    result.update(matplotlib=mpl.__version__, font=font.get_name(), min_requested_font_pt=floor,
                  n_labels=len(texts), layout="side" if side else "below",
                  grid=[lines, cols], facets=diagnostics)
    return result


def verify(folder, d, points, repeats, W, H):
    from PIL import Image
    try:
        import pymupdf as fitz
    except ImportError:
        import fitz

    f = folder / FILES["svg"]
    svg = f.read_text("utf-8")
    svg = re.sub(r'(<svg\b[^>]*?)width="[^"]+" height="[^"]+"',
                 lambda m: m[1] + f'width="{d["width_mm"]}mm" height="{d["height_mm"]}mm"', svg, count=1)

    def tooltip(m):
        gid = m[2]
        if gid in repeats:
            tt = f'{len(repeats[gid])} observations. Trace records ' + ", ".join(map(str, repeats[gid]))
        else:
            tt = "Trace record " + gid.split("_")[-1]
        return m[1] + "<title>" + tt + "</title>"

    svg = re.sub(r'(<g id="((?:repeat_)?(?:pooled|group)_[0-9]+)">)', tooltip, svg)
    f.write_text(svg, "utf-8")
    doc = ET.parse(f).getroot()
    require(doc.findall(".//{*}text") and not doc.findall(".//{*}image"), "SVG lacks live text or is rasterized")
    box = list(map(float, doc.get("viewBox").split()))
    require(abs(box[2] - W) < .01 and abs(box[3] - H) < .01, "SVG page mismatch")
    ids = {obj.get("id"): obj for obj in doc.iter() if obj.get("id")}
    for gid, (xp, yp) in points.items():
        mark = ids[gid].find(".//{*}use")
        require(mark is not None and abs(float(mark.get("x")) - xp) < .0001 and
                abs(float(mark.get("y")) - yp) < .0001, f"SVG coordinate mismatch: {gid}")
    for gid, indices in repeats.items():
        mark = ids[gid].find(".//{*}use")
        x, y = points[gid[len("repeat_"):]]
        require(mark is not None and abs(float(mark.get("x")) - x) < .0001
                and abs(float(mark.get("y")) - y) < .0001, f"repeated site displaced: {gid}")
        require(len(indices) >= 2, "coincidence marker on single observation")

    with fitz.open(folder / FILES["pdf"]) as pdf:
        page = pdf[0]
        require(len(pdf) == 1 and abs(page.rect.width-W) < .01 and abs(page.rect.height-H) < .01,
                "PDF dimensions differ from dictionary")
        fonts = page.get_fonts()
        require(fonts and all(f[2] != "Type3" and pdf.extract_font(f[0])[3] for f in fonts),
                "PDF fonts must be embedded and non-Type3")
        spans = [span for block in page.get_text("dict")["blocks"] for ln in block.get("lines", [])
                 for span in ln["spans"] if span["text"].strip()]
        require(spans and not page.get_images(), "PDF: missing text or bitmap found")
        for span in spans:
            require(span["size"] >= 7 and page.rect.contains(fitz.Rect(span["bbox"])),
                    f"PDF small or clipped text: {span['text']}")
        minimum = min(span["size"] for span in spans)

    file = folder / FILES["png"]
    with Image.open(file) as im:
        im.load()
        size, dpi = im.size, im.info.get("dpi", (0, 0))
        require(min(dpi) >= d["dpi"] - 1e-7, "PNG resolution below target")
        require(all(abs(p - length * den / 72) <= .501
                    for p, length, den in zip(size, (W, H), dpi)),
                "PNG physical size inconsistent with stored resolution")
        require(im.convert("L").getextrema()[0] < 150, "PNG blank")
    return dict(page_mm=[d["width_mm"], d["height_mm"]], pdf_min_font_pt=minimum,
                embedded_fonts=[font[3] for font in fonts], png_pixels=size, png_dpi=dpi,
                editable_svg=True, svg_checked_positions=len(points), svg_coincidence_marks=len(repeats),
                coordinate_origin="top left in points", check="Agg label bounds and pairwise text boxes, "
                "SVG coordinates, embedded PDF fonts and spans, PNG dimensions, dpi and dynamic range")


def caption(d, s, audit):
    x, y = d["x"], d["y"]
    o = s["overlaps"]
    def describe(v):
        return f'n = {v["n"]}, r = ' + (f'{v["r"]:.8g}' if v["r"] is not None else "NA (" + v["reason"] + ")")

    rows = "\n".join(f'G{i}. {g} — {describe(rec)}.'
                     for i, (g, rec) in enumerate(s["groups"].items(), 1))
    counts = [(f["facet"], f["distinct_site_pairs_closer_than_dot_diameter"]) for f in audit["facets"]]
    near = ", ".join(f"{tag} ({n})" for tag, n in counts if n) or "none"
    details = [f"- {f['facet']}: ({site['x']}, {site['y']}), n = {site['n']}, "
               f"{site['adjacent_sites']} neighbouring site(s)."
               for f in audit["facets"] for site in f["nearby_repeats"]]
    crowded = "\n".join(details) or "None."
    return f"""# {d['title']}

Source — {d['source']}. Snapshot {d['file']}, table {d['table']}, row key {d['key']}.
Horizontal — {axis_label(x)}, field {x['field']}, limits {list(map(str, x['limits']))}.
Vertical — {axis_label(y)}, field {y['field']}, limits {list(map(str, y['limits']))}.
All facets use the same linear scales. P shows all complete pairs. G-numbered facets separate
{d['group_label']} ({d['group']}) in dictionary order so color is optional. Every dot is an original
coordinate, plotted once in P and once in its own facet. No averaging, jitter or outlier removal.

## Pearson correlation

Pooled (P) — {describe(s['pooled'])}. Centered (C) — {describe(s['centered'])}.
{direction(s)}. {group_summary(s)}. Direction uses the unrounded sign with zero separate.
The figure gives rounded r and compares it to zero on the full [-1, 1] scale.
Connecting strokes show signed magnitude, not confidence limits. The diamond identifies C.

{rows}

Each variable was centered by its own group's complete-pair mean before pooling residual
pairs for C. Every complete pair contributes, including those from very small or constant groups.
Groups contribute according to spread and size. C can differ from an average correlation.
For the unnormalized cross-product, total = within + between
({s['pooled']['Sxy']} = {s['centered']['Sxy']} + {s['between']['Sxy']}, exact fractions).
Between-group mean offsets can change the pooled result. Correlations themselves are not additive.
NA denotes fewer than three pairs or zero variance. These are descriptive linear associations.
Near-zero estimates can change sign with small perturbations. Small groups are especially
unstable. No sampling model, independence assumption, significance test or causal claim is implied.

## Completeness and overlap

Of {s['n_records']} source rows, {s['n_missing']} lack a complete pair under the exact
dictionary markers {d['missing']!r}. No imputation. Crosses mark exact repeats at their centers.
In P, a diagonal cross (x) marks two or more groups at a site, even if one group also repeats there.
An upright plus (+) marks repeated rows from a single group in the displayed facet.
P has {o['repeated_sites']} shared sites ({o['rows_at_repeated_sites']} rows), including
{o['cross_group_sites']} sites spanning groups. The group facets have {o['repeated_group_sites']}
shared sites in total. Coincidence alone does not establish duplication.
Maximum rows at a site in P = {o['max_multiplicity']}.
Distinct-site pairs closer than one central dot diameter by facet — {near}.
These counts exclude exact coincidences and do not include marker arms. Read the center, not the span, of a cross.
The coincident_coordinates index in statistics.json lists repeated positions and IDs by group.
Close marks can hide one another. Use SVG titles and trace.csv for exact multiplicities, IDs,
values, and panel-specific positions. See audit.json for physical output and proximity counts.

## Repeated positions close to other marks

The following exact repeats have another location within the marker envelope plus one dot
radius. Counts refer to the exact center only. Neighbours are different readings.

{crowded}
"""


def digest(p):
    h = hashlib.sha256()
    with p.open("rb") as f:
        for buf in iter(lambda: f.read(1048576), b""):
            h.update(buf)
    return h.hexdigest()


def execute(root, folder, case, plan):
    d, axes, cols, db = inputs(root, case, plan)
    files = {n:root/n for n in ("case.json","task.md")}
    if plan is None:
        files["dictionary.json"] = root / "dictionary.json"
    files[str(db.relative_to(root))] = db
    hashes = {n:digest(p) for n,p in files.items()}
    if plan is not None:
        require(d.get("source_sha256") == hashes[str(db.relative_to(root))],
                "Bind the local mapping to the actual database with source_sha256")
        require(d.get("task_sha256") == hashes["task.md"], "Verify task_sha256")
        require(d.get("allow_facets") is True, "Confirm permission for facets in your mapping")
        files["approved-map.json"] = plan
        hashes["approved-map.json"] = digest(plan)
        shutil.copyfile(plan, folder / "approved-map.json")
    entries = case.get("input_files", [])
    if entries:
        names = [f.get("path") if isinstance(f, dict) else f for f in entries]
        require(names.count(str(db.relative_to(root))) == 1, "Confirm database in case input list")
    for f in entries:
        if isinstance(f, dict) and f.get("path") in hashes and "sha256" in f:
            require(hashes[f["path"]]==f["sha256"], "Input changed: "+f["path"])
    rows, pairs, groups = collect(db, d, axes, cols)
    s = stats(rows, pairs, groups)
    audit = draw(folder, d, axes, pairs, groups, s)
    require(hashes == {n:digest(p) for n,p in files.items()},
            "input files changed during execution")
    # One entry per coincident coordinate, even across groups. Use exact
    # rational keys to distinguish neighbouring values on the rendered page.
    buckets = {}
    for row, xy in pairs:
        if row["pooled_count"] > 1:
            obj = buckets.setdefault(xy, {})
            obj.setdefault(row["group"], []).append(row["id"])
    sites = [dict(x=str(x), y=str(y), count=sum(map(len, by.values())), groups=by)
             for (x, y), by in buckets.items()]
    require(sum(v["count"] for v in sites)==s["overlaps"]["rows_at_repeated_sites"],
            "coordinate index and row counts disagree")
    s["coincident_coordinates"] = sites
    dump(folder / FILES["statistics"], s)
    with (folder / FILES["trace"]).open("w", encoding="utf-8", newline="") as f:
        keys = dict.fromkeys(k for row in rows for k in row)
        writer = csv.DictWriter(f, fieldnames=list(keys))
        writer.writeheader()
        writer.writerows(rows)
    (folder / FILES["caption"]).write_text(caption(d, s, audit), encoding="utf-8")
    shutil.copyfile(__file__, folder / FILES["replay"])
    audit.update(input_sha256=hashes, output_sha256={v: digest(folder / v) for v in FILES.values()},
                 python=sys.version, columns=cols,
                 replay="python3 -B replay.py --input /input --output NEW_DIRECTORY" +
                        (" --plan approved-map.json" if plan else ""),
                 parsing="Decimals and shortest SQLite REAL text interpreted as exact base ten. "
                         "No trimming, no deduplication. Exact markers match by text or numeric type.")
    dump(folder / "audit.json", audit)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, default=Path("/input"))
    parser.add_argument("--output", type=Path, default=Path("/app/output"))
    parser.add_argument("--plan", type=Path, help="Approved mapping when no dictionary is supplied")
    args = parser.parse_args()
    root, out = args.input.resolve(), args.output.resolve()
    require(not out.is_relative_to(root), "output must be outside input")
    out.mkdir(parents=True, exist_ok=True)
    result = dict(case_id=None, status="partial", exceptions=[], **dict.fromkeys(FILES, ""))
    linked = []
    with tempfile.TemporaryDirectory(prefix=".building-", dir=out) as tmp:
        stage = Path(tmp)
        os.environ["MPLCONFIGDIR"] = str(stage / "mpl")
        os.environ.setdefault("SOURCE_DATE_EPOCH", "946684800")
        try:
            case = read(root / "case.json")
            result["case_id"] = case["case_id"]
            if "output_contract" in case:
                result["output_contract"] = case["output_contract"]
            names = [*FILES.values(), "audit.json"]
            if args.plan:
                names.append("approved-map.json")
            taken = [n for n in names + ["result.json"] if os.path.lexists(out / n)]
            require(not taken, f"output already contains {taken}. Use a new directory.")
            execute(root, stage, case, args.plan)
            for name in names:
                os.link(stage / name, out / name)
                linked.append(name)
            result.update(FILES, status="complete", audit="audit.json")
            if args.plan:
                result["mapping"] = "approved-map.json"
        except Exception as exc:
            for name in linked:
                if (out / name).is_file() and (out / name).samefile(stage / name):
                    (out / name).unlink()
            result["exceptions"] = [f"{type(exc).__name__}: {msg}" for msg in str(exc).splitlines() if msg]
            if not result["exceptions"]:
                result["exceptions"] = [repr(exc)]
        dump(stage / "result.json", result)
        try:
            os.link(stage / "result.json", out / "result.json")
        except FileExistsError:
            result.update(dict.fromkeys(FILES, ""), status="partial")
            result.pop("audit", None)
            result.pop("mapping", None)
            result["exceptions"].append("result.json already exists and was not replaced. Use a new directory.")
            print(json.dumps(result, ensure_ascii=False))
            raise SystemExit(2)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
