"""Independent groups. Export the data and inspect geometry in the final SVG."""
import csv
import json
import math
import statistics
from decimal import Decimal, InvalidOperation
import re
import warnings
from pathlib import Path
from collections import defaultdict
import xml.etree.ElementTree as ET

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager, ticker
import numpy as np
from scipy.stats import t
from PIL import Image
from pdftext import save_pdf
from contract import parse

MODES = {"sd": "±1 sample SD", "se": "±1 SE of mean", "ci95": "95% t CI of mean"}


DOT_PT = 3.4
CLEAR_PT = DOT_PT + .35


def _spread(ax, artist, center, pitch):
    """Move only categorical x, in physical points after layout and axis transforms."""
    y = ax.transData.transform(artist.get_xydata())[:, 1] * 72 / ax.figure.dpi
    x = (artist.get_xdata() - center) * pitch
    indices = np.argsort(y, kind="stable")
    # Keep the diamond, caps and group boundaries clear.
    # Keep at least 4 pt between adjacent groups' nearest columns.
    outside = pitch / 2 - (2.0 if pitch < 26 else 2.25)
    inside = min(6.25, outside)
    if inside < 6:
        raise ValueError("category too narrow to keep the original markers")
    left = 0
    placed = x.copy()
    for j, k in enumerate(indices):
        while y[k] - y[indices[left]] >= CLEAR_PT:
            left += 1
        sites = [(-outside, -inside), (inside, outside)]
        for prev in indices[left:j]:
            width = math.sqrt(max(0., CLEAR_PT**2 - (y[k] - y[prev])**2))
            lo, hi = placed[prev] - width, placed[prev] + width
            sites = ([(a, min(b, lo)) for a, b in sites if a <= lo] +
                     [(max(a, hi), b) for a, b in sites if b >= hi])
            if not sites:
                break
        if not sites:
            # Dense ties may fragment the usable space. Repack the whole group
            # in evenly spaced lanes, keeping both order and y in the output.
            ys = y[indices]
            start = np.searchsorted(ys, ys - CLEAR_PT, side="right")
            peak = int(max(np.arange(1, len(ys)+1) - start))
            capacity = 1 + math.floor((outside-inside) / CLEAR_PT)
            count = max(capacity, (peak+1)//2)
            lane = np.linspace(inside, outside, count)
            slots = np.r_[-lane[::-1], lane]
            # Select the closest free lane. On overload cycle through every
            # lane first, rather than discarding observations.
            if count > capacity:
                placed[indices] = np.resize(slots, len(indices))
            else:
                last = np.full(len(slots), -np.inf)
                for idx in indices:
                    costs = np.where(y[idx]-last >= CLEAR_PT, abs(slots-x[idx]), np.inf)
                    slot = int(np.argmin(costs))
                    placed[idx] = slots[slot]
                    last[slot] = y[idx]
            break
        placed[k] = min((min(max(x[k], a), b) for a, b in sites), key=lambda t: abs(t-x[k]))
    result = center + placed / pitch
    artist.set_xdata(result)
    return result


def _relieve(ax, artist, center, pitch):
    """Compare ordinary jitter against two sweeps at identical print dimensions."""
    base = _spread(ax, artist, center, pitch)
    original = (base-center)*pitch
    y = ax.transData.transform(artist.get_xydata())[:,1]*72/ax.figure.dpi
    def losses(x):
        return tuple(map(int,_pair_counts(np.column_stack((x,y)))))
    cost = losses(original)
    outside = pitch/2-(2.0 if pitch<26 else 2.25)
    if not cost[1] or outside<6.35:
        return base
    # Candidate sites lie on both sides of the summary without entering
    # another category. Distant records cannot overlap these marker sites.
    order = np.argsort(y,kind="stable")
    lane = np.linspace(6.25,outside,min(201,2+int((outside-6.25)/.12)))
    grid = np.r_[-lane[::-1],lane]
    best = original
    for walk in (order,order[::-1]):
        active = []
        x = original.copy()
        for i in walk:
            active = [q for q in active if abs(y[i]-y[q])<3.8]
            if len(active)>160:
                # The close neighbourhood is saturated. Avoid quadratic work.
                break
            if active:
                dy = (y[active]-y[i])**2
                # Include tangent positions (plus a rounding margin).
                delta = np.sqrt(np.maximum(0,3.402**2-dy))
                q = np.r_[grid,original[i],x[active]-delta,x[active]+delta]
                q = q[(abs(q)>=6.25-1e-8)&(abs(q)<=outside+1e-8)]
                d = (q[:,None]-x[active])**2+dy
                near = (d<2.002**2).sum(axis=1)
                touch = (d<3.402**2).sum(axis=1)
                pick = np.lexsort((abs(q-original[i]),-np.minimum(d.min(axis=1),3.75**2),touch,near))
                x[i] = q[pick[0]]
            active.append(i)
        score = losses(x)
        if score<cost and score[0]<=cost[0] and score[1]<=cost[1]:
            best,cost = x,score
    if cost[1]>0:
        refined=_revisit(best,y,6.25,outside)
        score=losses(refined)
        if score<cost and all(a<=b for a,b in zip(score,cost)):
            best=refined
    if losses(best)[1]>0:
        best=_lane_clearance(best,y,6.25,outside)
    result = center+best/pitch
    artist.set_xdata(result)
    return result


def _lane_clearance(x,y,inside,outside):
    """Increase the closest spacing within each half of the category.

    Fix both the rank and side of each point. Every pairwise restriction now
    becomes a minimum horizontal separation, directed from left to right.
    """
    if len(x)>1800 or outside<=inside:
        return x
    result=x.copy()
    for side in (-1,1):
        idx=np.flatnonzero(x*side>0)
        if len(idx)<2:
            continue
        idx=idx[np.argsort(x[idx]*side,kind="stable")]
        u=x[idx]*side
        v=y[idx]
        radius=3.46
        # Limit effort on long runs of identical or nearly identical records.
        ordered=np.sort(v)
        if np.max(np.searchsorted(ordered,ordered+radius)-np.arange(len(v)))>128:
            continue
        pred=[np.flatnonzero(np.abs(v[:i]-v[i])<radius) for i in range(len(idx))]
        pred_idx=np.concatenate(pred)
        end=np.cumsum([len(q) for q in pred])
        if not end[-1]:
            continue
        dst=np.repeat(np.arange(len(idx)),np.diff(end,prepend=0))
        dy=v[dst]-v[pred_idx]
        old=np.hypot(u[dst]-u[pred_idx],dy)
        low=float(old.min())
        if low>=3.4:
            continue
        floor=np.minimum(old,3.40001)
        step=np.minimum(u[dst]-u[pred_idx],np.sqrt(np.maximum(0,floor**2-dy**2)))
        def bounds():
            left=np.full(len(idx),inside,dtype=float)
            right=np.full(len(idx),outside,dtype=float)
            for j in range(1,len(idx)):
                if len(pred[j]):
                    left[j]=np.max(left[pred[j]]+step[end[j-1]:end[j]])
            for j in range(len(idx)-1,0,-1):
                if len(pred[j]):
                    bound=right[j]-step[end[j-1]:end[j]]
                    right[pred[j]]=np.minimum(right[pred[j]],bound)
            return left,right
        # A predecessor can move to its earliest valid site while a successor
        # moves to its latest. Tighten one bound, then recompute the slack.
        left,right=bounds()
        changed=0
        for edge in np.argsort(old,kind="stable"):
            if old[edge]>=3.4 or changed>=min(96,16000//len(idx)):
                break
            i,j=pred_idx[edge],dst[edge]
            room=right[j]-left[i]
            needed=math.sqrt(max(0.,3.402**2-dy[edge]**2))
            gap=min(needed,room)
            if gap>step[edge]+.001:
                step[edge]=gap
                changed+=1
                left,right=bounds()
        if not changed or np.any(left>right+1e-8):
            continue
        best=np.clip(u,left,right)
        for j in range(1,len(idx)):
            if len(pred[j]):
                prior=best[pred[j]]+step[end[j-1]:end[j]]
                best[j]=max(best[j],float(np.max(prior)))
        gap=np.hypot(best[dst]-best[pred_idx],dy)
        if (best.max()<=outside+1e-8 and best.min()>=inside-1e-8
                and np.all(gap>=floor-1e-9)
                and all(np.all((old<s)|(gap>=s)) for s in (2.,3.4))):
            result[idx]=best*side
    return result


def _revisit(original,y,inside,outside,passes=8):
    """Recheck both earlier and later neighbours with the vertical scale frozen."""
    if len(y)<2 or outside<=inside:return original
    seq=np.argsort(y,kind='stable')
    lows=np.searchsorted(y[seq],y-5.41)
    highs=np.searchsorted(y[seq],y+5.41,side='right')
    if max(highs-lows)>128 or len(seq)>1800:return original
    local=[]
    for i in range(len(seq)):
        sub=seq[lows[i]:highs[i]]
        sub=sub[sub!=i]
        dy=(y[sub]-y[i])**2
        local.append((sub,dy))
    x=original.copy()
    for turn in range(passes):
        changes=0
        for i in (seq if turn%2==0 else seq[::-1]):
            idx,dy=local[i]
            if not len(idx):continue
            now=x[idx]
            dd=(now-x[i])**2+dy
            if np.min(dd)>3.8**2:continue
            windows=np.sqrt(np.maximum(0,np.array([2.001,3.401,3.85,5.401])[:,None]**2-dy))
            edges=np.concatenate(([inside,outside,-inside,-outside],(now+windows).ravel(),(now-windows).ravel()))
            edges=np.sort(edges[(abs(edges)>=inside-1e-9)&(abs(edges)<=outside+1e-9)])
            mid=.5*(edges[:-1]+edges[1:])
            options=np.concatenate(([x[i]],edges,mid[abs(mid)>=inside]))
            d=(options[:,None]-now)**2+dy
            counts=[(d<r*r).sum(axis=1)for r in (2.0001,3.4001)]
            pen=np.maximum(0,3.8-np.sqrt(d))
            penalty=(pen*pen).sum(axis=1)
            ok=(counts[0]<=counts[0][0])&(counts[1]<=counts[1][0])
            weakest=np.minimum(d.min(axis=1),2.001**2)
            ok &= weakest>=weakest[0]-1e-12
            candidates=np.flatnonzero(ok)
            best=candidates[np.lexsort((abs(options[candidates]-original[i]),np.round(penalty[candidates],8),-np.round(weakest[candidates],8),counts[1][candidates],counts[0][candidates]))[0]]
            if abs(x[i]-options[best])>1e-7:
                changes+=1
                x[i]=options[best]
        if not changes:break
    return x


def _pair_counts(points):
    from scipy.spatial import cKDTree
    tree = cKDTree(points)
    # The self count includes both directions and the diagonal.
    limits = np.nextafter([2., DOT_PT], 0.)
    counts = tree.count_neighbors(tree, limits)
    return [int((n-len(points))//2) for n in counts]


def _wrap(text, limit, font, renderer):
    lines, current = [], ""
    for ch in str(text):
        width = renderer.get_text_width_height_descent(current + ch, font, False)[0]
        if ch == "\n" or width > limit:
            if not current:
                raise ValueError("overlapping categories; use panels")
            lines.append(current)
            current = "" if ch == "\n" else ch
        else:
            current += ch
    if len(current) == 1 and lines and len(lines[-1]) >= 4 and not current.isspace():
        tail = lines[-1][-1] + current
        if renderer.get_text_width_height_descent(tail, font, False)[0] <= limit:
            current, lines[-1] = tail, lines[-1][:-1]
    return "\n".join(lines + [current])


def verify_svg(out):
    """Compare serialized marks and endpoints against the exported tables."""
    out = Path(out)
    root = ET.parse(out / "figure.svg").getroot()
    nodes = {n.get("id"): n for n in root.iter() if n.get("id")}
    meta = parse(out / "layout.json")
    for key in ("xlabel", "ylabel"):
        labels = nodes[key].findall(".//{*}text")
        observed = ["".join(z.itertext()) for z in labels]
        if not isinstance(meta.get(key),str):
            raise ValueError("regenerate the main plot from original data with complete axis names")
        if not observed or observed != meta[key].splitlines():
            raise ValueError("axis label changed or incomplete")
    with (out / "summary.csv").open(newline="") as f:
        table = list(csv.reader(f))[1:]
    with (out / "points.csv").open(newline="") as f:
        points = list(csv.reader(f))[1:]
    n = len(table)
    x0, top, width, height = meta["box_pt"]
    low, high = meta["limits"]
    transform = math.log10 if meta["scale"] == "log" else float
    def xy(x, y):
        ratio = (transform(float(y))-transform(low))/(transform(high)-transform(low))
        if not (0 <= ratio <= 1 and -.5 <= float(x) <= n-.5):
            raise ValueError("clipped mark")
        return [x0 + width*(float(x)+.5)/n, top + height*(1-ratio)]
    def marks(name):
        return [[float(u.get("x")), float(u.get("y"))]
                for u in nodes[name].findall(".//{*}use")]
    def same(a, b):
        if np.shape(a) != np.shape(b) or not np.allclose(a, b, rtol=0, atol=0.002):
            raise ValueError("saved SVG differs from table")
    same(list(map(float, root.get("viewBox").split()))[2:], meta["size_pt"])
    if meta.get("include_zero", False):
        if meta["scale"] != "linear" or not low <= 0 <= high:
            raise ValueError("linear zero reference missing from limits")
        center = xy(0, 0)[1]
        valid = []
        for key, tick in nodes.items():
            if not re.fullmatch(r"ytick_\d+", key):
                continue
            labels = tick.findall(".//{*}text")
            if len(labels) != 1 or not re.fullmatch(r"0(?:\.0+)?", "".join(labels[0].itertext()).strip()):
                continue
            lines = tick.findall(".//{*}path")
            if len(lines) != 1:
                raise ValueError("expected one zero grid line")
            commands = lines[0].get("d", "").split()
            if len(commands) != 6 or commands[0] != "M" or commands[3] != "L":
                raise ValueError("invalid zero grid line")
            same([float(commands[j]) for j in (1,2,4,5)], [x0, center, x0 + width, center])
            valid.append(key)
        if len(valid) != 1:
            raise ValueError("zero tick missing or ambiguous")
    count = near = overlap = 0
    short, close = [], []
    for i, (label, size, mean, lo, hi) in enumerate(table):
        expected = [xy(x, y) for g, x, y, _ in points if g == label]
        if len(expected) != int(size):
            raise ValueError("point count differs")
        if meta.get("label_mode"):
            def text_of(key):
                return "".join("".join(t.itertext()) for t in nodes[key].findall(".//{*}text"))
            if text_of(f"station{i}") != label or text_of(f"count{i}") != size or text_of("count_title") != "n":
                raise ValueError("category name or count mismatch in SVG")
        else:
            tick = nodes.get(f"xtick_{i+1}")
            words = [] if tick is None else ["".join(e.itertext()) for e in tick.findall(".//{*}text")]
            if len(words)<2 or "".join(words[:-1])!=label or words[-1]!=f"n={size}":
                raise ValueError("wrapped category or sample size differs from summary")
        raw = marks(f"raw{i}")
        same(raw, expected)
        if any(abs(x-(x0+width*(i+.5)/n)) > width/(2*n)-DOT_PT/2 for x, _ in raw):
            raise ValueError("point outside its category")
        a, b = _pair_counts(raw)
        near += a
        overlap += b
        same(marks(f"mean{i}"), [xy(i, mean)])
        if int(size) > 1:
            path = nodes[f"bar{i}"].find(".//{*}path").get("d")
            coords = re.fullmatch(r"\s*M\s+(\S+)\s+(\S+)\s+L\s+(\S+)\s+(\S+)\s*", path)
            if not coords:
                raise ValueError("unexpected interval path")
            same(np.array(coords.groups(), float).reshape(2, 2), [xy(i, lo), xy(i, hi)])
            ends = [xy(i, lo), xy(i, hi)]
            same(marks(f"caps{i}"), ends)
            if min(abs(xy(i,mean)[1]-end[1]) for end in ends) < 5:
                close.append(label)
                if list(nodes).index(f"caps{i}") < list(nodes).index(f"mean{i}"):
                    raise ValueError("short interval covered by mean")
            if abs(ends[0][1]-ends[1][1]) < 1.2:
                short.append(dict(group=label, low=lo, high=hi))
            count += 1
        elif lo or hi or f"bar{i}" in nodes:
            raise ValueError("interval for singleton")
    if (sum(int(r[1]) for r in table) != len(points) or
            len([s for s in nodes if re.fullmatch(r"raw\d+", s)]) != n):
        raise ValueError("extra points")
    return dict(points=len(points), means=n, intervals=count, near_pairs=near,
                overlap_pairs=overlap, diameter_pt=DOT_PT, short=short, foreground_caps=close)


def category_kind(label):
    if isinstance(label, (bool, np.bool_)):
        raise ValueError("boolean category")
    if isinstance(label, str) and label.strip() and label.strip()==label and label.isprintable():
        return str
    if isinstance(label, (int, np.integer)):
        return int
    if isinstance(label, (float, np.floating)) and math.isfinite(label):
        return float
    raise ValueError("check category spelling, type and whitespace")


def measurement(value):
    """Reject ambiguous separators before a spelling like 1_8 can become 18."""
    if isinstance(value, (bool, np.bool_)):
        raise ValueError("boolean measurement")
    if isinstance(value, str):
        value = value.strip()
        if not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?", value):
            raise ValueError("clean nondecimal entries before plotting")
        try:
            value = Decimal(value)
        except InvalidOperation as exc:
            raise ValueError("decimal out of range") from exc
    if not isinstance(value, (int,float,Decimal,np.integer,np.floating)):
        raise ValueError("invalid measurement")
    try:
        result = float(value)
    except (OverflowError,ValueError) as exc:
        raise ValueError("rescale observations") from exc
    if not math.isfinite(result) or (result == 0 and value != 0):
        raise ValueError("out of range")
    return result


def plot(rows, group, value, order, ylabel, out, seed=17, error="ci95", xlabel="",
         width_mm=152.4, scale="linear", nonpositive="reject", *, include_zero=False, countable_height_mm=None,
         improve=False, full_height_mm=None):
    if type(include_zero) is not bool:
        raise ValueError("include_zero must be True or False")
    if include_zero and scale != "linear":
        raise ValueError("a zero reference requires an explicitly linear axis")
    if error not in MODES or scale not in {"linear", "log"} or nonpositive not in {"reject", "linear"}:
        raise ValueError("check error, scale and nonpositive")
    kinds = set()
    by = defaultdict(list)
    for index, r in enumerate(rows, 1):
        g, y = r[group], measurement(r[value])
        if not math.isfinite(y) or g is None or not str(g).strip():
            raise ValueError("filter and record exclusions before plotting")
        kinds.add(category_kind(g))
        by[g].append((index, y))
    if isinstance(order,(str,bytes)):
        raise ValueError("require an explicit list of categories")
    order = list(order)
    kinds.update(category_kind(g) for g in order)
    if len(kinds)!=1 or len({" ".join(str(g).split()) for g in order}) != len(order):
        raise ValueError("mixed or ambiguous category labels")
    if (not order or set(by) != set(order) or len(order) != len(by)
            or len(set(map(str, order))) != len(order)):
        raise ValueError("check group identities and order")
    width = width_mm/25.4
    if not 3 <= width <= 20:
        raise ValueError("unsupported width (76.2 to 508 mm)")
    rng = np.random.default_rng(seed)
    table, points = [], []
    for i, g in enumerate(order):
        vals = [y for _, y in by[g]]
        n, mean = len(vals), statistics.mean(vals)
        lo = hi = None
        if n > 1:
            h = statistics.stdev(vals)
            if error != "sd":
                h /= math.sqrt(n)
            if error == "ci95":
                h *= float(t.ppf(.975, n-1))
            lo, hi = mean-h, mean+h
        table.append((g, n, mean, lo, hi))
        # Leave the mean and interval a clear central lane even for a singleton.
        offsets = rng.choice([-1, 1], n) * rng.uniform(.11, .32, n)
        for (index, y), x in zip(by[g], i+offsets):
            points.append((g, x, y, index))
    requested = scale
    if scale == "log" and (any(y <= 0 for _, _, y, _ in points)
                           or any(lo is not None and lo <= 0 for _, _, _, lo, _ in table)):
        if nonpositive == "reject":
            raise ValueError("nonpositive observation or endpoint; review scale")
        scale = "linear"
    out = Path(out)
    if out.exists() and any(out.iterdir()):
        raise FileExistsError(out)
    out.mkdir(exist_ok=True)
    pack = None
    if countable_height_mm is not None:
        if requested != "linear" or error != "sd":
            raise ValueError("strict point spacing requires linear scale and sample SD")
        import rowpack
        pack = rowpack.arrange(out, by, order, width*72, countable_height_mm, DOT_PT, width_mm)
    fonts = {f.name for f in font_manager.fontManager.ttflist}
    names = ["DejaVu Sans"] + [f for f in ("Noto Sans CJK SC", "Noto Sans CJK JP") if f in fonts]
    settings = {"font.family": names, "font.size": 8, "text.parse_math": False,
                "pdf.fonttype": 42, "svg.fonttype": "none", "svg.hashsalt": "evidence"}
    with plt.rc_context(settings), warnings.catch_warnings():
        warnings.filterwarnings("error", message=r"Glyph .* missing from .*font.*")
        fig, ax = plt.subplots(figsize=(width, 4.1), dpi=144)
        try:
            ax.set_yscale(scale)
            ax.set_xlim(-.5, len(order)-.5)
            ax.margins(y=.1)
            if scale == "linear":
                ax.yaxis.set_major_locator(ticker.MaxNLocator(6))
                ax.ticklabel_format(axis="y", useOffset=False)
            dots, caps = [], {}
            for i, (g, n, mean, lo, hi) in enumerate(table):
                raw = [(x, y) for label, x, y, _ in points if g == label]
                dot, = ax.plot(*zip(*raw), "o", ms=DOT_PT, mec="none", alpha=.58,
                               color="#067887", gid=f"raw{i}")
                dots.append(dot)
                if n > 1:
                    ax.plot([i, i], [lo, hi], color="#973C16", lw=1.45,
                            gid=f"bar{i}", zorder=4)
                    caps[i], = ax.plot([i, i], [lo, hi], "_", ms=6, mew=1.2,
                                       color="#973C16", gid=f"caps{i}", zorder=4)
                ax.plot(i, mean, "D", color="#973C16", mec="white", mew=.55,
                        ms=5.4, gid=f"mean{i}", zorder=5)
            if include_zero:
                low, high = ax.get_ylim()
                if low >= 0:
                    ax.set_ylim(-.03 * high, high)
                elif high <= 0:
                    ax.set_ylim(low, -.03 * low)
            if scale == "log":
                lo, hi = ax.get_ylim()
                # Limit minor tick crowding, especially for a fraction of a decade.
                ticks = []
                start, stop = math.floor(math.log10(lo)), math.ceil(math.log10(hi))
                for f in ((1,), (1, 2, 5), range(1,10)):
                    ticks = [k*10.**j for j in range(start, stop+1) for k in f
                             if lo < k*10.**j < hi]
                    if len(ticks) >= 3:
                        break
                if len(ticks) < 3:
                    ticks = [v for v in ticker.MaxNLocator(5).tick_values(lo, hi)
                             if lo < v < hi]
                ticks = ticks[::max(1, math.ceil(len(ticks)/6))]
                strings = [format(x, ".6g") for x in ticks]
                if len(ticks) < 2 or len(strings) != len(set(strings)):
                    raise ValueError("log ticks ambiguous; rescale units")
                ax.set_yticks(ticks, strings)
                ax.yaxis.set_minor_locator(ticker.NullLocator())
            ax.set_ylabel(ylabel).set_gid("ylabel")
            ax.set_xlabel(xlabel or group).set_gid("xlabel")
            title = {"ci95":"Mean and 95% t CI", "sd":"Mean ± 1 SD", "se":"Mean ± 1 SE"}[error]
            if scale == "log":
                title += "  /  log axis"
            ax.set_title(title, loc="left", size=9, pad=9, weight="bold")
            ax.spines[["top", "right", "left"]].set_visible(False)
            ax.spines["bottom"].set_color("#a5a9aa")
            ax.set_axisbelow(True)
            ax.tick_params(length=0, pad=5)
            ax.grid(axis="y", color="#dfe5e5", lw=.55)
            ax.set_xticks(range(len(order)))
            fig.canvas.draw()
            if scale == "linear" and ax.yaxis.get_major_formatter().get_offset():
                # Supplementary axes reuse the values read from the saved SVG.
                # Show the exponent at every tick instead of a shared multiplier.
                limits = ax.get_ylim()
                delta = abs(limits[1]-limits[0])
                def tick_value(value, position):
                    for n in range(6,18):
                        text = format(value, f".{n}g")
                        if abs(float(text)-value) <= delta*1e-9:
                            return text
                    raise ValueError("rescale ambiguous tick values")
                ax.yaxis.set_major_formatter(ticker.FuncFormatter(tick_value))
                fig.canvas.draw()
            renderer = fig.canvas.get_renderer()
            left = max(42, (ax.bbox.x0-ax.yaxis.get_tightbbox(renderer).x0)/2+8)
            if pack:
                left = pack["left"]
                if not pack["inside"]:
                    tick_width = max(t.get_window_extent().width for t in ax.get_yticklabels())
                    left = max(left, math.ceil(tick_width*72/fig.dpi)+6)
                    pack["pitch"] = (width*72-left-pack["right"])/len(order)
                    if pack["pitch"] < 32 or max(map(abs,pack["offsets"].values()))+2.1 > pack["pitch"]/2:
                        # Re-evaluate using the full measured external column.
                        # Equally spaced ties need no stagger if the whole row fits.
                        right=pack["right"]
                        pitch=(width*72-left-right)/len(order)
                        trial={}
                        for label in order:
                            bins=defaultdict(list)
                            for idx,val in by[label]:
                                bins[val].append(idx)
                            for j,value in enumerate(sorted(bins)):
                                for slot,idx in enumerate(bins[value]):
                                    trial[idx]=(-1 if (j+slot)%2 else 1)*(6.1+5.415*(slot//2))
                        if pitch>=32 and max(map(abs,trial.values()))+2.1<=pitch/2:
                            pack.update(offsets=trial,pitch=pitch,step=5.415)
                        else:
                            left=2
                            pitch=(width*72-left-2)/len(order)
                            if pitch<32 or max(map(abs,trial.values()))+2.1>pitch/2:
                                pack["stop"]("纵刻度所需宽度与原点距不相容。")
                            pack.update(left=2,right=2,offsets=trial,pitch=pitch,inside=True,step=5.415)
            panel = width*72-left-(pack["right"] if pack else 10)
            pitch = panel/len(order)
            if pitch < 16:
                raise ValueError("single plot too narrow at the original marker and type sizes")
            compact = pitch < 26
            fp = font_manager.FontProperties(size=8)
            # Preserve long names as text. Use two centered rows if the page allows it.
            widths = [renderer.get_text_width_height_descent(str(s),fp,False)[0]/2 for s in order]
            stagger = (not pack and not compact and max(widths)>pitch-6 and
                       all(str(s).isascii() and str(s).isprintable() for s in order) and
                       any(" " in str(s) for s in order) and max(widths)<2*pitch-5 and
                       widths[0]+4 < 2*left+pitch and widths[-1]+4 < 20+pitch)
            compact = compact or stagger
            upright = compact and all(re.fullmatch(r"[一-鿿㐀-䶿]+", str(g)) for g in order)
            if compact:
                # Leave a separate, aligned row for counts. Keep non-Han names intact.
                labels = ["\n".join(str(g)) if upright else str(g) for g in order]
                def length(t):
                    return renderer.get_text_width_height_descent(t, fp, False)[0]/2
                if max(length(str(len(by[g]))) for g in order) > pitch-2:
                    raise ValueError("counts exceed their columns at the required font size")
                extent = 12*max(len(str(g)) for g in order) if upright else max(map(length, labels))
                bottom = 72 if stagger else 55 + math.ceil(extent)
            else:
                labels = [_wrap(g, (pitch-6)*2, fp, renderer) + f"\nn={len(by[g])}" for g in order]
                bottom = 36+12*max(len(x.splitlines()) for x in labels)
            top_pad = 33
            if pack:
                top_pad = rowpack.header_size(pack,renderer,width*72,ylabel,fig.dpi)
            height = rowpack.fit(pack,ax,bottom) if pack else min(224, max(144, panel*.68))
            if full_height_mm is not None:
                if pack or not 0 < full_height_mm <= 508:
                    raise ValueError("invalid drawing height")
                height = math.floor(full_height_mm*72/25.4)-bottom-top_pad
                if height < 144:
                    raise ValueError("too little space for intact text")
            full = bottom + height + top_pad
            fig.set_size_inches(width, full/72)
            ax.set_position([left/(width*72), bottom/full, panel/(width*72), height/full])
            ax.set_xticks(range(len(order)), labels)
            if pack:
                rowpack.titles(pack,fig,ax,ylabel,full)
            if compact:
                ax.tick_params(axis="x", pad=20)
                for i, tick in enumerate(ax.get_xticklabels()):
                    tick.set_gid(f"station{i}")
                    if stagger:
                        ax.xaxis.get_major_ticks()[i].set_pad(20+14*(i%2))
                    elif not upright:
                        tick.set_rotation(90)
                    if i:
                        ax.axvline(i-.5, lw=.45, color="#e3e8eb", zorder=0, gid=f"boundary{i}")
                def count(x, text, name):
                    ax.text(x, -9/height, text, transform=ax.get_xaxis_transform(),
                            ha="center", va="center", fontsize=8, gid=name, color="#263844")
                count(-.5-8/pitch, "n", "count_title")
                for i, g in enumerate(order):
                    count(i, str(len(by[g])), f"count{i}")
            fig.canvas.draw()
            boxes = [obj.get_window_extent() for obj in ax.get_xticklabels()]
            if any(a.overlaps(b) for a,b in zip(boxes,boxes[1:])):
                raise ValueError("overlapping labels; use panels")
            yticks = [t.get_window_extent() for t in ax.get_yticklabels()]
            if any(a.overlaps(b) for a,b in zip(yticks,yticks[1:])):
                raise ValueError("overlapping vertical ticks")
            tight = ax.get_tightbbox(fig.canvas.get_renderer())
            if not all(fig.bbox.contains(*p) for p in tight.get_points()):
                raise ValueError("axis text outside page; wrap or widen")
            # Use the final physical scale, including a nonlinear axis. A white
            # diamond outline must not sever either cap on a narrow interval.
            for i, cap in caps.items():
                mean, lo, hi = table[i][2:]
                mid, a, b = ax.transData.transform([(i,mean),(i,lo),(i,hi)])[:,1] * 72 / fig.dpi
                if min(abs(mid-a),abs(mid-b)) < 5:
                    cap.set_zorder(6)
                    cap.set_markersize(8)
                    cap.set_markeredgewidth(.90)
                    cap.set_color("#621B09")
            shifts = (rowpack.place(pack,fig,ax,dots,order,by) if pack else
                      [(_relieve if improve else _spread)(ax, dot, i, pitch) for i, dot in enumerate(dots)])
            points = [(g, x, y, idx) for (g, _, y, idx), x in
                      zip(points, np.concatenate(shifts), strict=True)]
            layout = dict(xlabel=xlabel or group, ylabel=ylabel, size_pt=[width*72,full], box_pt=[left,top_pad,panel,height],
                          width_mm=width_mm, limits=list(ax.get_ylim()), seed=seed,
                          requested=requested, scale=scale, error=error, fonts=names,
                          diameter_pt=DOT_PT, target_spacing_pt=CLEAR_PT)
            if improve and not pack:
                layout.update(horizontal="compare exact-size horizontal placements")
            if pack:
                layout.update(target_spacing_pt=5.4, max_height_mm=countable_height_mm,
                              ticks_inside=pack["inside"], row_step_pt=pack["step"], seed=None)
            if include_zero:
                layout["include_zero"] = True
            if compact:
                layout["label_mode"] = "staggered" if stagger else "upright" if upright else "rotated"
            (out/"layout.json").write_text(json.dumps(layout, allow_nan=False))
            save_pdf(fig, out/"figure.pdf", names)
            fig.savefig(out/"figure.png", dpi=300)
            # Some SVG readers use only the first family. Prefer the checked
            # CJK family on Han text while retaining live, selectable text.
            if len(names)>1:
                for obj in fig.findobj(matplotlib.text.Text):
                    if any(ord(c)>=0x3000 for c in obj.get_text()):
                        obj.set_fontfamily(names[1:]+names[:1])
            fig.savefig(out/"figure.svg", dpi=300)
        finally:
            plt.close(fig)
    for name, head, data in [
        ("summary", ["group", "n", "mean", "low_"+error, "high_"+error], table),
        ("points", ["group", "plot_x", "value", "input_index_1based"], points),
    ]:
        with (out/(name+".csv")).open("w", newline="", encoding="utf8") as f:
            w = csv.writer(f)
            w.writerow(head)
            w.writerows(data)
    note = (f"{ylabel} by {xlabel or group} (equally spaced categories). Each circle is one "
            f"observation. Group counts are given as n. Diamonds are arithmetic means. "
            f"Bars show {MODES[error]} on original values for n >= 2. "
            f"Horizontal jitter only (seed {seed}). Vertical axis: {scale}.")
    if pack:
        note = (f"{ylabel}，按{xlabel or group}分类。每个圆点为一条原始测量记录，n 为记录数，同值逐条保留。"
                "仅在类别内横向排开，线性纵轴为实测值。菱形为算术均值，线段为均值上下各一倍样本标准差"
                "（分母 n−1），单例不画区间。各点对应原始测量记录，见随附点表。")
    if include_zero:
        note += " Zero is included on the linear reference scale."
    if compact:
        note += " The n row gives the number of recorded values in each column."
    if any(n == 1 for _, n, *_ in table):
        note += " A single observation has a mean but no error bar."
    if error != "sd":
        note += " Inference assumes independent observations. Check the sampling design."
    if scale != requested:
        note += " Linear fallback: observation or endpoint <= 0; all units retained."
    checked = verify_svg(out)
    if not pack:
        note += " Horizontal positions adjusted for spacing within categories."
    if checked["foreground_caps"]:
        note += " Dark foreground caps retain the true endpoints near a diamond."
    if checked["short"]:
        note += " Very short intervals (<1.2 pt) may appear as one line. Exact limits: "
        note += "; ".join(f"{z['group']} [{z['low']}, {z['high']}]" for z in checked["short"])+"."
    if checked["overlap_pairs"]:
        count = checked["overlap_pairs"]
        amount = "1 pair of circles overlaps" if count == 1 else f"{count} pairs of circles overlap"
        note += f" Warning: {amount}. Use the reported sample sizes to count observations."
        crowded = []
        for i, (g,n,*_) in enumerate(table):
            xy = [(x, y) for name,x,y,_ in points if name == g]
            def u(y):return math.log10(y) if scale == "log" else y
            lo,hi = map(u,layout["limits"])
            _, pairs = _pair_counts([(x*pitch, (u(y)-lo)*height/(hi-lo)) for x,y in xy])
            if pairs:
                label = "pair" if pairs == 1 else "pairs"
                crowded.append(f"{g} (n={n}, {pairs} {label})")
        if crowded:
            note += " Overlap by category: " + "; ".join(crowded) + "."
    (out/"caption.txt").write_text(note, encoding="utf8")
    with Image.open(out/"figure.png") as im:
        im.load()
        if abs(im.width-width*300) > 1:
            raise ValueError("wrong raster width")
    (out/"checked.json").write_text(json.dumps(checked))
    return table
