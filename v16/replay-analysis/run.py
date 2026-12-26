"""Read-only inputs, typed values and rendering. Run table.py for the workflow."""

from __future__ import annotations
import csv, hashlib, io, json, math, re, sqlite3
from fractions import Fraction

from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation, DecimalException, localcontext, ROUND_FLOOR
from pathlib import Path



TRACE_REQ = ["id", "subject", "group", "state", "raw", "action"]
TRACE_COLS = TRACE_REQ + ["raw_type"]
SUBJECT_COLS = ["subject", "group", "state", "n", "mean"]
SUPPORTED = {"case_id", "status", "sources", "change_log", "uncertainty", "trace", "subjects",
             "stats", "figure", "report", "script", "qa", "issues"}
SOURCES = [("case.json", "case metadata/output contract"), ("task.md", "task statement"),
           ("dictionary.json", "mapping/missing/unit rules"), ("data.sqlite", "read-only readings"),
           ("roster.csv", "subject roster")]
DEC_RE = re.compile(r"^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$")
DEC_BASE_PREC = 80
DEC_MAX_PREC = 700
DEC_MAX_ADJ = 300

class Blocked(Exception):
    def __init__(self, issues):
        super().__init__("blocked")
        self.issues = issues

def issue(source, location, problem, fix):
    return {"source": source, "location": location, "problem": problem, "fix": fix}

def quote_ident(s):
    return '"' + str(s).replace('"', '""') + '"'

def short(s, n=100):
    s = str(s)
    return s if len(s) <= n else s[:n] + "..."

def sha256_file(path):
    h = hashlib.sha256()
    total = 0
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
            total += len(chunk)
    return total, h.hexdigest()

