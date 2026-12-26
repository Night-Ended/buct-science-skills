#!/usr/bin/env python3
"""Reproducible, prespecified contrast B - A. See SKILL.md for the design gates."""
import argparse
import csv
import hashlib
import json
import math
import os
import re
import sqlite3
import sys
import tempfile
from collections import Counter
from contextlib import closing
from decimal import Decimal, getcontext
from pathlib import Path

import numpy as np
import scipy
from scipy import stats as st

getcontext().prec = 80
D = Decimal


class Stop(Exception):
    pass


def require(test, message):
    if not test:
        raise Stop(message)


def pack(x):
    return json.dumps(x, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def unique(pairs):
    out = {}
    for k, v in pairs:
        require(k not in out, f"JSON 重复键 {k!r}，核对原件并保留唯一的定义。")
        out[k] = v
    return out


def number(x):
    """No implicit NaN, locale conversion, rounding or tolerance for missing codes."""
    if isinstance(x, bool) or x is None:
        return None
    s = str(x)
    if len(s) > 512 or not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]{1,5})?", s):
        return None
    return D(s)


def real_collision(raw, codes):
    # A stored SQLite REAL cannot tell which of two decimal spellings was used.
    return type(raw) is float and any(float(code) == raw and code != number(raw) for code in codes)


def finite(x, field):
    z = number(x)
    require(z is not None and math.isfinite(float(z)) and (not z or float(z) != 0),
            f"{field} 须为可表示的有限十进制数。")
    return float(z)


def label(x):
    require(isinstance(x, (int, str, float, Decimal)) and not isinstance(x, bool)
            and str(x).strip() and (not isinstance(x, float) or math.isfinite(x)),
            "标识或组名为空、非标量或非有限值，须核对原键。")
    return str(x)


def fmt(x):
    return "不可估计" if x is None else f"{x:.7g}"


def md(x):
    return str(x).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("|", "&#124;").replace("\n", " ").replace("\r", " ")


def load_rows(path, p, r):
    records = []
    if "table" in p:
        name = p["table"]
        require(isinstance(name, str) and name.strip(), "table 需指定原库真实表名。")
        require(not any(Path(str(path) + x).exists() for x in ("-wal", "-journal")),
                "检测到数据库日志，请由数据方提供一致的离线快照。")
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as con:
            con.execute("PRAGMA query_only=ON")
            con.execute("PRAGMA trusted_schema=OFF")
            tables = [a[1] for a in con.execute("PRAGMA main.table_list")
                      if a[2] == "table" and not a[1].startswith("sqlite_")]
            r["tables"] = tables
            require(name in tables, f"找不到普通表 {name!r}，核对真实表名 {tables!r}。")
            sql_name = '"' + name.replace('"', '""') + '"'
            cur = con.execute("SELECT * FROM main." + sql_name)
            fields = [d[0] for d in cur.description]
            r["table"] = name
            r["schema"] = [{"field": t[1], "type": t[2], "pk": t[5]}
                           for t in con.execute("PRAGMA main.table_xinfo(" + sql_name + ")")]
            data = list(cur)
            r["sql_null_counts"] = {k: sum(row[i] is None for row in data) for i, k in enumerate(fields)}
    else:
        require(path.suffix.lower() == ".csv", "仅接受有表头的 CSV 或给定 table 的 SQLite 快照。")
        with path.open(encoding="utf-8-sig", newline="") as f:
            lines = f.readlines()
            reader = csv.reader(lines, strict=True)
            fields = next(reader, [])
            start = reader.line_num
            r["csv_header"] = "".join(lines[:start])
            data = []
            for row in reader:
                records.append(("".join(lines[start:reader.line_num]), start + 1, reader.line_num))
                data.append(row)
                start = reader.line_num
    r["fields"] = fields
    require(fields and all(k.strip() for k in fields) and len(set(fields)) == len(fields),
            "源字段空白或重名，请核正表头并保留源件。")
    return fields, data, records


def archive(fields, data, records, p):
    for i, cells in enumerate(data):
        raw = [({"blob_hex": v.hex()} if isinstance(v, bytes) else
                {"invalid_float": str(v)} if isinstance(v, float) and not math.isfinite(v) else v) for v in cells]
        row = dict(row=i+1, raw=pack(dict(zip(fields, raw)) if len(fields) == len(raw) else raw),
                   key="", group="", unit=p.get("unit", ""), status="held", reason="字段或设计未核实",
                   flags="", used=0)
        if records:
            line, first, last = records[i]
            row.update(source_text=pack(line), first_line=first, last_line=last)
        yield row


