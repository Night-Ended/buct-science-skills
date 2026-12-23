"""Plot a declared calendar. No network or model calls."""
import csv
import hashlib
import io
import json
import math
import re
import tempfile
import xml.etree.ElementTree as ET
from datetime import date
from decimal import Decimal
from bisect import bisect_left, bisect_right
from itertools import combinations, groupby
from pathlib import Path

FILES = dict(figure="plot.png", vector="plot.svg", print_file="plot.pdf",
             trace="trace.csv", caption="caption.txt", script="run.py", qa="qa.json")


def need(ok, why):
    if not ok:
        raise ValueError(why)


def dump(path, x):
    path.write_text(json.dumps(x, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8")



def parse_json(data):
    def unique(pairs):
        d = {}
        for k,v in pairs:
            need(k not in d, f"重复键 {k!r}")
            d[k] = v
        return d

    def finite(s):
        v = float(s)
        need(math.isfinite(v), f"非法数值 {s}")
        return v

    obj = json.loads(data, object_pairs_hook=unique, parse_constant=finite, parse_float=finite)
    need(isinstance(obj,dict), "根须是对象")
    json.dumps(obj, ensure_ascii=False).encode("utf-8")
    return obj


def trace(dst, rows):
    with (dst/"trace.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def gap_text(block):
    # Compress consecutive equal missing states without combining different codes.
    out = []
    for (status, raw), batch in groupby(block, key=lambda r:(r["status"], r["raw"])):
        if status == "observed":
            continue
        first = last = next(batch)["time"]
        for z in batch:
            last = z["time"]
        out.append(first+("至"+last if last != first else "")+
                   (" 无行" if status == "absent" else f" 缺测码{raw!r}"))
    return "、".join(out) if out else "无缺测"


def calendar_ticks(dates, day, w, pad):
    last = len(dates)-1
    if not last:
        return [0]
    stride = max(1, math.ceil((last+2*pad)*(44 if day else 38)/w))
    if stride == 1:
        return list(range(last+1))
    # Calendar boundaries are snapped to their actual offsets, never evenly spaced.
    if not day:
        candidates = [i for i,d in enumerate(dates) if int(d)%stride == 0]
    elif last >= 365*3:
        candidates = [i for i,d in enumerate(dates) if d.endswith("-01-01")]
    elif last >= 60:
        candidates = [i for i,d in enumerate(dates) if d.endswith("-01")]
    else:
        candidates = range(0,last,stride)
    ticks = [0]
    for i in candidates:
        if i - ticks[-1] >= stride and last-i >= stride:
            ticks.append(i)
    if len(ticks)==1 and last>=2*stride:
        ticks.append(last//2)
    return ticks+[last]


def vertical_ticks(ax, locator):
    lo, hi = ax.get_ylim()
    values = [float(t) for t in locator.tick_values(lo,hi) if lo <= t <= hi]
    need(len(values)>=2, "plot 纵轴无法设置两个不同刻度")
    step = min(b-a for a,b in zip(values,values[1:]))
    exponent = math.floor(math.log10(max(map(abs, values))))
    if -3 < exponent < 5:
        exponent = 0
    suffix = f"e{exponent}" if exponent else ""
    for digits in range(17):
        labels = [f"{t/(10.**exponent):.{digits}f}"+suffix if t else "0" for t in values]
        if len(set(labels)) == len(values) and all(
                abs(float(label)-v) <= step*1e-5 for label,v in zip(labels,values)):
            ax.set_yticks(values, labels)
            return dict(values=values, labels=labels, exponent=exponent)
    raise ValueError("plot 纵轴数值过于接近，刻度无法可靠区分")


class ActiveY:
    """Fenwick tree over ranks of SVG y values for the active x-window."""
    def __init__(self, n):
        self.t = [0]*(n+1)

    def update(self, rank, change):
        k = rank+1
        while k < len(self.t):
            self.t[k] += change
            k += k & -k

    def prefix(self, end):
        c = 0
        while end:
            c += self.t[end]
            end -= end & -end
        return c

    def select(self, k):
        # 1-based occurrence -> 0-based rank
        i, step = 0, 1 << (len(self.t).bit_length()-1)
        while step:
            if i+step < len(self.t) and self.t[i+step] < k:
                i += step
                k -= self.t[i]
            step >>= 1
        return i


def neighbors(source, target, limit):
    ordered = sorted(target, key=lambda z:z["y_pt"])
    ys = [z["y_pt"] for z in ordered]
    rank = {z["ref"]:i for i,z in enumerate(ordered)}
    active = ActiveY(len(target))
    limit += 1e-9  # roundoff at exact contact of 6-decimal SVG coordinates
    left = right = 0
    for a in source:
        x, y = a["x_pt"], a["y_pt"]
        while right<len(target) and target[right]["x_pt"] <= x+limit:
            active.update(rank[target[right]["ref"]], 1)
            right += 1
        while left<right and target[left]["x_pt"] < x-limit:
            active.update(rank[target[left]["ref"]], -1)
            left += 1
        begin = active.prefix(bisect_left(ys, y-limit))
        end = active.prefix(bisect_right(ys, y+limit))
        if begin == end:
            continue
        # Within one target series, only one point can share the same date.
        same = [v for v in a["_same"] if v in rank]
        total = end-begin-len(same)
        need(total>=0, "plot.svg 同值点中心异常")
        if total:
            b = ordered[active.select(begin+1)]
            if b["ref"] in same:
                b = ordered[active.select(begin+2)]
            yield a, b, total


def conflicts(rows, styles, edge, caption):
    marker = [dict(symbol=s[2], size_pt=s[3], stroke_pt=edge, half_box_pt=(s[3]+edge)/2)
              for s in styles]
    groups = [[] for _ in styles]
    coincident = {}
    for i,z in enumerate(rows,1):
        z.update(ref=i,exact_refs="",near_count="",near_ref="")
        if z["status"]!="observed":
            continue
        groups[z["index"]].append(z)
        key = (z["offset"], Decimal(z["value"]))
        z["_same"] = coincident.setdefault(key, [])
        z["_same"].append(i)
        z["near_count"] = 0
    samples = {"exact":[], "near":[]}
    def sample(kind, a, b):
        def info(z):
            return {k:z[k] for k in ("ref","series","time","id","value","source_line","x_pt","y_pt")}
        samples[kind].append(dict(a=info(a), b=info(b), dx_pt=abs(a["x_pt"]-b["x_pt"]),
            dy_pt=abs(a["y_pt"]-b["y_pt"]), limit_pt=threshold(a["index"],b["index"])))
    def threshold(i,j):
        return marker[i]["half_box_pt"]+marker[j]["half_box_pt"]
    exact = 0
    for same in coincident.values():
        for i,j in combinations(same,2):
            exact += 1
            if len(samples["exact"])<8:
                sample("exact",rows[i-1],rows[j-1])
    near = 0
    for i,g in enumerate(groups):
        for j,target in enumerate(groups):
            for a,b,total in neighbors(g,target,threshold(i,j)):
                near += total
                a["near_count"] += total
                if not a["near_ref"]:
                    a["near_ref"] = b["ref"]
                if len(samples["near"])<8 and a["ref"]<b["ref"]:
                    sample("near",a,b)
    need(near%2==0, "plot.svg 近邻计数非对称")
    near //= 2
    affected = maximum = 0
    for group in groups:
        for z in group:
            same = [r for r in z.pop("_same") if r!=z["ref"]]
            z["exact_refs"] = "|".join(map(str,same))
            count = len(same)+z["near_count"]
            affected += int(count>0)
            maximum = max(maximum,count)
    if affected:
        caption.append(f"按成图尺寸检查，{affected} 个点可能难以分辨。未移动或合并观测，"
                       f"单点最多涉及 {maximum} 个其他点。近邻仅表示含描边的标记外框相交，"
                       "不等同于读数相同。")
        for kind, count, label in [("exact",exact,"同一期读数相同的重合"),("near",near,"其余近邻")]:
            def fmt(z):
                return f"{z['time']} {z['series']}={z['value']}（记录 {z['ref']}）"
            examples = [fmt(r["a"])+" 与 "+fmt(r["b"]) for r in samples[kind][:4]]
            if count:
                caption.append(f"{label}共 {count} 对"+("，举例" if len(examples)<count else "，")+
                               "；".join(examples)+"。")
        caption.append("记录号为 trace.csv 的 ref，逐点查 exact_refs、near_count 和 near_ref。")
    return dict(exact_pairs=exact, near_pairs=near, affected_points=affected, max_neighbors=maximum,
                markers=marker, examples=samples, rule="SVG |dx| and |dy| <= sum of half_box_pt; "
                "exact iff same date and equal decimal values, otherwise near. "
                "Per-point counts and example refs in trace.csv. Examples limited to 8 per class.")


def distinguish(projection, coordinate, raw, row, col, stage):
    key = Decimal(raw)
    prior, old_line, old_col = projection.setdefault(coordinate, (key, row, col))
    need(prior==key, f"data.csv:{row} {col} 与 data.csv:{old_line} {old_col} "
         f"原值不同但{stage}重合，精度不足，已停止出图")


def calendar(p, data, issues, *, missing_cells=None):
    wide = p["layout"] == "wide"
    day = p["grain"] in ("day", "week")
    names, codes = p["series"], p["missing"]
    need(p["layout"] in ("long", "wide") and p["grain"] in ("day", "week", "year"),
         "plan.json layout/grain")
    need(isinstance(names, list) and 1 <= len(names) <= 3 and
         isinstance(codes, list) and (missing_cells is not None or all(isinstance(c, str) for c in codes)),
         "plan.json series/missing")
    columns = [p["time"], p["id"], p["units"]] + (names if wide else [p["group"], p["value"]])
    need(all(isinstance(c, str) and c.strip() for c in columns + names + [p["unit"], p["ylabel"]])
         and len(set(columns)) == len(columns) and len(set(names)) == len(names),
         "plan.json 列角色、系列名须明确且各自唯一，单位和轴名须非空")

    for k in ("width_mm", "height_mm", "dpi"):
        need(type(p[k]) in (float,int) and 0<p[k]<math.inf, f"plan.json {k} 须为正数")
    for label in columns+names+[p["unit"],p["ylabel"]]:
        need(not re.search(r"[\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]", label),
             f"plan.json 不可见控制符 {label!r}")

    def serial(s):
        if day and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", s):
            return date.fromisoformat(s).toordinal()
        if not day and re.fullmatch(r"[0-9]{4}", s) and int(s):
            return int(s)
        raise ValueError("日期或年份格式错误")

    for k in ("start", "end"):
        try:
            serial(p[k])
        except Exception as e:
            raise ValueError(f"plan.json {k} {e}")
    a, b = serial(p["start"]), serial(p["end"])
    need(a <= b, "plan.json 起止倒置")
    step = 7 if p["grain"] == "week" else 1
    need(not (b-a)%step, "plan.json 周计划首尾必须相隔整周")
    dates = [date.fromordinal(i).isoformat() if day else f"{i:04}" for i in range(a, b+1, step)]
    reader = csv.reader(io.StringIO(data, newline=""), strict=True)
    header = next(reader, [])
    need(len(set(header)) == len(header) and set(columns) <= set(header),
         f"data.csv:1 重复列或缺列 {sorted(set(columns)-set(header))}")
    seen, obs, projection = {}, {}, {}
    while True:
        line = reader.line_num + 1
        try:
            row = next(reader, None)
        except csv.Error as e:
            raise ValueError(f"data.csv:{line} {e}")
        if row is None:
            break
        loc = f"data.csv:{line} "
        if len(row) != len(header):
            issues.append(loc+"列数不符")
            continue
        r = dict(zip(header, row))
        ident, t = r[p["id"]], r[p["time"]]
        loc += f"{p['id']}={ident!r} "
        if not ident.strip() or ident in seen or re.search(r"[\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]",ident):
            issues.append(loc + p["id"] + f" 为空、含控制符或重复，首行 {seen.get(ident)}")
        seen.setdefault(ident, line)
        if r[p["units"]] != p["unit"]:
            issues.append(loc + p["units"] + f" 单位与计划冲突，原值 {r[p['units']]!r}，要求 {p['unit']!r}，请按字典核对来源")
        try:
            need(a <= serial(t) <= b, "超出计划")
            need(not (serial(t)-a)%step, "未落在核准的七日间隔")
        except ValueError as e:
            issues.append(loc + p["time"]+f" 无效 {t!r} {e}")
            continue
        for s in names if wide else [r[p["group"]]]:
            if s not in names:
                issues.append(loc + p["group"] + f" 未声明的系列 {s!r}")
                continue
            k = (s, t)
            if k in obs:
                issues.append(loc + p["time"]+f" {s} 重复时间 {t!r}，首行 {obs[k]['source_line']}，原编号 {obs[k]['id']!r}")
                continue
            col = s if wide else p["value"]
            raw = r[col]
            is_code = raw in codes if missing_cells is None else (line,col) in missing_cells
            if not is_code:
                if (not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", raw)
                    or not math.isfinite(float(raw))
                    or (float(raw) == 0 and re.search("[1-9]", re.split("[Ee]", raw)[0]))):
                    issues.append(loc + col+f" 非法数值 {raw!r}")
                    continue
                try:
                    distinguish(projection, float(raw), raw, line, col, "浮点投影")
                except ValueError as e:
                    issues.append(loc + f"{col}={raw!r} " + str(e))
                    continue
            obs[k] = dict(source_line=line, id=ident, field=col, raw=raw,
                          status="missing_code" if is_code else "observed")
    rows = []
    for j, s in enumerate(names):
        for i, t in enumerate(dates):
            rec = obs.get((s, t), dict(source_line="", id="", field=s if wide else p["value"],
                                       raw="", status="absent"))
            rows.append(dict(index=j, series=s, time=t, offset=i, unit=p["unit"], **rec,
                             value=rec["raw"] if rec["status"] == "observed" else ""))
    if not any(r["value"] for r in rows):
        issues.append("data.csv 全计划无实测值")
    return dates, rows



def exported_marker(group, ids, j):
    """Read the shared SVG marker definition and the use's actual stroke."""
    uses = group.findall(".//{*}use")
    if not uses:
        return None
    link = "{http://www.w3.org/1999/xlink}href"
    target = uses[0].get(link) or uses[0].get("href")
    need(target and target.startswith("#"), "plot.svg 标记引用")
    need(all((u.get(link) or u.get("href"))==target and
             u.get("style")==uses[0].get("style") for u in uses), "plot.svg 标记样式变化")
    node = ids[target[1:]]
    css = {}
    for part in (node,uses[0]):
        for field in part.get("style","").split(";"):
            if ":" in field:
                k,v = field.split(":",1)
                css[k.strip()] = v.strip()
    path = node.get("d","")
    nums = [float(a) for a in path.split() if a not in {"M","L","C","z","Z"}]
    xs, ys = nums[::2], nums[1::2]
    w, h = max(xs)-min(xs), max(ys)-min(ys)
    stroke = float(css.get("stroke-width","1"))
    need(abs(w-h)<.002 and stroke>0 and css.get("stroke","none")!="none",
         "plot.svg 标记几何或描边异常")
    vertices = list(dict.fromkeys(zip(xs,ys)))
    if j==0:
        need("C" in path, "plot.svg 圆形路径异常")
        vertices = []
    else:
        need(len(vertices)==(4 if j==1 else 3), "plot.svg 多边形角点异常")
    declared = css.get("fill","black")
    opacity = float(css.get("opacity","1"))
    alpha = 0. if declared=="none" else float(css.get("fill-opacity","1"))*opacity
    stroke_alpha = float(css.get("stroke-opacity","1"))*opacity
    need(0<=alpha<=1 and stroke_alpha>0 and stroke_alpha<=1, "plot.svg 标记透明度")
    need(alpha==(0. if j<2 else 1.),"plot.svg 标记空实与图例不符")
    return dict(symbol=("o","s","^")[j],width_pt=w, height_pt=h,
                fill_opacity=alpha,stroke=css["stroke"],stroke_opacity=stroke_alpha,
                stroke_pt=stroke,vertices_pt=vertices, fill=declared if alpha else "none")


def clearance(a,b,style):
    """Distance between equal marker cores, less the two half strokes."""
    dx,dy = b["x_pt"]-a["x_pt"], b["y_pt"]-a["y_pt"]
    center = math.hypot(dx,dy)
    size,stroke = style["width_pt"],style["stroke_pt"]
    poly = style["vertices_pt"]
    if not poly:
        core = max(0.,center-size)
    else:
        shifted = [(x+dx,y+dy) for x,y in poly]
        edges = list(zip(poly,poly[1:]+poly[:1]))
        other = list(zip(shifted,shifted[1:]+shifted[:1]))
        def separated(a,b):
            u,v = a[1]-b[1],b[0]-a[0]
            proj = [u*x+v*y for x,y in poly]
            return abs(u*dx+v*dy) > max(proj)-min(proj)
        def distance(p,a,b):
            vx,vy = b[0]-a[0],b[1]-a[1]
            x,y = p[0]-a[0],p[1]-a[1]
            t = max(0,min(1,(x*vx+y*vy)/(vx*vx+vy*vy)))
            return math.hypot(x-t*vx,y-t*vy)
        core = 0.
        if any(separated(a,b) for a,b in edges):
            core = min(distance(p,a,b) for points,segments in ((poly,other),(shifted,edges))
                       for p in points for a,b in segments)
    return dict(dx_pt=abs(dx),dy_pt=abs(dy),center_pt=center,
                core_clearance_pt=core, clear_pt=max(0.,core-stroke),
                horizontal_clear_pt=abs(dx)-size-stroke, stroke_pt=stroke,
                size_pt=size, symbol=style["symbol"])


def gap_audit(rows,report,box,xlim,dpi):
    # One continuous interruption may contain both absent periods and codes.
    runs = []
    threshold = max(1.,72/dpi)
    for z in rows:
        z["gap_id"] = ""
    def endpoint(z):
        return {k:z[k] for k in ("time","source_line","id","ref","field","value","x_pt","y_pt")}
    for j,group in groupby(rows,lambda z:z["index"]):
        block = list(group)
        for missing,batch in groupby(block,lambda z:z["status"]!="observed"):
            if not missing:
                continue
            gap = list(batch)
            key = f"G{len(runs)+1}"
            for z in gap:
                z["gap_id"] = key
            first,last = gap[0],gap[-1]
            lo,hi = first["offset"],last["offset"]
            left = endpoint(block[lo-1]) if lo else None
            right = endpoint(block[hi+1]) if hi+1<len(block) else None
            codes = [{k:z[k] for k in ("time","ref","field","source_line","id","raw")}
                     for z in gap if z["status"]=="missing_code"]
            spans = []
            for absent,sub in groupby(gap,lambda z:z["status"]=="absent"):
                if absent:
                    g = list(sub)
                    spans.append(dict(start=g[0]["time"],end=g[-1]["time"],periods=len(g),
                                      source_line=None,id=None))
            place = ("internal" if left and right else "leading" if right else
                     "trailing" if left else "all_missing")
            center = box[0]+box[2]*((lo+hi)/2-xlim[0])/(xlim[1]-xlim[0])
            geom = None
            flag = "no_endpoint_pair"
            if place=="internal":
                geom = clearance(left,right,report[j]["exported_marker"])
                geom["clear_px"] = geom["clear_pt"]*dpi/72
                need(abs((left["x_pt"]+right["x_pt"])/2-center)<.002, "plot.svg 缺段时间坐标")
                if geom["clear_pt"] <= 1e-6:
                    flag = "marker_contact"
                elif geom["clear_pt"] < threshold:
                    flag = "narrow"
                elif geom["horizontal_clear_pt"] < threshold:
                    flag = "time_crowding"
                else:
                    flag = "endpoint_spacing_only"
            risk = flag in ("marker_contact","narrow","time_crowding")
            runs.append(dict(gap_id=key,series=first["series"],index=j,start=first["time"],
                             end=last["time"],periods=len(gap),missing_code=len(codes),
                             absent=len(gap)-len(codes),code_rows=codes,absent_ranges=spans,
                             trace_range=[first["ref"],last["ref"]],left=left,right=right,
                             position=place,geometry=geom,assessment=flag,at_risk=risk,
                             center_x_pt=center,locator="pending" if risk else "not_requested"))
    return dict(runs=runs, total=len(runs), internal=sum(r["position"]=="internal" for r in runs),
                at_risk=sum(r["at_risk"] for r in runs),
                marker_contact=sum(r["assessment"]=="marker_contact" for r in runs),
                threshold_pt=threshold, rule="Endpoint outlines only. Contact <= 1e-6 pt. "
                "Caution below max(1 pt,1 pixel) of clearance or horizontal clearance. "
                "No claim of visual separation. Other points, lines and print effects untested.")


def spanning(rows, n, gaps):
    """Only complete paths of ONE other series. readback has validated every edge."""
    paths = [rows[i:i+n] for i in range(0, len(rows), n)]
    limit = 0.75
    for g in gaps["runs"]:
        g["other_paths"] = []
        if g["position"] != "internal":
            continue
        left, right = g["left"], g["right"]
        a = (left["ref"]-1) % n
        b = (right["ref"]-1) % n
        need(b-a == g["periods"]+1, "trace.csv 缺段记录顺序")
        for j, group in enumerate(paths):
            if j == g["index"]:
                continue
            part = group[a:b+1]
            if any(p["status"]!="observed" for p in part):
                continue
            ends = ((left,part[0]),(right,part[-1]))
            need(all(u["time"]==v["time"] and abs(u["x_pt"]-v["x_pt"])<.002
                     for u,v in ends), "plot.svg 对照时间位置错误")
            dy = [abs(u["y_pt"]-v["y_pt"]) for u,v in ends]
            exact = all(Decimal(u["value"])==Decimal(v["value"]) for u,v in ends)
            if not exact and max(dy)>limit:
                continue
            g["other_paths"].append(dict(series=group[0]["series"],index=j,exact=exact,
                 end_dy_pt=dy,edge_count=b-a,
                 evidence=[{k:t[k] for k in ("ref","source_line","id","time","field","value")} for t in part]))
            g["at_risk"] = True
            g["locator"] = "pending"
    gaps.update(at_risk=sum(g["at_risk"] for g in gaps["runs"]),
                with_other_path=sum(bool(g["other_paths"]) for g in gaps["runs"]),
                other_limit_pt=limit,
                rule="Endpoint clearance plus uninterrupted observed same-series SVG edges "
                     "from another series, both endpoint ordinates within 0.75 pt. "
                     "No inference of unobserved values or claim of optical continuity.")


def source_note(dictionary, names, rows):
    # Only report an explicit declaration. Matching measurements alone do not imply provenance.
    notes = []
    for s in names:
        pat = r"(?:^|[。；\n])\s*"+re.escape(s)+r"列是同源副本(?=[。，；\n]|$)"
        if not re.search(pat, dictionary):
            continue
        data = {k:{r["time"]: Decimal(r["value"]) for r in rows
                   if r["series"]==k and r["status"]=="observed"} for k in names}
        need(data[s] and any(data[s].items() <= data[k].items() for k in names if k!=s),
             "dictionary.md 同源副本与实测记录不符，核对声明与读数")
        notes.append(f"据数据字典，{s}列是同源副本，仅作对照，不能当作独立观测。")
    return notes


def locate(fig,box,W,H,gaps,fp,can_name):
    """Associate one label with adjacent pointers only if their order is unambiguous."""
    from matplotlib.patches import Polygon
    renderer = fig.canvas.get_renderer()
    right = box[0]
    todo = sorted((g for g in gaps["runs"] if g["at_risk"]),key=lambda g:g["center_x_pt"])
    entries = [(x,list(block)) for x,block in groupby(todo, key=lambda g:g["center_x_pt"])]
    def put(slots, right):
        # Same timestamp => shared tip. Nearby timestamps => two distinct arrowheads.
        flat = [g for _,same in slots for g in same]
        first = flat[0]["gap_id"]
        key = "/".join(g["gap_id"] for g in flat)
        mid = (slots[0][0]+slots[-1][0])/2
        half = 1.8 if len(slots)==1 else min(1.8,(slots[1][0]-slots[0][0]-1.2)/2)
        names = "、".join(dict.fromkeys(g["series"] for g in flat))
        options = [key]
        if can_name and any(g["other_paths"] for g in flat):
            options.insert(0, f"{key} {names}缺测")
        for text in options:
            txt = fig.text(mid/W,1-(box[1]-11)/H,text,ha="center",va="center",
                           fontproperties=fp,color="#222222",gid="gap_label_"+first)
            bounds = txt.get_window_extent(renderer)
            if (min(bounds.x0,slots[0][0]-half)<right+3 or
                    max(bounds.x1,slots[-1][0]+half)>box[0]+box[2]-3 or
                    bounds.y0<H-box[1]+4 or bounds.y1>H-box[1]+19):
                txt.remove()
                continue
            for x, same in slots:
                tid = same[0]["gap_id"]
                pts = [((x+u)/W,1-(box[1]-v)/H) for u,v in [(0,1),(-half,4),(half,4)]]
                fig.add_artist(Polygon(pts,transform=fig.transFigure,facecolor="#222222",edgecolor="none",
                                       gid="gap_tip_"+tid))
                for g in same:
                    g.update(locator="shown",label=text,tip_id=tid,label_id=first)
            return max(bounds.x1,slots[-1][0]+half)
    i = 0
    while i<len(entries):
        x,group=entries[i]
        nxt=None
        if (i+1<len(entries) and 3.4<=entries[i+1][0]-x<18
                and len(group)==len(entries[i+1][1])==1
                and group[0]["series"]==entries[i+1][1][0]["series"]
                and group[0]["other_paths"] and entries[i+1][1][0]["other_paths"]):
            nxt=put(entries[i:i+2],right)
            if nxt is not None:
                right=nxt
                i+=2
                continue
        nxt=put([entries[i]],right)
        if nxt is None:
            for g in group:
                g.update(locator="no_space")
        else:
            right=nxt
        i+=1
    gaps["pointers"] = len({g["tip_id"] for g in todo if g["locator"]=="shown"})
    gaps["shown"] = sum(g["locator"]=="shown" for g in todo)
    gaps["paired"] = any(g.get("tip_id")!=g.get("label_id") for g in todo)


def verify_locators(dst,gaps):
    root = ET.parse(dst/"plot.svg")
    ids = {n.get("id"):n for n in root.iter() if n.get("id")}
    for g in gaps["runs"]:
        key = g.get("tip_id",g["gap_id"])
        tip = ids.get("gap_tip_"+key)
        shown = g["locator"]=="shown"
        need((tip is not None)==shown and ("gap_label_"+g.get("label_id",key) in ids)==shown,
             f"plot.svg 定位标签 {key}")
        if shown:
            path = tip.find(".//{*}path").get("d").split()
            g["tip_x_pt"] = float(path[1])
            need(abs(g["tip_x_pt"]-g["center_x_pt"])<.002, f"plot.svg 定位偏差 {key}")


def gap_caption(gaps,caption,*,mapped=False):
    if not gaps["total"]:
        return
    caption.append(f"共 {gaps['total']} 段缺测，其中 {gaps['internal']} 段两侧有实测点。"
                   f"核查到 {gaps['at_risk']} 段有辨认风险。局部交叉和印刷效果仍需目检。")
    if gaps["marker_contact"]:
        caption.append(f"{gaps['marker_contact']} 段两端标记相接或重叠，放大也可能看似连续，应按记录判断。")
    if gaps["with_other_path"]:
        caption.append(f"{gaps['with_other_path']} 段有其他系列的连线经过两端附近，"
                       "按两端纵向偏差各不超过 0.75 pt 核对。")
    if gaps["at_risk"]:
        if gaps["shown"]:
            caption.append(f"图框上方 {gaps['pointers']} 个指示符标出 {gaps['shown']} 个缺段的时间中心，不表示读数。")
        else:
            caption.append("图框上方无足够空间放置缺段编号，按下列时间定位。")
        if gaps["paired"]:
            caption.append("相邻两个指示符与上方编号按从左至右一一对应。")
        for g in gaps["runs"]:
            if not g["at_risk"]:
                continue
            m = g["geometry"]
            span = g["start"]+(" 至 "+g["end"] if g["periods"]>1 else "")
            notes = []
            why = {"marker_contact":"标记相接或重叠","narrow":"标记净距小",
                   "time_crowding":"横向间隔紧"}.get(g["assessment"])
            if why:
                notes.append(f"{why}，标记净距 {m['clear_pt']:.3f} pt。")
            for path in g["other_paths"]:
                detail = ("两端分别同值" if path["exact"] else
                          "两端读数未全部相同，最大纵向偏差 %.3g pt"%max(path["end_dy_pt"]))
                notes.append(f"{path['series']}有逐期实测并连线（{detail}），勿据此补读{g['series']}。")
            ends = ((f"追踪表 source_line 值 {g['left']['source_line']}、{g['right']['source_line']}") if mapped else
                    (f"源表第 {g['left']['source_line']}、{g['right']['source_line']} 行"))
            label = "图上未标，" if g["locator"]!="shown" else ""
            caption.append(f"{g['gap_id']} {label}{g['series']} {span} 断线（无行 {g['absent']} 期，"
                           f"缺测码 {g['missing_code']} 期），两端为{ends}。"+"".join(notes))
    caption.append("逐段来源见 trace.csv 的 gap_id 与 qa.json 的 gaps.runs。"
                   +("其他系列的行号及编号见 other_paths。" if gaps["with_other_path"] else ""))


def readback(dst, box, limits, count, original):
    root = ET.parse(dst/"plot.svg")
    ids = {node.get("id"): node for node in root.iter() if node.get("id")}
    with (dst/"trace.csv").open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    need(len(rows)==len(original) and all(
        all(str(v)==b.get(k) for k,v in a.items()) for a,b in zip(original,rows)),
        "trace.csv 字段读回异常")
    for z in original:
        z.update(x_pt="",y_pt="")
    x, y, w, h = box
    (l, r), (b, t) = limits
    report, heights = [], {}
    for j in range(count):
        group = [z for z in rows if int(z["index"]) == j]
        pts, edges, prev = [], [], None
        for z in group:
            if z["status"] != "observed":
                prev = None
                continue
            q = (x+w*(int(z["offset"])-l)/(r-l), y+h*(t-float(z["value"]))/(t-b))
            if prev is not None:
                edges.append(prev+q)
            pts.append(q)
            prev = q
        def check(exp, got, label):
            need(len(exp) == len(got) and all(abs(u-v) < .002
                 for a, c in zip(exp, got) for u, v in zip(a, c)),
                 f"plot.svg {label}_{j} 几何读回不符 {len(exp)} / {len(got)}")
        actual, segments = [], []
        for node in ids[f"points_{j}"].findall(".//{*}use"):
            actual.append((float(node.get("x")), float(node.get("y"))))
        for node in ids[f"line_{j}"].findall(".//{*}path"):
            a = None
            toks = node.get("d", "").split()
            for pos in range(0, len(toks), 3):
                cmd, sx, sy = toks[pos:pos+3]
                need(cmd in ("M", "L"), "plot.svg 非折线")
                c = (float(sx), float(sy))
                if cmd == "L":
                    segments.append(a+c)
                a = c
        observed = [r for r in group if r["status"]=="observed"]
        for z,expected,(px,py) in zip(observed,pts,actual):
            distinguish(heights, py, z["value"], z["source_line"], z["field"], "SVG 纵坐标")
            need(max(abs(expected[0]-px),abs(expected[1]-py))<.002,
                 f"data.csv:{z['source_line']} {z['field']} 绘图投影偏差超限")
        check(pts, actual, "points")
        check(edges, segments, "line")
        for z,(px,py) in zip((r for r in group if r["status"]=="observed"),actual):
            original[j*len(group)+int(z["offset"])].update(x_pt=px,y_pt=py)
        report.append(dict(series=group[0]["series"], n=len(actual), edges=len(segments),
                           exported_marker=exported_marker(ids[f"points_{j}"],ids,j),
                           missing_code=sum(z["status"] == "missing_code" for z in group),
                           absent=sum(z["status"] == "absent" for z in group)))
    return report


from fontTools.ttLib import TTFont
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.cu2quPen import Cu2QuPen
from fontTools.pens.ttGlyphPen import TTGlyphPen


def subset(src, chars, file):
    # Use only the styles and glyphs actually displayed. Keep the source notices.
    with TTFont(src, fontNumber=0) as face:
        if "CFF " not in face:
            raise ValueError("check Chinese font before PDF export")
        cmap = face.getBestCmap()
        if not chars <= cmap.keys():
            raise ValueError("missing characters in Chinese labels; choose another font")
        mapping = {n: cmap[n] for n in sorted(chars)}
        order = [".notdef"] + sorted(set(mapping.values()) - {".notdef"})
        scripts = face.getGlyphSet()
        upm = face["head"].unitsPerEm
        fb = FontBuilder(upm, isTTF=True)
        fb.setupGlyphOrder(order)
        fb.setupCharacterMap(mapping)
        glyphs = {}
        for name in order:
            pen = TTGlyphPen(None)
            scripts[name].draw(Cu2QuPen(pen, max_err=upm/2000, reverse_direction=True))
            glyphs[name] = pen.glyph()
        fb.setupGlyf(glyphs)
        fb.setupHorizontalMetrics({n: face["hmtx"][n] for n in order})
        h = face["hhea"]
        fb.setupHorizontalHeader(ascent=h.ascent, descent=h.descent, lineGap=h.lineGap)
        names = dict(familyName="FigureSubset", styleName="Regular",
                     fullName="FigureSubset Regular", psName="FigureSubset-Regular")
        for tag in (0, 13, 14):
            notice = face["name"].getDebugName(tag)
            if notice:
                names[tag] = notice
        fb.setupNameTable(names)
        fb.setupOS2(sTypoAscender=h.ascent, sTypoDescender=h.descent,
                    usWinAscent=h.ascent, usWinDescent=-h.descent)
        fb.setupPost()
        fb.font.recalcTimestamp = False
        for field in ("created", "modified"):
            setattr(fb.font["head"], field, getattr(face["head"], field))
        fb.save(file)



def deliver_pdf(fig, path, face, dpi):
    from matplotlib import text, font_manager
    src = Path(face)
    def write():
        fig.savefig(path, dpi=dpi, metadata={"CreationDate":None})
    with TTFont(src, fontNumber=0, lazy=True) as ft:
        if "glyf" in ft and src.suffix.lower()==".ttf":
            write()
            return "original TrueType"
        family = ft["name"].getDebugName(1) or ""
        need("CFF " in ft and family.startswith("Noto Sans CJK"),
             "PDF 字体不在已核验的 TrueType 或 Noto Sans CJK 范围内")
    labels = [obj for obj in fig.findobj(text.Text)
              if obj.get_text() and obj.get_fontproperties().get_file()==str(src)]
    need(labels, "未找到预期字形来源")
    points = {ord(ch) for obj in labels for ch in obj.get_text() if ch!="\n"}
    points.update(map(ord, "lp "))
    original = [obj.get_fontproperties().copy() for obj in labels]
    with tempfile.TemporaryDirectory() as folder:
        tmp = Path(folder)/"FigureSubset.ttf"
        subset(src, points, tmp)
        try:
            for obj,prop in zip(labels, original):
                clone = prop.copy()
                clone.set_file(str(tmp))
                obj.set_fontproperties(clone)
            write()
        finally:
            for obj,prop in zip(labels,original):
                obj.set_fontproperties(prop)
    return "temporary TrueType subset of "+family


def embedded_shapes(pdf):
    tags = []
    for fid, *rest in pdf[0].get_fonts():
        buf = pdf.extract_font(fid)[3]
        need(bool(buf), "plot.pdf 字体未嵌入")
        with TTFont(io.BytesIO(buf),lazy=True) as font:
            need("glyf" in font and "CFF " not in font, "plot.pdf 轮廓类型不匹配")
            tags.append(font["name"].getDebugName(6))
    need(tags and len(pdf)==1, "plot.pdf 缺少字体或非单页")
    return tags


def render(dst, p, dates, rows, dictionary):
    import matplotlib as mpl
    mpl.use("Agg")
    from matplotlib import font_manager as fm, pyplot as plt
    from matplotlib.lines import Line2D
    from matplotlib.markers import MarkerStyle
    from matplotlib._enums import JoinStyle
    from matplotlib.ticker import MaxNLocator
    from PIL import Image
    import fitz

    names = p["series"]
    ylabel = f"{p['ylabel']} ({p['unit']})"
    xlabel = "日期" if p["grain"] in ("day", "week") else "年份"
    chars = set("".join(names)+ylabel+xlabel+"0123456789.-+e")
    for font in sorted(fm.fontManager.ttflist, key=lambda e: (
            "SC" not in e.name, "Sans" not in e.name, e.style != "normal", e.weight != 400)):
        if set(map(ord, chars)) <= fm.get_font(font.fname).get_charmap().keys():
            break
    else:
        raise ValueError("plan.json series/ylabel/unit 无覆盖全部字形的字体")
    fp = fm.FontProperties(fname=font.fname, family=[font.name, "sans-serif"], size=9)
    mpl.rcParams.update({"text.usetex": False, "pdf.fonttype": 42, "svg.fonttype": "none", "path.simplify": False,
                         "axes.unicode_minus": False, "text.parse_math": False,
                         "font.size": 9, "svg.hashsalt": "calendar",
                         "savefig.bbox": None})
    dpi = p["dpi"]
    pixels = [round(p[k]*dpi/25.4) for k in ("width_mm", "height_mm")]
    if p.get("cap_height"):
        # Leave room for the vector canvas guard and PNG integer pixels/metre.
        bound = p["height_mm"]
        pixels[1] = min(math.floor(bound*dpi/25.4-.002),
                        math.floor(bound*round(dpi/.0254)/1000))
    W, H = [(n+.001)*72/dpi for n in pixels]
    fig = plt.figure(figsize=(W/72, H/72), dpi=72)
    ax = fig.add_axes([.18, .21, .77, .65])
    n = len(dates)
    styles = [("#14548B", "-", "o", 8), ("#B54708", "--", "s", 5), ("#222222", ":", "^", 3.5)]
    labels = ["蓝色实线空心圆", "橙色虚线空心方块", "黑色点线实心三角"]
    edge = 1.1
    handles, caption = [], []
    for j, s in enumerate(names):
        block = rows[j*n:(j+1)*n]
        vals = [float(z["value"]) if z["value"] else math.nan for z in block]
        color, ls, shape, size = styles[j]
        opts = dict(color=color, linewidth=1.4)
        mark = dict(marker=MarkerStyle(shape, joinstyle=JoinStyle.round), markersize=size, markeredgewidth=edge,
                    markerfacecolor="none" if j < 2 else color)
        handles.append(Line2D([], [], ls=ls, **opts, **mark))
        ax.plot(range(n), vals, ls=ls, gid=f"line_{j}", **opts)
        ax.plot(range(n), vals, ls="none", zorder=4, gid=f"points_{j}", **opts, **mark)
        count = sum(z["status"]=="observed" for z in block)
        caption.append(f"{s}（{labels[j]}）实测 n={count}/{n}，{gap_text(block)}。")
    ax.set_ylabel(ylabel, fontproperties=fp)
    day = p["grain"] in ("day", "week")
    ax.set_xlabel(xlabel, fontproperties=fp)
    ax.margins(y=.11)
    yt = vertical_ticks(ax, MaxNLocator(nbins=max(2, min(6, int(H/43)))))
    if yt["exponent"]:
        caption.append(f"纵轴记号 e{yt['exponent']} 表示乘以 10 的 {yt['exponent']} 次方，单位不变。")
    pad = max(.1, (n-1)*.04)
    ax.set_xlim(-pad, n-1+pad)
    ax.spines[["top","right"]].set_visible(False)
    ax.grid(axis="y", linewidth=.55, color="#D5DBDE")
    legend = fig.legend(handles, names, ncol=len(names), loc="upper center", prop=fp,
                        frameon=False, columnspacing=1.1, handletextpad=.5)
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    bounds = lambda artist: artist.get_window_extent(renderer)
    left = max(46, ax.bbox.x0-ax.yaxis.get_tightbbox(renderer).x0+8)
    top = H-bounds(legend).y0+21
    bottom, right = (51 if day else 40), 23
    w, h = W-left-right, H-top-bottom
    need(w > 90 and h > 55 and bounds(legend).width < W-6, "plan.json 尺寸不足以排版图例或轴")
    ax.set_position([left/W, bottom/H, w/W, h/H])
    ticks = calendar_ticks(dates,day,w,pad)
    ax.set_xticks(ticks, [dates[i].replace("-", "\n", 1) if day else dates[i] for i in ticks])
    fig.canvas.draw()
    ytexts = [a for a, tick in zip(ax.get_yticklabels(), ax.get_yticks())
              if ax.get_ylim()[0] <= tick <= ax.get_ylim()[1]]
    for artists in (ax.get_xticklabels(), ytexts):
        boxes = [bounds(a) for a in artists if a.get_visible()]
        need(not any(a.overlaps(b) for a,b in zip(boxes, boxes[1:])), "plot 刻度重叠")
    for artist in [*ax.get_xticklabels(), *ytexts, ax.xaxis.label, ax.yaxis.label,
                   ax.yaxis.offsetText, *legend.get_texts()]:
        if artist.get_visible() and artist.get_text():
            box = bounds(artist)
            need(artist.get_fontsize() >= 8 and box.x0 >= 0 and box.x1 <= W
                 and box.y0 >= 0 and box.y1 <= H, "plot 文字溢出或字号不足 "+artist.get_text())
    limits = (ax.get_xlim(), ax.get_ylim())
    box = [left, top, w, h]
    fig.savefig(dst/"plot.svg", dpi=dpi, metadata={"Date":None})
    report = readback(dst, box, limits, len(names), rows)
    for j,entry in enumerate(report):
        marker = entry["exported_marker"]
        if marker:
            need(abs(marker["width_pt"]-styles[j][3])<.002 and
                 abs(marker["stroke_pt"]-edge)<.002, "plot.svg 导出标记尺寸偏差")
    risk = conflicts(rows, styles[:len(names)], edge, caption)
    gaps = gap_audit(rows,report,box,limits[0],dpi)
    spanning(rows,n,gaps)
    caption[:0] = source_note(dictionary,names,rows)
    can_name = set(map(ord,"缺测、/")) <= fm.get_font(font.fname).get_charmap().keys()
    locate(fig,box,W,H,gaps,fp,can_name)
    gap_caption(gaps,caption,mapped=p.get("mapped_table",False))
    trace(dst, rows)
    if gaps["shown"]:
        fig.savefig(dst/"plot.svg", dpi=dpi, metadata={"Date":None})
        before = [(z["x_pt"],z["y_pt"]) for z in rows]
        need(readback(dst, box, limits, len(names), rows)==report and
             before==[(z["x_pt"],z["y_pt"]) for z in rows],
             "plot.svg 添加定位编号后数据、点径或几何变化")
        verify_locators(dst,gaps)
    # Re-read the final vector file after adding any gap indicators.
    from collections import Counter
    live = ET.parse(dst/"plot.svg").findall(".//{*}text")
    labels = Counter("".join(el.itertext()) for el in live)
    expected = Counter([xlabel, ylabel, *names])
    need(not expected-labels, "plot.svg 轴名或系列名称没有保留可编辑文字")
    fig.savefig(dst/"plot.png", dpi=dpi)
    conversion = deliver_pdf(fig,dst/"plot.pdf",font.fname,dpi)
    plt.close(fig)
    with Image.open(dst/"plot.png") as im:
        need(list(im.size)==pixels, "plot.png 尺寸")
        raster_mm = im.height*25.4/im.info["dpi"][1]
        im.verify()
    with fitz.open(dst/"plot.pdf") as pdf:
        embedded = embedded_shapes(pdf)
        need(abs(pdf[0].rect.width-W)<.01 and abs(pdf[0].rect.height-H)<.01, "plot.pdf 尺寸")
        heights = dict(png=raster_mm, pdf=pdf[0].rect.height*25.4/72,
                       svg=float(ET.parse(dst/"plot.svg").getroot().get("viewBox").split()[3])*25.4/72)
    if p.get("cap_height"):
        need(max(heights.values())<=p["height_mm"], "导出高度超限，核对图幅上限并重新生成。")
    dump(dst/"qa.json", dict(height_mm=heights,svg_verified=True, svg_live_text=len(live), gaps=gaps, series=report, png_px=pixels, dpi=dpi,
         page_pt=[W,H], axes_xywh_pt=box, xy_limits=limits, linear=True, tick_offsets=ticks,
         conflicts=risk, xticks=[dates[i] for i in ticks], yticks=yt,
         period_spacing_pt=w/(limits[0][1]-limits[0][0]) if n>1 else None,
         font=font.name, pdf_export=conversion, pdf_fonts=embedded, pdf_embedded=True, text_pt=9, monochrome="shape + dash",
         pending="最终印刷倍率下人工复核近邻点、重叠和字形"))
    text = (f"{p['ylabel']}（{p['unit']}）随时间的变化，{dates[0]} 至 {dates[-1]}，"
            f"按{'周' if p['grain']=='week' else '日' if day else '年'}计划共 {n} 期。两轴线性，横向距离对应实际期差。"
            "点为单次原始读数，零值保留。折线仅连接同系列相邻两期实测值，以显示方向与间隔。"
            "缺测码与无行处均断线，孤点独立显示，不插补。n 为实测期数，分母为计划期数。"
            "未估计误差，无误差条，不作统计推断。\n")
    (dst/"caption.txt").write_text(text+"\n".join(caption)+"\n", encoding="utf-8")
    return risk, gaps


def run(src, dst):
    dst.mkdir(parents=True, exist_ok=True)
    need(not any(dst.iterdir()),"请使用新的空输出目录，保留现有成品")
    issues = []
    out = dict(case_id=None, status="blocked", sources={}, change_log=[],
               uncertainty=["缺测原因、测量误差与代表性无法从读数确定"])
    try:
        docs = {}
        for stage in ("case.json","task.md","dictionary.md","data.csv","plan.json"):
            raw = (src/stage).read_bytes()
            out["sources"][stage] = hashlib.sha256(raw).hexdigest()
            docs[stage] = raw.decode("utf-8-sig")
            need(docs[stage].strip(), "空文件")
            if stage == "case.json":
                case = parse_json(docs[stage])
                out["case_id"] = case["case_id"]
                contract = case["output_contract"]
                if isinstance(contract, list):
                    out.update({name: None for name in FILES if name in contract})
        p = parse_json(docs["plan.json"])
        stage = "plan.json / data.csv"
        dates, rows = calendar(p, docs["data.csv"], issues)
        if not issues:
            stage = "case.json output_contract"
            need(isinstance(contract, list) and set(contract) <= set(out)|set(FILES),
                 "需要不支持的合同字段或格式")
            with tempfile.TemporaryDirectory(dir=dst) as tmp:
                d = Path(tmp)
                stage = "trace.csv"
                trace(d, rows)
                stage = "plot / export"
                risk, gaps = render(d, p, dates, rows, docs["dictionary.md"])
                if gaps["at_risk"]:
                    out["uncertainty"].append(f"{gaps['at_risk']} 段断口难以辨认，"
                                              "见 qa.json 的 gaps 和图注。")
                if risk["affected_points"]:
                    out["uncertainty"].append(f"{risk['affected_points']} 个标记涉重合或近邻风险，"
                                              "见 qa.json conflicts、图注与 trace.csv。")
                (d/"run.py").write_bytes(Path(__file__).read_bytes())
                for path in d.iterdir():
                    path.replace(dst/path.name)
                out.update(FILES, status="complete", change_log=[
                    "按计划系列及时间重排，每期留位。保留源 ID、单位和数值原文，未插补或合并。"])
    except Exception as exc:
        issues.append(f"{stage} {type(exc).__name__} {exc}")
    if issues:
        out["issues"] = issues
    dump(dst/"result.json", out)
    return out


if __name__ == "__main__":
    run(Path("/input"), Path("/app/output"))