def json_bytes(obj):
    return (json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def dec_text(x):
    if x is None:
        return ""
    if isinstance(x, Decimal):
        if not x.is_finite():
            raise ValueError("non-finite Decimal")
        if x == 0:
            return "0"
        s = format(x, "f")
        if "." in s:
            s = s.rstrip("0").rstrip(".")
        return "0" if s in ("", "-0") else s
    return repr(x)


def dec_sub(a, b):
    with localcontext() as c:
        c.prec = DEC_MAX_PREC
        c.Emax = 999999999
        c.Emin = -999999999
        return a - b


def finite_num(v):
    if isinstance(v, Decimal):
        return v.is_finite()
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def stats_json_bytes(stats):
    items = []
    for s in stats:
        items.append('  {"group": %s, "n": %d, "mean": %s, "sd": %s}' % (
            json.dumps(s["group"], ensure_ascii=False), s["n"],
            dec_text(s["mean"]) if s["mean"] is not None else "null",
            dec_text(s["sd"]) if s["sd"] is not None else "null"))
    if not items:
        return b"[]\n"
    return ("[\n" + ",\n".join(items) + "\n]\n").encode("utf-8")

def csv_bytes(header, rows):
    s = io.StringIO(newline="")
    w = csv.writer(s, lineterminator="\n")
    w.writerow(header)
    w.writerows(rows)
    return s.getvalue().encode("utf-8")



def validate_case(obj, issues):
    if not isinstance(obj, dict):
        issues.append(issue("case.json", "$", "top-level value must be an object", "Provide a JSON object."))
        return "", []
    cid = obj.get("case_id")
    if not isinstance(cid, str) or not cid.strip():
        issues.append(issue("case.json", "case_id", "case_id must be a nonempty string", "Set case_id to the work-order identifier."))
        cid = ""
    oc = obj.get("output_contract")
    clean = []
    if not isinstance(oc, list) or not oc:
        issues.append(issue("case.json", "output_contract", "output_contract must be a nonempty list of field names",
                            "Provide required root field names."))
        return cid, clean
    for i, x in enumerate(oc):
        if not isinstance(x, str) or not x:
            issues.append(issue("case.json", "output_contract[%d]" % i, "field name must be a nonempty string",
                                "Use exact output field names."))
        else:
            clean.append(x)
    if len(clean) != len(set(clean)):
        issues.append(issue("case.json", "output_contract", "duplicate required field names", "Remove duplicates."))
    bad = [x for x in clean if x not in SUPPORTED]
    if bad:
        issues.append(issue("case.json", "output_contract", "unsupported required field(s): %s" % bad,
                            "Use supported success fields or extend the generator explicitly; do not invent fields."))
    return cid, clean

def validate_dict(obj, issues):
    if not isinstance(obj, dict):
        issues.append(issue("dictionary.json", "$", "top-level value must be an object", "Provide a JSON dictionary."))
        return
    for k in ("table", "id", "subject", "value", "units", "unit", "metric", "group", "state"):
        v = obj.get(k)
        if not isinstance(v, str) or not v.strip():
            issues.append(issue("dictionary.json", k, "must be a nonempty string", "Set the exact physical name/value for " + k + "."))
    m = obj.get("missing")
    if not isinstance(m, list):
        issues.append(issue("dictionary.json", "missing", "must be a list", "List exact typed missing literals, e.g. [\"\", \"ND\", null]."))
    else:
        for i, x in enumerate(m):
            if isinstance(x, bool) or not (x is None or isinstance(x, (str, int, float))):
                issues.append(issue("dictionary.json", "missing[%d]" % i, "unsupported missing literal type",
                                    "Use only null, string, integer or finite float."))
            elif isinstance(x, float) and not math.isfinite(x):
                issues.append(issue("dictionary.json", "missing[%d]" % i, "non-finite numeric literal", "Use a finite JSON number."))

def read_roster(path, d, issues):
    rows, rmap, hmap = [], {}, {}
    try:
        with Path(path).open("r", encoding="utf-8-sig", newline="") as f:
            r = csv.reader(f, strict=True)
            try:
                header = next(r)
            except StopIteration:
                issues.append(issue("roster.csv", "header", "file is empty", "Provide a UTF-8 CSV with dictionary headers."))
                return rows, rmap, hmap
            if len(set(header))!=len(header) or not all(x.strip() for x in header):
                issues.append(issue("roster.csv","header","存在空列名或重复列名","核对名册原件列名和列序。"))
                return rows,rmap,hmap
            for logical in ("subject", "group", "state"):
                p = d[logical]
                c = header.count(p)
                if c == 0:
                    issues.append(issue("roster.csv", "header", "missing dictionary column %r" % p,
                                        "Use the exact dictionary value as the CSV header."))
                elif c > 1:
                    issues.append(issue("roster.csv", "header", "duplicate dictionary column %r" % p, "Keep one column."))
                else:
                    hmap[logical] = header.index(p)
            if len(hmap) != 3:
                return rows, rmap, hmap
            end_line=r.line_num
            for row in r:
                line,end_line=end_line+1,r.line_num
                if len(row)!=len(header):
                    key=row[hmap["subject"]] if hmap["subject"]<len(row) else None
                    issues.append(issue("roster.csv",f"line {line}-{end_line}, subject {key!r}",
                                        f"原始行有 {len(row)} 列，表头为 {len(header)} 列，无法核定组别和状态",
                                        "核对分隔符、列序与冲突的用途标签。修正前停止计算。"))
                    continue
                def cell(k):
                    i = hmap[k]
                    return row[i] if i < len(row) else None
                sub, grp, st = cell("subject"), cell("group"), cell("state")
                if not isinstance(sub, str) or sub == "":
                    issues.append(issue("roster.csv", "line %d, column %r" % (line, d["subject"]),
                                        "subject must be a nonempty exact text key", "Restore the original text key; do not strip or coerce."))
                    continue
                if not isinstance(grp, str) or not grp.strip():
                    issues.append(issue("roster.csv", "line %d, subject %r, column %r" % (line, sub, d["group"]),
                                        "group must be nonempty", "Assign a nonempty exact group label."))
                    grp = ""
                if st not in ("use", "hold"):
                    issues.append(issue("roster.csv", "line %d, subject %r, column %r" % (line, sub, d["state"]),
                                        "state %r is not exactly 'use' or 'hold'" % st, "Use exactly use or hold."))
                    st = ""
                if sub in rmap:
                    issues.append(issue("roster.csv", "line %d and line %d, subject %r, column %r" % (rmap[sub]["line"], line, sub, d["subject"]),
                                        "duplicate roster subject", "Keep exactly one roster row per subject."))
                    continue
                rec = {"subject": sub, "group": grp if isinstance(grp, str) else "",
                       "state": st if isinstance(st, str) else "", "line": line}
                rows.append(rec)
                rmap[sub] = rec
    except (OSError, UnicodeError, csv.Error) as e:
        issues.append(issue("roster.csv", "file", "cannot read CSV: %s: %s" % (type(e).__name__, e),
                            "Provide readable UTF-8 CSV."))
        return rows, rmap, hmap
    if not rows:
        issues.append(issue("roster.csv", "data", "no valid roster rows", "Provide at least one valid subject row."))
    return rows, rmap, hmap

def raw_text(v):
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    if isinstance(v, float):
        return repr(v)
    if isinstance(v, bytes):
        return v.hex()
    return str(v)

def value_type(v):
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, str):
        return "text"
    if isinstance(v, int):
        return "integer"
    if isinstance(v, float):
        return "real"
    if isinstance(v, bytes):
        return "blob"
    return type(v).__name__