def check_plan(p):
    for k in ("file", "id", "group", "value", "groups", "design"):
        require(k in p, f"plan.json 缺少 {k}，请按任务和字典核定。")
    require(p["design"] in ("paired", "independent"), "仅处理独立或一对一配对，请核对设计或交由分层/重复测量分析。")
    require(isinstance(p["id"], list) and p["id"], "id 须为非空字段数组，不能据行号猜配对。")
    names = p["id"] + [p["group"], p["value"]]
    require(all(isinstance(v, str) and v.strip() for v in names) and len(set(names)) == len(names),
            "ID、条件和终点必须是不同的原字段。")
    require(type(p["groups"]) is list and len(p["groups"]) == 2 and
            len(set(map(label, p["groups"]))) == 2, "groups 必须给定两个不同组，顺序为第一组 A、第二组 B。")
    require(p.get("duplicates", "error") in ("error", "collapse_identical"), "未知重复处理方式，请先查字典。")
    require(isinstance(p.get("missing", []), list), "missing 须为数组。")
    for k in ("metric", "unit"):
        if k in p:
            require(isinstance(p[k], str) and p[k].strip(), f"请核对 {k}。")
    return names


def prepare(data, fields, p, rows, r):
    a, b = map(label, p["groups"])
    paired = p["design"] == "paired"
    codes = p.get("missing", [])
    numeric = {number(x) for x in codes if x is not None and not isinstance(x, str)}
    require(None not in numeric, "数值缺失码不合法，需查字典。")
    text = {x for x in codes if isinstance(x, str)}
    buckets, errors, present = {}, [], {}

    def reject(row, why):
        row.update(status="conflict", reason=why)
        errors.append(f"记录 {row['row']} {why}")

    key_types = {}
    for row, cells in zip(rows, data):
        if len(fields) != len(cells):
            reject(row, "列数与表头不符")
            continue
        d = dict(zip(fields, cells))
        try:
            key = tuple(label(d[x]) for x in p["id"])
            signature = tuple(type(d[x]).__name__ for x in p["id"])
            require(key_types.setdefault(key, signature) == signature,
                    "同一标识在原库有不同存储类型，请核实是否同一对象")
            group = label(d[p["group"]])
            row.update(key=pack(key), group=pack(group))
            require(group in (a, b), "条件不属于计划中的两组，核对筛选范围")
            present.setdefault(key, set()).add(group)
            v = d[p["value"]]
            require(not real_collision(v, numeric),
                    f"{p['value']}={v!r} 的 REAL 精度不足以区分缺测码，请核对十进制原文")
            z = number(v)
            absent = (v is None and None in codes) or (isinstance(v, str) and v in text) or z in numeric
            if absent and p.get("missing_policy","exclude") == "stop":
                raise Stop(f"键 {key!r} 的 {group!r} {p['value']} 缺测须先复核，核准后再算")
            if not absent:
                require(z is not None, "未声明的非数值或空值，核实读数和缺失码")
                require(not z or (-135 <= z.adjusted() <= 135 and len(z.as_tuple().digits) <= 65),
                        "数值超出可靠精度范围，请核对单位或使用高精度工具")
            row["_z"] = None if absent else z
            row["value"] = pack(v)
            buckets.setdefault(key, {}).setdefault(group, []).append(row)
        except Stop as ex:
            reject(row, str(ex))

    counts = [0, 0]
    x, y = [], []
    for key, by_group in buckets.items():
        if not paired and len(by_group) > 1:
            for copies in by_group.values():
                for row in copies:
                    reject(row, "独立设计出现跨组同一 ID")
            continue
        active = {}
        for g, copies in by_group.items():
            one = copies[0]
            if len(copies) > 1:
                identical = all(o["raw"] == one["raw"] for o in copies)
                if not identical or p.get("duplicates") != "collapse_identical":
                    for row in copies:
                        reject(row, "同键不同内容，需核正" if not identical else "重复记录未获字典合并许可")
                    continue
                for row in copies[1:]:
                    row.update(status="duplicate", reason=f"全行相同，按计划归入记录 {one['row']}")
            active[g] = one
            counts[int(g == b)] += 1
        if paired and p.get("missing_policy") == "stop" and len(present[key]) < 2:
            absent_group = b if a in present[key] else a
            for row in active.values():
                reject(row, f"键 {key!r} 缺少配对行 {p['group']}={absent_group!r}，请核对登记表")
            continue
        incomplete = paired and (len(active) != 2 or any(o["_z"] is None for o in active.values()))
        for g, row in active.items():
            if row["_z"] is None:
                row.update(status="missing", reason="字典缺失码，整对不入算" if paired else "字典缺失码")
            elif incomplete:
                row.update(status="unmatched", reason="另一条件读数缺失" if len(active) == 2 else "缺少唯一匹配记录")
            else:
                (x if g == a else y).append(row)
                row.update(status="included", reason="满足计划", used=1)
    r["audit"] = dict(raw_rows=len(rows), unique_by_group=counts, keys=len(buckets))
    for tag, name in zip(("A", "B"), (a, b)):
        selected = [row for row in rows if row["group"] == pack(name)]
        r["audit"][tag] = dict(source=len(selected), excluded_by_reason=dict(Counter(
            row["status"] for row in selected if row["status"] != "included")),
            missing_codes=dict(Counter(row["value"] for row in selected if row["status"] == "missing")))
    if errors:
        for row in rows:
            if row["used"]:
                row.update(status="held", used=0, reason="全表存在冲突，暂缓分析")
        raise Stop(f"共 {len(errors)} 条冲突。{'；'.join(errors[:6])}。请核对原件和计划，逐行见 trace.csv。")
    return x, y