def is_missing(v, missing):
    for m in missing:
        if m is None:
            if v is None:
                return True
        elif isinstance(m, str):
            if isinstance(v, str) and v == m:
                return True
        elif isinstance(m, int) and not isinstance(m, bool):
            if isinstance(v, int) and not isinstance(v, bool) and v == m:
                return True
        elif isinstance(m, float):
            if isinstance(v, float) and v == m:
                return True
    return False

def parse_num(v):
    if isinstance(v, bool):
        return False, None, "boolean is not a decimal reading"
    if isinstance(v, int):
        try:
            dec = Decimal(v)
        except (InvalidOperation, ValueError, OverflowError):
            return False, None, "integer cannot be represented as Decimal"
    elif isinstance(v, float):
        if not math.isfinite(v):
            return False, None, "non-finite float"
        dec = Decimal(str(v))
    elif isinstance(v, str):
        if not DEC_RE.fullmatch(v):
            return False, None, "text is not a plain finite decimal"
        try:
            dec = Decimal(v)
        except (InvalidOperation, ValueError, OverflowError):
            return False, None, "text cannot be parsed as a finite decimal"
    else:
        return False, None, "unsupported SQLite value type %s" % type(v).__name__
    if not dec.is_finite():
        return False, None, "non-finite decimal"
    if dec != 0 and abs(dec.adjusted()) > DEC_MAX_ADJ:
        return False, None, "decimal magnitude outside supported |adjusted exponent| <= %d" % DEC_MAX_ADJ
    if dec == 0:
        dec = Decimal(0)
    return True, dec, ""

def scan_db(path, d, rmap, issues):
    con = None
    try:
        con = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
        con.execute("PRAGMA query_only=ON")
        con.execute("PRAGMA trusted_schema=OFF")
        table = d["table"]
        if not any(row[0]=="main" and row[1]==table and row[2]=="table"
                   for row in con.execute("PRAGMA table_list")):
            issues.append(issue("data.sqlite","table",f"Not an ordinary table: {table!r}","Check the physical table."))
            return None
        if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
            avail = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name LIMIT 12")]
            issues.append(issue("data.sqlite", "schema", "table %r not found; available tables: %r" % (table, avail),
                                "Set dictionary.table to the exact table name."))
            return None
        tb = quote_ident(table)
        cols = [r[1] for r in con.execute("PRAGMA table_info(%s)" % tb)]
        reqcols = [(k, d[k]) for k in ("id", "subject", "value", "units")]
        miss = [name for _, name in reqcols if name not in cols]
        if miss:
            issues.append(issue("data.sqlite", "table %r" % table, "missing columns %r; present %r" % (miss, cols),
                                "Use exact dictionary physical column names."))
            return None
        lower = {c.lower() for c in cols}
        loc = next((x for x in ("_rowid_", "rowid", "oid") if x not in lower), None)
        sel = ", ".join(quote_ident(name) for _, name in reqcols)
        rows, hasloc = None, False
        if loc:
            try:
                rows = con.execute("SELECT %s, %s FROM %s ORDER BY %s" % (loc, sel, tb, loc)).fetchall()
                hasloc = True
            except sqlite3.OperationalError:
                rows = None
        if rows is None:
            rows = con.execute("SELECT %s FROM %s" % (sel, tb)).fetchall()
        readings, ids, counts = [], {}, Counter()
        for i, row in enumerate(rows, 1):
            if hasloc:
                rid, vals = row[0], row[1:]
                locstr = "table %r, rowid=%r" % (table, rid)
            else:
                vals = row
                locstr = "table %r, scan_row=%d" % (table, i)
            iid, sub, val, units = vals
            idok = isinstance(iid, str) and iid != ""
            iref = locstr + (", id=%r" % iid if idok else "")
            if not idok:
                issues.append(issue("data.sqlite", locstr + ", column %r" % d["id"],
                                    "id is not a nonempty exact text key (type %s)" % value_type(iid),
                                    "Store id as nonempty TEXT; preserve leading zeros."))
            elif iid in ids:
                issues.append(issue("data.sqlite", iref + ", column %r" % d["id"],
                                    "duplicate reading id; first seen at %s" % ids[iid],
                                    "Make every reading id unique before rerun."))
            else:
                ids[iid] = locstr
            subok = isinstance(sub, str) and sub != ""
            if not subok:
                issues.append(issue("data.sqlite", iref + ", column %r" % d["subject"],
                                    "subject is not a nonempty exact text key (type %s)" % value_type(sub),
                                    "Store subject as nonempty TEXT matching the roster; preserve leading zeros."))
            elif sub not in rmap:
                issues.append(issue("data.sqlite / roster.csv", iref + ", column %r" % d["subject"],
                                    "orphan reading subject %r has no roster row" % sub,
                                    "Add the roster row or remove the reading; do not drop readings silently."))
            else:
                counts[sub] += 1
            if not (isinstance(units, str) and units == d["unit"]):
                issues.append(issue("data.sqlite", iref + ", column %r" % d["units"],
                                    "unit %r is not strictly equal to dictionary unit %r" % (short(raw_text(units), 60), d["unit"]),
                                    "Correct the source unit or dictionary unit; do not convert silently."))
            missing = is_missing(val, d["missing"])
            num, raw, rtype = None, raw_text(val), value_type(val)
            if not missing:
                ok, num, why = parse_num(val)
                if not ok:
                    issues.append(issue("data.sqlite", iref + ", column %r" % d["value"],
                                        "invalid reading [%s] %r: %s" % (rtype, short(raw), why),
                                        "Use a finite decimal or add the exact typed literal to dictionary.missing."))
            readings.append({"id": iid, "subject": sub, "raw": raw, "raw_type": rtype,
                             "loc": iref, "missing": missing, "num": num})
        for sub, rec in rmap.items():
            if counts[sub] == 0:
                issues.append(issue("data.sqlite / roster.csv", "roster subject %r (line %d)" % (sub, rec["line"]),
                                    "roster subject has no readings in the table",
                                    "Add at least one reading row or remove the subject; do not drop subjects silently."))
        return readings
    except sqlite3.Error as e:
        issues.append(issue("data.sqlite", "database", "SQLite error: %s" % e,
                            "Provide a readable SQLite table with the dictionary schema."))
        return None
    finally:
        if con is not None:
            con.close()