class Sample:
    """Shift in decimal before binary64 calculations to preserve small paired changes."""
    def __init__(self, values):
        self.n = len(values)
        self.values = values
        self.total = sum(values, D(0))
        self.origin = values[0]
        self.v = np.array([float(v - self.origin) for v in values])
        self.m = math.fsum(self.v) / self.n
        self.ssq = math.fsum((z - self.m)**2 for z in self.v)

    def moment(self, skip=None):
        if skip is None:
            return self.n, self.total / self.n, self.ssq
        n = self.n - 1
        z = self.v[skip]
        m = self.m - (z - self.m) / n
        ss = self.ssq - (z - self.m) * (z - m)
        if ss <= self.ssq * 1e-9:
            left = np.delete(self.v, skip)
            m = math.fsum(left) / n
            ss = math.fsum((v - m)**2 for v in left)
        return n, (self.total - self.values[skip]) / n, float(ss)

    def describe(self, records, tag):
        q = np.quantile(self.v, [0, .25, .5, .75, 1])
        width = 1.5 * (q[3] - q[1])
        ix = np.flatnonzero((self.v < q[1] - width) | (self.v > q[3] + width))
        for i in ix:
            for row in records[i]:
                row["flags"] += tag + ":IQR "
        desc = dict(zip(("min", "q1", "median", "q3", "max"), [float(self.origin + D(str(z))) for z in q]))
        desc["mean_decimal"] = str(self.moment()[1])
        desc.update(n=self.n, mean=float(self.moment()[1]), sd=math.sqrt(self.ssq / (self.n-1)) if self.n > 1 else None,
                    iqr_flags=len(ix), shapiro_p=None)
        if 3 <= self.n <= 5000 and self.ssq > 0:
            p = float(st.shapiro(self.v / max(abs(self.v)))[1])
            desc["shapiro_p"] = p if math.isfinite(p) else None
        return desc


def infer(moments, alpha, delta):
    n = [m[0] for m in moments]
    est = float(moments[-1][1] - moments[0][1]) if len(n) == 2 else float(moments[0][1])
    ans = dict(n=n if len(n) == 2 else n * 2, estimate=est, se=None, df=None, t=None, p=None, ci=None)
    if min(n) < 2:
        return ans
    terms = [s / (k*(k-1)) for k, _, s in moments]
    v = sum(terms)
    if v <= 0:
        return ans
    se = math.sqrt(v)
    df = 1 / sum((u / v)**2 / (k-1) for u, k in zip(terms, n))
    t = est / se
    pad = float(st.t.isf(alpha/2, df)) * se
    require(all(map(math.isfinite, (t, pad, est))), "推断超出浮点表示范围，请核验单位。")
    low, high = est - pad, est + pad
    pv = float(2*st.t.sf(abs(t), df))
    require(pv > 0 and low < high, "尾概率或区间超出浮点分辨率，请用高精度方法复核。")
    ans.update(se=se, df=df, t=t, p=pv, ci=[low, high],
               confidence=1-alpha, significant=pv < alpha,
               direction="B>A" if est > 0 else "B<A" if est < 0 else "B=A",
               statistical="正向显著" if pv < alpha and est > 0 else "负向显著" if pv < alpha else "未达显著")
    if delta is None:
        decision = "未提供实际阈值"
    elif low > delta:
        decision = "区间支持正向超过门槛"
    elif high < -delta:
        decision = "区间支持负向超过门槛"
    elif low > -delta and high < delta:
        decision = "区间完全在门槛内"
    else:
        decision = "区间触及或跨越门槛，尚难判定"
    ans["practical"] = decision
    if delta is not None:
        ans["above_positive_threshold"] = ("支持 B − A 超过正门槛" if low > delta else
                                            "区间整体低于正门槛" if high < delta else "未能判定是否超过正门槛")
    return ans