def required_precision(readings):
    vals = [r["num"] for r in readings if not r["missing"] and r["num"] is not None]
    nz = [d for d in vals if d != 0]
    if not nz:
        return DEC_BASE_PREC, None
    adjmax = max(d.adjusted() for d in nz)
    expmin = min(d.as_tuple().exponent for d in nz)
    need = max(DEC_BASE_PREC, adjmax - expmin + 80 + len(str(len(vals))))
    if need > DEC_MAX_PREC:
        culprits = []
        for r in readings:
            d = r.get("num")
            if not r["missing"] and d is not None and d != 0 and (d.adjusted() == adjmax or d.as_tuple().exponent == expmin):
                culprits.append("%s id=%r" % (r.get("loc", ""), r["id"]))
        loc = "; ".join(culprits[:8]) + ("" if len(culprits) <= 8 else "; plus %d rows" % len(culprits))
        return None, issue("precision", loc,
                           "decimal arithmetic needs %d significant digits; supported maximum is %d" % (need, DEC_MAX_PREC),
                           "Reduce decimal span/magnitude or raise the explicit Decimal precision limit after reviewing resource bounds; do not round silently.")
    return need, None


def aggregate(readings, roster, rmap, prec):
    """Keep exact rational means until all groups and variances are calculated."""
    def as_decimal(q):
        return Decimal(q.numerator) / Decimal(q.denominator)
    def average(vals):
        return sum(vals, Fraction()) / len(vals)
    by = defaultdict(list)
    for r in readings:
        if rmap[r["subject"]]["state"] == "use" and not r["missing"]:
            by[r["subject"]].append(Fraction(r["num"]))
    subjects, stats, groups = [], [], {}
    with localcontext() as ctx:
        ctx.prec = prec
        for rec in roster:
            sub, g = rec["subject"], rec["group"]
            items = by[sub]
            mean = average(items) if items else None
            subjects.append(dict(subject=sub, group=g, state=rec["state"], n=len(items),
                                 mean=as_decimal(mean) if items else None))
            if rec["state"] == "use":
                groups.setdefault(g, [])
                if items:
                    groups[g].append(mean)
        for g, values in groups.items():
            n = len(values)
            center = average(values) if n else None
            sd = None
            if n > 1:
                variance = sum((item - center)**2 for item in values) / (n-1)
                sd = as_decimal(variance).sqrt()
            stats.append(dict(group=g, n=n, mean=as_decimal(center) if n else None, sd=sd))
    return subjects, stats

def prepare_labels(stats, d):
    try:
        import matplotlib
        matplotlib.use("Agg", force=True)
        from matplotlib import font_manager
    except Exception as e:
        raise Blocked([issue("dependency", "matplotlib", "cannot import Matplotlib: %s" % e,
                             "Install Matplotlib and rerun offline.")])
    font = None
    for pref in ("Noto Sans CJK", "Source Han Sans", "WenQuanYi", "SimHei", "Microsoft YaHei", "PingFang", "Arial Unicode"):
        names = sorted({f.name for f in font_manager.fontManager.ttflist if pref.lower() in f.name.lower()})
        if names:
            font = names[0]
            break
    if font:
        matplotlib.rcParams["font.sans-serif"] = [font, "DejaVu Sans"]
        matplotlib.rcParams["axes.unicode_minus"] = False
    def ok(s):
        family = font or "DejaVu Sans"
        face = font_manager.get_font(font_manager.findfont(family, fallback_to_default=False))
        return all(ord(ch) in face.get_charmap() for ch in s)
    def clean(s):
        return str(s).replace("\r", " ").replace("\n", " ")
    subs = []
    def shown(orig, fallback, kind):
        text = clean(orig)
        if ok(text):
            return text
        if kind=="unit":
            codes = "⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺"
            converted = re.sub("["+codes+"]+",lambda match:"^"+match[0].translate(
                str.maketrans(codes,"0123456789-+")),text)
            if not ok(converted):
                raise Blocked([issue("dictionary.json","unit",f"缺少单位字形 {orig!r}","检查字体和等值单位写法。")])
            fallback = converted
        subs.append({"kind": kind, "original": orig, "shown": fallback})
        return fallback
    gl = [shown(s["group"], "G%d" % (i + 1), "group") for i, s in enumerate(stats)]
    defined = [s["mean"] for s in stats if s["mean"] is not None]
    reference = None
    if defined:
        with localcontext() as c:
            c.prec = DEC_MAX_PREC
            c.Emax = 999999999
            c.Emin = -999999999
            span = max(max(defined)-min(defined), max((s["sd"] or Decimal(0) for s in stats)))
            reference = Decimal(0)
            if span and abs(min(defined)) > 1000*span:
                floor = min(defined).to_integral_value(rounding=ROUND_FLOOR)
                reference = floor if min(defined)-floor < 10*span else min(defined)
    return {"font": font, "groups": gl, "category": shown(d["category"],"Group","category"), "metric": shown(d["metric"], "metric", "metric"),
            "unit": shown(d["unit"], "unit", "unit"), "subs": subs, "reference": reference}