def sensitivity(samples, groups, base, alpha, delta, out):
    vals, switches, missing = [], [], 0
    changes = Counter()
    moms = [s.moment() for s in samples]
    with (out / "sensitivity.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["omit", "key", "estimate", "p", "ci_low", "ci_high", "statistical", "practical",
                    "source_row", "paired_row", "direction", "changes"])
        for i, (sample, records) in enumerate(zip(samples, groups)):
            tag = "pair" if len(groups) == 1 else "AB"[i]
            for j, row in enumerate(records):
                trial = moms.copy()
                trial[i] = sample.moment(j)
                s = infer(trial, alpha, delta)
                vals.append(s["estimate"])
                different = []
                if s["ci"] is None:
                    missing += 1
                else:
                    different = [k for k in ("direction", "significant", "practical") if s[k] != base[k]]
                    if different:
                        changes.update(different)
                        switches.append([tag, row["row"]])
                w.writerow([tag, row["key"], s["estimate"], s["p"], *(s["ci"] or [None, None]),
                            s.get("statistical"), s.get("practical"), row["row"], row.get("mate"),
                            s.get("direction"), ",".join(different)])
    return dict(trials=len(vals), unavailable=missing, changed=len(switches), first_changes=switches[:5],
                changes=dict(changes),
                estimate_range=[min(vals), max(vals)], file="sensitivity.csv")


def font(plt):
    from matplotlib import font_manager
    names = sorted({f.name for f in font_manager.fontManager.ttflist})
    cjk = next((n for n in names if any(v in n.lower() for v in
                ("noto sans cjk", "wenquanyi", "source han sans", "pingfang", "yahei"))), None)
    plt.rcParams["font.sans-serif"] = ([cjk] if cjk else []) + ["DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False
    plt.rcParams["text.parse_math"] = False
    return bool(cjk)


def checks(samples, est, alpha):
    # Center before converting the resampled means back to the original contrast.
    rng = np.random.default_rng(7201)
    xs = [a.v - a.m for a in samples]
    res = dict(seed=7201, resamples=2000, levene_p=None)
    if len(xs) == 2:
        with np.errstate(divide="ignore", invalid="ignore"):
            pv = float(st.levene(*xs, center="median").pvalue)
        if math.isfinite(pv):
            res["levene_p"] = pv
    shifts, clipped = [], []
    for x in xs:
        n = len(x)
        batch = max(1, min(200, 500000 // n))
        shifts.append(np.concatenate([x[rng.integers(n, size=(min(batch, 2000-i), n))].mean(1)
                                      for i in range(0, 2000, batch)]))
        clipped.append(float(np.clip(x, *np.quantile(x, [.1,.9])).mean()))
    def diff(a):
        return est + a[-1] - (a[0] if len(a) == 2 else 0)
    res["percentile"] = np.quantile(diff(shifts), [alpha/2, 1-alpha/2]).tolist()
    res["winsor10"] = diff(clipped)
    return res


def plot(samples, r, out):
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["MPLCONFIGDIR"] = tmp
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.ticker import MaxNLocator
        zh = font(plt)
        fig, axes = plt.subplots(1, 3, figsize=(12, 4), constrained_layout=True)
        colors = ["#08786d", "#ae492b"]
        ax, qq, effect = axes
        paired = len(samples) == 3
        values = samples[0].values + samples[1].values
        offset = D(0)
        if max(abs(min(values)), abs(max(values))) > D("1e5") * (max(values)-min(values)):
            offset = values[0]
            if offset:
                r["plot_origin"] = str(offset)
        u, v = [np.array([float(z-offset) for z in s.values]) for s in samples[:2]]
        if paired and len(u) < 301:
            ax.plot([0, 1], np.stack([u, v]), color="#83939e", alpha=.25, lw=.7)
        rng = np.random.default_rng(103)
        for i, z in enumerate((u, v)):
            jitter = np.zeros(len(z)) if paired and len(u) < 301 else rng.uniform(-.14, .14, len(z))
            ax.scatter(i+jitter, z, s=15, alpha=.55, color=colors[i], edgecolors="none")
            ax.plot([i-.2, i+.2], [np.mean(z)]*2, color="#121212", lw=2)
        ax.set(xticks=[0, 1], xticklabels=["A", "B"], xlim=(-.42, 1.42), title="Observations and means",
               ylabel="Value minus origin (see report)" if offset else "Original units")
        for i, s in enumerate(samples[2:] if paired else samples):
            if s.ssq <= 0:
                continue
            q = st.norm.ppf((np.arange(s.n)+.5)/s.n)
            z = np.sort((s.v - s.m)/math.sqrt(s.ssq/(s.n-1)))
            qq.scatter(q, z, label="B - A" if paired else "AB"[i], color=colors[i], alpha=.7, s=10)
        if qq.collections:
            qq.legend(frameon=False)
        qq.plot([-2, 2], [-2, 2], "--", color=".55", lw=1)
        qq.set(title="Normal Q-Q", xlabel="Expected", ylabel="Standardized observed")
        s = r["stats"]
        d = r["threshold"]
        if d is not None:
            effect.axvspan(-d, d, color="#e7ecce")
        effect.axvline(0, color=".55", lw=1)
        if s["ci"]:
            effect.plot(s["ci"], [1, 1], "|-", color="#163a54", lw=2, ms=12)
        effect.scatter(s["estimate"], 1, color="#163a54", zorder=3)
        ticks, names = [1], ["Primary"]
        if "sensitivity" in r:
            effect.plot(r["sensitivity"]["estimate_range"], [0, 0], "|-", lw=2, ms=12, color=colors[1])
            ticks.append(0)
            names.append("Omit one")
        effect.xaxis.set_major_locator(MaxNLocator(5))
        effect.set(yticks=ticks, yticklabels=names, ylim=(-.55, 1.55), xlabel=f"B - A ({r['unit']})",
                   title=f"Estimate and {100*(1-r['alpha']):g}% CI" if s["ci"] else "Estimate only")
        for a in axes:
            for side in ("top", "right"):
                a.spines[side].set_visible(False)
            a.tick_params(labelsize=8)
        if zh:
            fig.suptitle(f"{r['metric']}（{r['unit']}）    B = {r['groups'][1]}    A = {r['groups'][0]}    " +
                         ("配对差" if paired else "独立组均差"), fontsize=12)
        fig.savefig(out / "figure.png", dpi=160)
        plt.close(fig)
        r["figure"] = "figure.png"


def report(r):
    lines = [f"# {md(r['case_id'])} · {r['status']}", ""]
    if r["status"] != "complete":
        lines += ["**交付受限，请先处理以下事项。**", ""] + ["- " + md(q) for q in r["issues"]]
    if "stats" in r and "estimate" in r["stats"]:
        s, unit = r["stats"], md(r["unit"])
        pct = fmt(100*(1-r["alpha"]))
        delta = r["threshold"]
        paired = r["design"] == "paired"
        lines += ["", f"## {md(r['metric'])}（{unit}）",
                  f"A = {md(r['groups'][0])}，B = {md(r['groups'][1])}。"
                  f"按 B − A 计算，原量纲效应为 **{fmt(s['estimate'])} {unit}**。"
                  + (f"基于 {s['n'][0]} 个完整对。" if paired else f"A 组 {s['n'][0]} 个单位，B 组 {s['n'][1]} 个单位。"),
                  "", f"预设双侧 {r['method']}，α = {fmt(r['alpha'])}，零假设为总体均值差等于 0。"]
        if s["ci"]:
            pv = fmt(s["p"]) if s["p"] else "数值计算下溢，未能解析尾部概率"
            direction = "高于" if s["estimate"] > 0 else "低于" if s["estimate"] < 0 else "等于"
            lines += ["", f"**统计证据**　{s['statistical']}。SE = {fmt(s['se'])}，df = {fmt(s['df'])}，"
                      f"t = {fmt(s['t'])}，双侧 p = {pv}。B 样本均值{direction} A。"
                      + ("数据支持总体均值差偏离 0。" if s["significant"] else "当前证据不足以排除零差，也不能证明两组相同。"),
                      "", f"**不确定性**　{pct}% CI 为 [{fmt(s['ci'][0])}, {fmt(s['ci'][1])}] {unit}。"
                      "区间描述假设成立时与数据相容的均值差范围，未涵盖选择偏差和测量系统误差。"]
            if delta is not None:
                relation = "大于" if abs(s["estimate"]) > delta else "等于" if abs(s["estimate"]) == delta else "小于"
                lines += ["", f"**实践意义**　点估计的绝对值{relation} {fmt(delta)} {unit}。{s['practical']}。"
                          f"若只问 B − A 是否超过 +{fmt(delta)}，{s['above_positive_threshold']}。"
                          "按 ±门槛与区间严格比较，边界相等保留不确定性。正负仅指方向，未评定获益，也未作正式等效性检验。"]
            else:
                lines += ["", "**实践意义**　缺少有依据的门槛，暂不判断。"]
        if "checks" in r:
            chk = r["checks"]
            low, high = chk["percentile"]
            lines += ["", f"另按{'整对' if paired else '各组内独立单位'}重抽 2000 次（种子 7201），{pct}% 百分位区间 "
                      f"[{fmt(low)}, {fmt(high)}]。在{'差值内' if paired else '组内'}按 10% 和 90% 分位缩尾的均差为 "
                      f"{fmt(chk['winsor10'])} {unit}。仅核查极端值影响，保留原始主分析。"]
            if not paired:
                lines.append(f"中位数中心 Levene p 为 {fmt(chk['levene_p'])}。")
        lines += ["", "## 入算分布与诊断", "",
                  "|变量|n|均值|SD|最小|Q1|中位|Q3|最大|IQR 标记数|Shapiro p|",
                  "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
        for k, d in r["description"].items():
            lines.append("|" + k + "|" + "|".join(fmt(d[j]) for j in
                ("n", "mean", "sd", "min", "q1", "median", "q3", "max", "iqr_flags", "shapiro_p")) + "|")
        lines += ["", ("配对分析要求对与对独立，检查 B − A 差值的正态性和极端差。"
                       if paired else "Welch 不要求方差相等，要求单位相互独立，分别检查 A、B 组的偏态和厚尾。"),
                  "IQR 规则标出落在 [Q1 − 1.5 IQR, Q3 + 1.5 IQR] 外的点，只复核原记录，不自动删除。"
                  "Shapiro–Wilk 只在 3 至 5000 个非常量观测时提供，诊断提示线为 0.05，独立于主检验 α。结合 Q-Q 图看尾部，不据此切换检验。"]
        if "plot_origin" in r:
            lines.append(f"\n原始读数有很大的公共基数。表中绝对量可能因展示精度看似相同，"
                         f"请查 result.json 的 mean_decimal 及逐行原文。左图读数统一减去 {r['plot_origin']}，单位不变。")
        for k, d in r["description"].items():
            if paired == (k == "B-A"):
                if d["n"] < 10:
                    lines.append(f"\n{k} 样本较少，难以验证分布假设，区间和 p 值需谨慎解释。")
                if d["sd"] == 0:
                    lines.append(f"\n{k} 为常量，请核查分辨率、取整与记录方式。")
                if d["iqr_flags"] or (d["shapiro_p"] is not None and d["shapiro_p"] < .05):
                    lines.append(f"\n{k} 有异常点或偏离正态的信号，请按 trace.csv 核对尾部，评估个别单位对均值的影响。")
        if "sensitivity" in r:
            t = r["sensitivity"]
            lo, hi = map(fmt, t["estimate_range"])
            lines += ["", "## 若有一个统计单位需要复核",
                      f"每次略去一个{'完整对' if paired else '独立单位'}重算，{t['trials']} 次效应范围 [{lo}, {hi}] {unit}。"
                      f"其中 {t['unavailable']} 次无法推断，可推断者中 {t['changed']} 次判断有变化。"
                      f"点估计方向变化 {t['changes'].get('direction',0)} 次，显著性变化 {t['changes'].get('significant',0)} 次，"
                      f"门槛判断变化 {t['changes'].get('practical',0)} 次，同一次可涉及多项。"
                      + ("结论对个别单位敏感。" if t["changed"] else "可判定的复算未见分类变化。" if t["unavailable"] < t["trials"] else "敏感性无法充分判断。"),
                      "详见 [逐次结果](sensitivity.csv)。这只反映单个单位的影响，范围不是置信区间，不能排除系统缺失或多点共同影响。"]
        if r.get("figure"):
            lines += ["", "![Observations, Q-Q and B minus A](figure.png)", "",
                      f"左图读数单位为 {unit}，黑线为均值。配对数不超过 300 时连接同一对象。"
                      "中图比较标准化观测与理论正态分位。右图展示主效应和可用区间，浅色带表示已提供的 ±门槛，下方横线为逐一略去后的点估计范围（如可算）。"]
    lines += ["", "## 数据审计", ""] + ["- " + md(x) for x in r["change_log"]]
    if "table" in r:
        lines.append(f"- 数据库表 {md(r['table'])}，已核对实际字段及 SQL NULL 计数，详见 result.json 的 schema 和 sql_null_counts。")
    for tag in ("A","B"):
        if tag in r.get("audit", {}):
            group = r["audit"][tag]
            lines.append(f"- {tag} 原始 {group['source']} 行，去除获准重复件后缺测码计数 {md(pack(group['missing_codes']))}。")
    if r.get("trace"):
        lines.append("\n[逐行追溯](trace.csv) 中 row 是本次读取的记录序号，匹配以联合键为准。raw 为源字段，key 为按计划排列的 JSON 数组。"
                     "CSV 的 source_text 为含换行的记录原文 JSON 字符串。配对入算行另给对方序号 mate 和十进制差 difference。")
    lines += ["", "## 边界与复核", ""] + ["- " + md(x) for x in r["uncertainty"]]
    lines += ["", "输入文件及 SHA-256 见 result.json。使用同一只读输入和新输出目录复算。", "",
              "```sh", "python3 -B replay.py --input /input --output ./review" + (" --plan order.json" if r.get("external_plan") else ""), "```", ""]
    return "\n".join(lines)


def analyze(root, out, r, rows, plan=None):
    def source(name):
        require(isinstance(name, str) and name and not Path(name).is_absolute(), "输入须用相对路径。")
        path = (root / name).resolve()
        require(path.is_relative_to(root) and path.is_file(), f"缺少输入或路径越界 {name!r}，请提供原件。")
        if name not in r["sources"]:
            r["sources"].append(name)
        r["sha256"][name] = hashlib.sha256(path.read_bytes()).hexdigest()
        return path

    def metadata(name):
        def invalid(x):
            raise Stop(f"{name} 非法常数 {x}，请核查 JSON。")
        doc = json.loads(source(name).read_text("utf-8-sig"), parse_float=D, object_pairs_hook=unique, parse_constant=invalid)
        require(isinstance(doc, dict), f"{name} 须是对象。")
        return doc

    c = metadata("case.json")
    require(type(c.get("case_id")) in (str, int) and str(c["case_id"]).strip(), "请提供原始 case_id。")
    r["case_id"] = c["case_id"]
    contract = c.get("output_contract",[])
    require(isinstance(contract, list) and all(isinstance(k, str) and k for k in contract),
            "output_contract 需按原合同转接为必填字段数组。")
    r["contract"] = contract
    for entry in c.get("input_files", []):
        d = {"path": entry} if isinstance(entry, str) else entry
        name = d["path"].removeprefix("/input/")
        f = source(name)
        digest = r["sha256"][name]
        require(d.get("sha256",digest)==digest and d.get("bytes",f.stat().st_size)==f.stat().st_size,
                f"清单与原件不符 {name}，请核实版本。")
    for name in ("task.md", "dictionary.md"):
        require(source(name).read_text("utf-8-sig").strip(), f"{name} 为空，需核对设计和字段意义。")
    if plan:
        plan = plan.resolve()
        require(plan.is_file() and not plan.is_relative_to(out), "计划缺失或位于输出目录。")
        (out / "order.json").write_bytes(plan.read_bytes())
        r["external_plan"] = "order.json"
        r["sha256"]["external_plan"] = hashlib.sha256(plan.read_bytes()).hexdigest()
        p = json.loads(plan.read_text("utf-8-sig"), parse_float=D, object_pairs_hook=unique)
    else:
        p = metadata("plan.json")
    extra = set(p) - set("file table id group value unit metric groups design alpha threshold missing duplicates missing_policy".split())
    require(not extra, f"单比较有未处理字段 {sorted(extra)}，核实是否应走 study.py 或另行适配。")
    require(p.get("missing_policy","exclude") in ("stop","exclude"), "核实缺测规则。")
    names = check_plan(p)
    paired = p["design"] == "paired"
    alpha = finite(p.get("alpha", .05), "alpha")
    require(0 < alpha < 1, "alpha 必须在 0 与 1 之间。")
    delta = finite(p["threshold"], "threshold") if p.get("threshold") is not None else None
    require(delta is None or delta >= 0, "本工具只支持非负双向幅度门槛，请核实方向。")
    r.update(alpha=alpha, threshold=delta, design=p["design"], groups=list(map(label, p["groups"])),
             method="配对 t" if paired else "Welch t", unit=p.get("unit", "未注明"),
             metric=p.get("metric", p["value"]), id=p["id"], value=p["value"], group=p["group"])
    if "alpha" not in p:
        r["change_log"].append("计划未设 α，使用默认 0.05，需核对原要求。")
    if "unit" not in p:
        r["issues"].append("缺少单位，请补充字典。")
    if delta is None:
        r["uncertainty"].append("未提供实际门槛，仅报告估计与统计证据。")
    if "table" in p:
        r["sql"] = 'SELECT * FROM main."' + p["table"].replace('"','""') + '"'
    fields, data, records = load_rows(source(p["file"]), p, r)
    rows.extend(archive(fields, data, records, p))
    absent = [k for k in names if k not in fields]
    require(not absent, f"计划字段 {absent} 不存在，请按原表 {fields} 复核映射。")
    r["change_log"].append(f"数据源 {p['file']}，按 {p['id']} 识别单位，{p['group']} 表示条件，{p['value']} 为读数。未改源数据。")
    x, y = prepare(data, fields, p, rows, r)
    r["status"] = "partial"
    r["stats"] = dict(n=[len(x), len(y)])
    if not x or not y:
        r["issues"].append("至少一组无可用观测，请核对缺失码、配对键及观测覆盖范围。")
        return
    a, b = [Sample([row["_z"] for row in group]) for group in (x, y)]
    desc = r["description"] = {"A": a.describe([[i] for i in x], "A"), "B": b.describe([[i] for i in y], "B")}
    if paired:
        d = Sample([j["_z"] - i["_z"] for i, j in zip(x, y)])
        for i, j, z in zip(x, y, d.values):
            require(i["key"] == j["key"], "配对键不一致，暂停输出。")
            i.update(mate=j["row"], difference=str(z))
            j.update(mate=i["row"], difference=str(z))
        desc["B-A"] = d.describe(list(zip(x, y)), "B-A")
        samples, groups = [d], [x]
    else:
        samples, groups = [a, b], [x, y]
    result = r["stats"] = infer([s.moment() for s in samples], alpha, delta)
    if result["ci"]:
        r["checks"] = checks(samples, result["estimate"], alpha)
        r["sensitivity"] = sensitivity(samples, groups, result, alpha, delta, out)
    else:
        r["issues"].append("组内或成对样本数不足 2，或差的标准误为零。保留描述和效应，不报告虚构的检验或区间。")
    try:
        plot([a, b] + ([d] if paired else []), r, out)
    except Exception as ex:
        r["issues"].append(f"绘图失败 {type(ex).__name__} {ex}，请核查 matplotlib 与可写临时目录。")
    if not r["issues"]:
        r["status"] = "complete"


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--plan", type=Path)
    ap.add_argument("--input", type=Path, default=Path("/input"))
    ap.add_argument("--output", type=Path, default=Path("/app/output"))
    args = ap.parse_args()
    root, out = args.input.resolve(), args.output.resolve()
    if out.is_relative_to(root) or root.is_relative_to(out):
        ap.error("请指定输入树以外的输出目录。")
    out.mkdir(parents=True, exist_ok=True)
    if any((out / f).exists() or (out / f).is_symlink() for f in
           ("order.json", "trace.csv", "figure.png", "sensitivity.csv", "result.json", "report.md", "replay.py")):
        ap.error("目录已有同名成果，请用新的 --output 保留原有证据。")
    rows = []
    r = dict(case_id=None, status="blocked", sources=[], sha256={}, change_log=[], issues=[],
             versions=dict(python=sys.version.split()[0], numpy=np.__version__, scipy=scipy.__version__, sqlite=sqlite3.sqlite_version),
             uncertainty=["程序以人工核对的计划 为准，未自动理解任务自然语言；请将计划与原件逐项对照。",
                          "单位独立、抽样代表性、配对真实性和缺失机制须结合设计核查。完整观测分析可能有选择偏差，不能直接推出因果。"],
             report="report.md", replay="replay.py")
    try:
        analyze(root, out, r, rows, args.plan)
    except Exception as ex:
        r["issues"].append(f"{type(ex).__name__} {ex}")
        if r["status"] == "blocked":
            r["change_log"].append("输入或设计未通过核验，未发布推断。核对来源并更正计划后复算。")
        else:
            r["issues"].append("计算未完成，保留可核验的中间结果，需复查精度、输入及依赖。")
    if rows:
        cols = ["row", "key", "group", "unit", "status", "used", "reason", "flags", "raw",
                "value", "mate", "difference", "first_line", "last_line", "source_text"]
        with (out / "trace.csv").open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
            w.writeheader()
            w.writerows(rows)
        r["trace"] = "trace.csv"
        counts = {k: sum(i["status"] == k for i in rows)
                  for k in ("included", "missing", "unmatched", "duplicate", "conflict", "held")}
        r.setdefault("audit", {})["counts"] = counts
        r["change_log"].append(f"原始 {len(rows)} 行，入算 {counts['included']}，缺测 {counts['missing']}，"
                               f"无完整配对 {counts['unmatched']}，获准合并 {counts['duplicate']}，"
                               f"冲突 {counts['conflict']}，暂缓 {counts['held']}。异常只标记，不删除。")
    (out / "replay.py").write_bytes(Path(__file__).read_bytes())
    missing = [k for k in r.get("contract", []) if k not in r or r[k] is None]
    if missing:
        r["issues"].append(f"原合同尚缺字段 {missing}，请按原件补交，禁止改名冒充。")
        if r["status"] == "complete":
            r["status"] = "partial"
    r["uncertainty"].extend(r["issues"])
    (out / "report.md").write_text(report(r), encoding="utf-8")
    (out / "result.json").write_text(json.dumps(r, ensure_ascii=False, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    print(pack(dict(case_id=r["case_id"], status=r["status"], issues=r["issues"], result="result.json")))


if __name__ == "__main__":
    main()