def _close_labels(ax, renderer, stats, res):
    """An optional readout in unused space. Never move artists or change limits."""
    if len(res) < 2 or len(res) != len(stats):
        return {"status":"incomplete"}
    pt = renderer.points_to_pixels(1)
    xy = [ax.transData.transform((i,res[i])) for i in range(len(stats))]
    yy = [y for x,y in xy]
    if max(yy) - min(yy) > 6 * pt or len(set(res.values())) == 1:
        return {"status":"not_narrow"}
    means = [s["mean"] for s in stats]
    for digits in range(3, 10):
        text = [format(v, f".{digits}f") for v in means]
        if len(set(text)) == len(set(means)) and all(v == 0 or Decimal(t) != 0 for v,t in zip(means,text)):
            break
    else:
        return {"status":"precision"}
    grid = [ax.transData.transform((0,y))[1] for y in [0, *ax.get_yticks()]]
    for dy in (0, 9, -9, 12, -12, 15, -15):
        artists = []
        for i,(x,y) in enumerate(xy):
            a = ax.annotate(text[i], (i,res[i]), xytext=(8,dy), textcoords="offset points",
                            ha="left", va="center", fontsize=9, color="#223238", zorder=5)
            artists.append(a)
            b = a.get_window_extent(renderer).padded(1.5 * pt)
            edge = ax.transData.transform((i+.5,0))[0]
            if (b.x0 <= x+6*pt or b.x1 >= min(edge,ax.bbox.x1)
                    or b.y0 <= ax.bbox.y0 or b.y1 >= ax.bbox.y1 or any(b.y0 <= g <= b.y1 for g in grid)):
                break
        else:
            return {"status":"placed","text":text,"offset_pt":[8,dy],"size_pt":9}
        for a in artists:
            a.remove()
    return {"status":"no_space"}

def make_figure(path, stats, labs):
    import matplotlib
    matplotlib.use("Agg", force=True)
    import matplotlib.pyplot as plt
    import warnings
    warnings.filterwarnings("error",message=r"Glyph .* missing from .*font.*")
    matplotlib.rcParams["text.parse_math"] = False
    n = len(stats)
    fig, ax = plt.subplots(figsize=(max(7.2, min(18.0, 0.75 * n + 4.8)), 6.4))
    xs = list(range(n))
    ref = labs.get("reference")
    valid = [i for i, s in enumerate(stats) if s["mean"] is not None]
    if valid:
        if ref is None:
            raise Blocked([issue("figure", "reference", "missing reference for defined means", "Fix reference computation.")])
        if labs.get("include_zero") and ref:
            raise Blocked([issue("figure","axis","原点与基准校正冲突，无法同时分辨各均值。","核准坐标范围与精度。")])
        res, lo_pts, hi_pts = {}, [], []
        for i in valid:
            rdec = dec_sub(stats[i]["mean"], ref)
            rf = float(rdec)
            sd = stats[i]["sd"]
            sdf = float(sd) if sd is not None else None
            if (rdec != 0 and rf == 0.0) or not math.isfinite(rf) or (sdf is not None and ((sd != 0 and sdf == 0.0) or not math.isfinite(sdf))):
                raise Blocked([issue("figure", "group %r" % stats[i]["group"], "residual or SD cannot be represented accurately in plotting coordinates",
                                     "Use a nearer/coarser reference or revise the plotting limit; do not collapse distinct values.")])
            res[i] = rf
            rad = sdf or 0.0
            lo_pts.append(rf - rad)
            hi_pts.append(rf + rad)
        if len(set(res.values())) != len({stats[i]["mean"] for i in valid}):
            raise Blocked([issue("figure","axis","Distinct group means collapse to one coordinate.",
                                 "Choose a closer reference and check axis precision.")])
        ax.plot(valid, [res[i] for i in valid], linestyle="none", marker="o", markersize=6, color="#2F4B66", zorder=4)
        sd_idx = [i for i in valid if stats[i]["sd"] is not None]
        if sd_idx:
            ax.errorbar(sd_idx, [res[i] for i in sd_idx], yerr=[float(stats[i]["sd"]) for i in sd_idx],
                        fmt="none", ecolor="#222222", elinewidth=1.2, capsize=5, zorder=3)
        # Never rescale individual uncertainties.
        lo, hi = min(lo_pts), max(hi_pts)
        full = max(hi, 0.0) - min(lo, 0.0)
        if labs.get("include_zero") or ref or hi<=lo or 4*(hi-lo)>=full:
            lo, hi = min(lo, 0.0), max(hi, 0.0)
        if hi <= lo:
            lo -= 0.5
            hi += 0.5
        span = hi - lo
        ax.set_ylim(lo - 0.12 * span, hi + 0.18 * span)
    else:
        ax.set_ylim(-1, 1)
    if stats:
        ax.set_xlim(-.55,len(stats)-.45)
    if stats:
        tick = []
        # Preserve the absolute origin when specified. Use direct values as
        # well, since the separation of two means can be less than a pixel.
        direct = {}
        if labs.get("include_zero") and valid:
            for digits in range(6, 18):
                direct = {i:dec_text(Decimal(format(stats[i]["mean"], ".%dg" % digits))) for i in valid}
                if len(set(direct.values())) == len(set(res.values())):
                    break
            else:
                raise Blocked([issue("figure", "labels", "Displayed means would coincide.", "Review precision.")])
        for i, s in enumerate(stats):
            if s["n"] == 0:
                tick.append(labs["groups"][i]+("\nn=0（均值未定义）" if labs["font"] else "\nn=0 (undefined)"))
            elif s["n"] == 1:
                tick.append(labs["groups"][i]+("\nn=1（SD 未定义）" if labs["font"] else "\nn=1 (SD n.d.)"))
            else:
                entry = "%s\nn=%d" % (labs["groups"][i], s["n"])
                # In the saved PNG, short caps can hide behind a point.
                if s["sd"] is not None and 2*float(s["sd"])*440 < 18*1.30*span:
                    entry += "\nSD " + (format(s["sd"], ".4g") if s["sd"] else "0")
                tick.append(entry)
            if i in direct:
                tick[-1] += ("\n均值 " if labs["font"] else "\nMean ") + direct[i]
        ax.set_xticks(xs)
        ax.set_xticklabels(tick)
    else:
        ax.set_xticks([])
        ax.text(0.5, 0.55, "No group has state=use", ha="center", va="center", transform=ax.transAxes, fontsize=11)
    rot = 35 if n>5 or any(len(x)>12 for x in labs["groups"]) else 0
    if rot:
        plt.setp(ax.get_xticklabels(), rotation=rot, ha="right", rotation_mode="anchor")
    if ref:
        ax.set_ylabel("%s - R (%s)" % (labs["metric"], labs["unit"]))
    else:
        ax.set_ylabel("%s (%s)" % (labs["metric"], labs["unit"]))
    byrow=labs.get("records",False)
    unit_n=labs.get("count","记录" if byrow else "样本")
    label_n=labs["category"]+"（n 为有效"+unit_n+"数）"
    ax.set_xlabel(label_n if labs["font"] else ("Group (n = readings)" if byrow else "Group (n = effective samples)"))
    ax.set_title(("各组均值与样本标准差" if byrow else "各组样本均值与样本标准差") if labs["font"] else ("Means of observations" if byrow else "Within-group means of sample means"))
    ax.grid(axis="y", linestyle=":", alpha=0.6)
    ax.set_axisbelow(True)
    if ax.get_ylim()[0] <= 0 <= ax.get_ylim()[1]:
        ax.axhline(0, color="#444444", linewidth=0.8)
    note = ("Points: group means; error lines: sample SD across effective use-sample means (n>=2), not SE.\n"
            "n = use samples with >=1 valid reading; equal weighting is among samples within each group. Descriptive only.")
    if ref:
        note += "\nPlotted y = actual - R; actual = R + y. R = %s %s. Linear axis." % (dec_text(ref), labs["unit"])
    if labs["font"]:
        note = "圆点表示组均值，误差线为样本均值之间的样本标准差（上下各一倍）。每个有效样本权重相同。"
        if ref:
            note += "\n纵坐标为原值减 R，读回时加上 R。R = %s（单位 %s）。仅作描述统计。" % (dec_text(ref), labs["unit"])
    if byrow:
        note=("圆点表示组内有效读数均值，误差线为上下各一倍读数的样本标准差。每笔有效读数等权。"
              if labs["font"] else "Group means with one sample SD across the readings. Each valid record has equal weight.")
        if ref:
            note+=("\n纵坐标为原值减 R，读回时加上 R。R = %s（单位 %s）。仅作描述统计。" if labs["font"] else
                   "\nPlotted y = actual - R. R = %s (unit %s). Descriptive only.") % (dec_text(ref),labs["unit"])
    if not ref and labs["font"]:
        note += "\n纵轴为原单位。仅作描述统计。"
    if not (ax.get_ylim()[0] <= 0 <= ax.get_ylim()[1]):
        note += ("  纵轴按区间取景，未包含零。" if labs["font"] else "  Linear scale excludes zero.")
    if labs["subs"]:
        note += ("\n单位或标签按字体覆盖情况转写，原始写法见报告。" if labs["font"] else "\nSee original label forms in report.md.")
    fig.subplots_adjust(left=0.13, right=0.98, top=0.86, bottom=0.38 if rot else 0.275)
    # Position the footnote relative to rendered labels, even with long identifiers.
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    def collision():
        labels = ax.get_xticklabels()
        return any(a.get_window_extent(renderer).expanded(1.04,1).overlaps(b.get_window_extent(renderer))
                   for a,b in zip(labels,labels[1:]))
    if collision():
        # Multiline labels may become much wider after rotation. Lay them
        # horizontally and size the full canvas from their measured widths.
        plt.setp(ax.get_xticklabels(), rotation=0, ha="center", fontsize=9)
        fig.canvas.draw()
        renderer = fig.canvas.get_renderer()
        width = max(t.get_window_extent(renderer).width for t in ax.get_xticklabels())
        need = (width+12) * (n+.1) / (.85*fig.dpi)
        if need <= 36:
            fig.set_figwidth(max(need,fig.get_figwidth()))
            fig.canvas.draw()
            renderer = fig.canvas.get_renderer()
    if collision():
        raise Blocked([issue("figure","labels","Group labels overlap","Review the page width and labels.")])
    if labs.get("label_close_means"):
        if not valid or ref or labs.get("include_zero"):
            labs["mean_annotations"] = {"status":"preserve_original"}
        else:
            labs["mean_annotations"] = _close_labels(ax, renderer, stats, res)
    box = ax.get_tightbbox(renderer).transformed(fig.transFigure.inverted())
    fig.text(box.x0, box.y0-.032, note, fontsize=8, ha="left", va="top", color="#333333")
    fig.savefig(path, dpi=150, format="png", facecolor="white", metadata={"Software": "Matplotlib"},
                bbox_inches="tight", pad_inches=0.2)
    plt.close(fig)



def md(s):
    return str(s).replace("\\", "\\\\").replace("|", "\\|").replace("\r", " ").replace("\n", " ")


if __name__ == "__main__":
    raise SystemExit("Run table.py --inspect to review inputs, then table.py plan.json")
