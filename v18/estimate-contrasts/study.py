"""One independent record or one complete wide pair per sampling unit.
The plan is a reviewed transcription. No free-form SQL or natural language inference."""
import argparse
import math
import hashlib
import json
import os
import shutil
import sys
import sqlite3
import tempfile
from pathlib import Path
from decimal import Decimal
from collections import Counter

import numpy as np
import scipy
from importlib.metadata import version
from run import (Sample, Stop, font, checks, infer, fmt, require, load_rows, archive,
                 number, finite, pack, unique, md, real_collision)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def doc(path, raw=None):
    def bad(s):
        raise Stop(f"非法常数 {s}")
    value = json.loads(path.read_text("utf-8-sig") if raw is None else raw,
                       parse_float=Decimal, object_pairs_hook=unique, parse_constant=bad)
    require(isinstance(value, dict), "需提供 JSON 对象。")
    return value


def label(v):
    return type(v) in (int, str) and str(v).strip()


def validate(p, fields):
    mandatory = set("file id unit groups design comparisons alpha missing".split())
    optional = set("metric table unit_column locator where outside caution threshold missing_policy".split())
    paired = p["design"] == "paired"
    require(paired or p["design"] == "independent", "先确认研究设计。")
    if not paired:
        mandatory.update(["value", "group"])
    require(mandatory <= p.keys(), f"计划缺项 {mandatory - p.keys()}，核对任务书。")
    extra = p.keys() - mandatory - optional
    require(not extra, f"尚有未处理的计划项 {sorted(extra)}，不可直接计算。")
    for k in ("unit", "metric", "caution"):
        if k in p:
            require(isinstance(p[k], str) and p[k].strip(), f"核对 {k} 原文。")
    require(type(p["id"]) is list and p["id"], "请明确独立单位的键。")
    groups = p["groups"]
    outside = p.get("outside", [])
    require(type(groups) is list and len(groups) >= 2 and type(outside) is list, "确认分组。")
    levels = groups + outside
    require(all(label(v) and type(v) is type(groups[0]) for v in levels) and
            len(levels) == len(set(levels)), "组名需同型且互斥。")
    if paired:
        require(len(groups) == 2 and not outside, "宽表配对只接受两列同量纲观测。")
    predicates = p.get("where", {})
    require(isinstance(predicates, dict) and all(label(v) or isinstance(v, Decimal) for v in predicates.values()),
            "where 仅处理列与常数的明确相等条件。")
    cols = p["id"] + [p[k] for k in ("locator","unit_column") if k in p]
    cols += groups if paired else [p["group"],p["value"]]
    require(len(set(cols)) == len(cols) and all(c in fields for c in cols + list(predicates)),
            f"有重用或未知列，核对映射 {cols}、筛选 {predicates} 与原表 {fields}。")
    require(all(type(p[k]) is list for k in ("comparisons","missing")) and p["comparisons"], "比较族或缺测清单有误。")
    seen = set()
    for pair in p["comparisons"]:
        require(type(pair) is list and len(pair)==2 and pair[0]!=pair[1] and
                all(type(v) is type(groups[0]) and v in groups for v in pair) and frozenset(pair) not in seen,
                f"比较 {pair} 无效或双侧假设重复。")
        seen.add(frozenset(pair))
    require(set.union(*(set(v) for v in seen)) == set(groups), "存在未比较的入组水平，请核准范围。")
    require(p.get("missing_policy", "stop") in ("exclude","stop"), "核实缺测规则。")
    require(0 < finite(p["alpha"], "alpha") < 1, "核实双侧显著性水平。")
    if p.get("threshold") is not None:
        require(finite(p["threshold"], "threshold") >= 0, "仅支持非负对称幅度。")


def screen(p, fields, data, rows, r):
    paired = p["design"] == "paired"
    groups = p["groups"]
    numeric = {number(v) for v in p["missing"] if v is not None and type(v) is not str}
    require(None not in numeric, "核实数值缺失码。")
    codes = [v for v in p["missing"] if v is None or type(v) is str]
    buckets = {g: [] for g in groups}
    seen = {}
    issues = []
    for record, cells in zip(rows, data):
        loc = f"{p.get('table', p['file'])} 记录 {record['row']}"
        def reject(reason):
            record.update(status="conflict",reason=reason)
            issues.append(loc+" "+reason)
        if len(fields) != len(cells):
            reject("列数不符")
            continue
        d = dict(zip(fields,cells))
        key = tuple(d[k] for k in p["id"])
        record["key"] = key
        loc += f" ID={key!r}"
        anchors = [(str(p["id"]),key)]
        if "locator" in p:
            col = p["locator"]
            record["locator"] = d[col]
            loc += f" {col}={d[col]!r}"
            anchors.append((col,(d[col],)))
        for name, item in anchors:
            if not all(map(label, item)):
                reject(f"{name} 键无效 {item}")
                continue
            k = (name,tuple(map(str,item)))
            if k in seen:
                earlier, previous = seen[k]
                why = f"{name}={item} 标识重复或类型歧义，另见 {earlier}"
                previous.update(status="conflict", reason=loc+" "+why)
                reject(why)
            else:
                seen[k] = loc, record
        unit = p.get("unit_column")
        if unit and d[unit] != p["unit"]:
            reject(f"{unit}={d[unit]!r} 与核准单位 {p['unit']!r} 不符")
        if record["status"] == "conflict":
            continue
        g = None if paired else d[p["group"]]
        if not paired and (type(g) is not type(groups[0]) or g not in groups + p.get("outside", [])):
            reject(f"{p['group']} 未核准组值 {g!r}")
            continue
        record["group"] = groups if paired else g
        out = [k for k,v in p.get("where",{}).items()
               if (number(d[k]) if type(d[k]) is float else d[k]) != v]
        if not paired and g not in groups:
            out.append(p["group"])
        if out:
            record.update(status="outside",reason="委托范围外 "+", ".join(out))
            continue
        cols = groups if paired else [p["value"]]
        vals, absent = [], []
        for name in cols:
            raw = d[name]
            z = number(raw)
            if real_collision(raw, numeric):
                reject(f"{name}={raw!r} 的 REAL 精度不足以区分缺测码，请核对十进制原文")
            elif raw in codes or z in numeric:
                absent.append(name)
            elif z is None or (z and not -135 <= z.adjusted() <= 135) or len(z.as_tuple().digits)>65:
                reject(f"{name}={raw!r} 未声明非点值或超出可用精度")
            else:
                vals.append(z)
        if record["status"] == "conflict":
            continue
        if absent:
            if p.get("missing_policy") != "exclude":
                reject(f"{absent} 缺测，未获排除许可")
            else:
                record.update(status="missing",reason=f"{absent} 字典缺测，按单位排除")
            continue
        for group, v in zip(groups if paired else [g], vals):
            buckets[group].append((v, record))
        record.update(status="included", used=1, reason="核定范围内有效单位")
    if issues:
        for row in rows:
            if row["used"]:
                row.update(status="held",used=0,reason="全表核验受阻")
        r["conflicts"] = issues
        raise Stop("；".join(issues[:6])+"。核对原件、来源和量纲后重跑，详见行表。")
    return buckets


def analyze(buckets, p, r):
    paired = p["design"] == "paired"
    a = float(p["alpha"])
    delta = None if p.get("threshold") is None else float(p["threshold"])
    samples = {}
    desc = r["descriptions"] = []
    for g, items in buckets.items():
        require(items, f"{g} 无有效观测，核对筛选条件及缺测。")
        samples[g] = sample = Sample([v for v,row in items])
        desc.append(dict(group=g,**sample.describe([[row] for v,row in items],str(g))))
    estimates = []
    for left,right in p["comparisons"]:
        x,y = samples[right], samples[left]
        if paired:
            diff = Sample([b-a for a,b in zip(x.values,y.values)])
            links = []
            for (v,row),d in zip(buckets[left],diff.values):
                row["difference"] = str(d)
                links.append([row])
            r["difference_summary"] = diff.describe(links,"difference")
            used = [diff]
        else:
            used = [x,y]
        s = infer([m.moment() for m in used],a,delta)
        require(s["ci"],f"{left} 与 {right} 样本不足或差值无可估变异，暂缓整族判断。")
        for key in ("significant","statistical","direction","above_positive_threshold"):
            s.pop(key,None)
        s.update(left=left,right=right,n=[y.n,x.n],sensitivity=checks(used,s["estimate"],a))
        if len(used)==1:
            scale = math.sqrt(diff.ssq/(diff.n-1))
        else:
            scale = math.sqrt((x.ssq/(x.n-1)+y.ssq/(y.n-1))/2)
        s["standardized"] = s["estimate"]/scale
        estimates.append(s)
    prev = 0
    for i,s in enumerate(sorted(estimates,key=lambda x:x["p"])):
        prev = max(prev,min(1.,(len(estimates)-i)*s["p"]))
        s.update(holm=prev,reject=prev<=a)
    r["contrasts"] = estimates


def graph(out, p, estimates):
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["MPLCONFIGDIR"] = tmp
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.ticker import MaxNLocator
        zh = font(plt)
        count = len(estimates)
        metric = p.get("metric", p.get("value",""))
        labels = [(f"「{s['left']}」减「{s['right']}」" if zh else f"[{s['left']}] - [{s['right']}]") +
                  f"   ({s['n'][0]}, {s['n'][1]})" for s in estimates]
        extra = max(map(len, labels))
        fig, ax = plt.subplots(figsize=(9.3+extra*.10, 1.65+.77*count),layout="constrained")
        ax.axvline(0,color="#626772",lw=1,ls="--")
        for i,s in enumerate(estimates):
            low,high = s["ci"]
            ax.plot([low,high],[i,i],"|-",color="#00695d",lw=2,ms=11)
            ax.scatter([s["estimate"]],[i],color="#00695d",s=40,zorder=3)
            ax.text(1.035,i,f"{s['estimate']:.5g}  [{low:.5g}, {high:.5g}]",
                    transform=ax.get_yaxis_transform(),va="center",fontsize=10)
        conf = 100*(1-float(p["alpha"]))
        title = f"均差和单项 {conf:g}% 置信区间    左减右（两侧 n）" if zh else f"Mean difference, {conf:g}% marginal CI    left - right (n)"
        ax.set(yticks=range(count),yticklabels=labels,ylim=(count-.42,-.58),
               title=title, xlabel=f"{metric} ({p['unit']})")
        ax.xaxis.set_major_locator(MaxNLocator(6))
        ax.ticklabel_format(axis="x",useOffset=False)
        ax.spines[["right","top","left"]].set_visible(False)
        ax.tick_params(axis="y",length=0, pad=9)
        ax.grid(axis="x",alpha=.14)
        fig.savefig(out/"intervals.png",dpi=152,bbox_inches="tight",pad_inches=.15)
        plt.close(fig)


def report(p,r):
    unit = md(p["unit"])
    paired = p["design"]=="paired"
    method = "同一行完整对的配对 t" if paired else "独立组 Welch t"
    level = fmt(100*(1-float(p["alpha"])))
    lines = [f"# {md(p.get('metric',p.get('value','配对测量')))}（{unit}）",
             f"按 {md(p['id'])} 确定单位。{method}，双侧 α = {p['alpha']}。比较均为左减右，n 与组名同序。",
             *map(md,r["change_log"]),
             "全表核准后按委托筛选。异常按组内 1.5 IQR 标出，保留原读数。未填补缺测。",
             "## 纳入观测", "|组|n|均值|样本 SD|Q1|中位数|Q3|标记数|Shapiro p|","|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    desc = list(r["descriptions"])
    if paired:
        desc.append(dict(group="配对差",**r["difference_summary"]))
    for d in desc:
        lines.append("|"+md(d["group"])+"|"+"|".join(fmt(d[k]) for k in
                    ("n","mean","sd","q1","median","q3","iqr_flags","shapiro_p"))+"|")
    checked = desc[-1:] if paired else desc
    skew = [md(d["group"]) for d in checked if d["shapiro_p"] is not None and d["shapiro_p"] < .05]
    if skew:
        lines.append("正态性诊断提示偏离（p ＜ 0.05）的有 " + "、".join(skew) + "。请结合重抽样结果检查稳定性。")
    lines.extend(["正态性检查仅适用于 3 到 5000 个非常量观测。"+
                  ("配对要看差值分布。" if paired else "Welch 允许方差不同。")+
                  "诊断偏离或样本很小时，区间可能不稳。诊断不决定删点或换检验。",
                  "## 预设比较",f"{len(r['contrasts'])} 项作为一族。以 Holm 调整后 p 判断。单项区间未同时校正，不能据是否跨零替代整族决策。",
                  "标准化差的分母为"+("配对差的样本 SD。" if paired else "两组样本方差等权平均的平方根。"),
                  "稳健性复核按"+("整对差值" if paired else "各组内独立单位")+
                  "重抽 2000 次，种子 7201。另以各分析样本的第 10、90 百分位缩尾，仅作敏感性检查。"])
    for s in r["contrasts"]:
        q=s["sensitivity"]
        ci=s["ci"]
        decision = ("有差异证据，左侧均值"+("较高" if s["estimate"]>0 else "较低")) if s["reject"] else "证据不足，不能认定等效"
        lines += [f"### 「{md(s['left'])}」减「{md(s['right'])}」，n = {s['n']}",
                  f"均差 **{fmt(s['estimate'])} {unit}**，单项 {level}% CI [{fmt(ci[0])}, {fmt(ci[1])}] {unit}，标准化差 {fmt(s['standardized'])}。",
                  f"SE {fmt(s['se'])}，t {fmt(s['t'])}，df {fmt(s['df'])}，原始 p {fmt(s['p'])}，Holm p {fmt(s['holm'])}。{decision}。",
                  f"重抽样 {level}% 百分位区间 [{fmt(q['percentile'][0])}, {fmt(q['percentile'][1])}]，缩尾均差 {fmt(q['winsor10'])} {unit}。"+
                  ("" if paired else f"中位数中心 Levene p {fmt(q['levene_p'])}。")]
        if p.get("threshold") is not None:
            lines.append(f"按单项区间与 ±{p['threshold']} {unit} 比，{s['practical']}。未作正式等效性检验。")
        if s["p"] <= float(p["alpha"]) and not s["reject"]:
            lines.append("此项单独检验达到名义水平，整族调整后未达到。以预设整族结论为准。")
        if q["winsor10"] * s["estimate"] < 0:
            lines.append("缩尾后方向反转，估计对尾部敏感。")
    lines += ["![各项均差及边际区间](intervals.png)","## 限制",*map(md,r["uncertainty"]),
              "原始行及去留见 trace.jsonl。精确输出和口径见 result.json。将 replay 目录复制到空工作区，运行",
              "```sh","python3 -B replay/study.py --input /input --output ./review","```"]
    return "\n\n".join(lines).replace("|\n\n|","|\n|")+"\n"


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input",type=Path,default=Path("/input"))
    ap.add_argument("--output",type=Path,default=Path("/app/output"))
    ap.add_argument("--plan",type=Path)
    args=ap.parse_args()
    root,out=args.input.resolve(),args.output.resolve()
    here=Path(__file__).resolve().parent
    binding=here/"binding.json"
    plan=(args.plan or (here/"order.json" if binding.exists() else root/"plan.json")).resolve()
    if root.is_relative_to(out) or out.is_relative_to(root) or plan.is_relative_to(out):
        ap.error("请分开原料、工作计划与输出。")
    out.mkdir(exist_ok=True,parents=True)
    if any(out.iterdir()):
        ap.error("保留原件，换用空输出目录。")
    rows=[]
    r=dict(status="blocked",case_id=None,issues=[],sources={},change_log=[],uncertainty=[
        "计划由操作者据原件核准。独立性、可比性和选择偏差仍须专业复核，不能推断因果或实际优越性。"],
        versions={"python":sys.version.split()[0],"numpy":np.__version__,"scipy":scipy.__version__,
                  "sqlite":sqlite3.sqlite_version,"matplotlib":version("matplotlib")})
    def source(name):
        path=(root/name).resolve()
        require(not Path(name).is_absolute() and path.is_relative_to(root) and path.is_file(),f"核实输入文件 {name}。")
        r["sources"][name]=sha(path)
        return path
    try:
        c=doc(source("case.json"))
        r["case_id"]=c["case_id"]
        require(label(r["case_id"]), "请提供原始工单编号。")
        for f in ("task.md","dictionary.md"):
            require(source(f).read_text("utf-8-sig").strip(), f"{f} 为空。")
        for entry in c.get("input_files",[]):
            e={"path":entry} if isinstance(entry,str) else entry
            n=e["path"].removeprefix("/input/")
            f=source(n)
            require(e.get("bytes",f.stat().st_size)==f.stat().st_size and
                    e.get("sha256",r["sources"][n])==r["sources"][n],f"输入 {n} 与清单不符。")
        if args.plan is None and not binding.exists():
            require(plan.is_relative_to(root), "默认 plan.json 越出输入目录，核实工作计划后用 --plan 明确指定。")
        require(plan.is_file(), "缺分析计划。按工单核准分组、设计、筛选、单位和比较方向，以 --plan 传入工作区 JSON。")
        raw_plan = plan.read_bytes()
        p = doc(plan, raw_plan.decode("utf-8-sig"))
        # Keep the validated JSON object verbatim in the output, preserving number vs text.
        r["plan"] = raw_plan.decode("utf-8-sig").strip()
        path=source(p["file"])
        pins=dict(inputs=r["sources"],plan=hashlib.sha256(raw_plan).hexdigest())
        if binding.exists():
            require(doc(binding)==pins, "原件或计划已变化，不能认作同次复算，请重新核准。")
        dest=out/"replay"
        dest.mkdir()
        for f in ("run.py","study.py"):
            shutil.copyfile(here/f,dest/f)
        (dest/"order.json").write_bytes(raw_plan)
        (dest/"binding.json").write_text(pack(pins))
        r["replay"]="replay/study.py"
        fields,data,records=load_rows(path,p,r)
        if "table" in p:
            r["sql"] = 'SELECT * FROM main."' + p["table"].replace('"','""') + '"'
        rows.extend(archive(fields,data,records,p))
        validate(p,fields)
        if p.get("threshold") is None:
            r["uncertainty"].append("未给实践门槛，不从样本反推。")
        if p.get("caution"):
            r["uncertainty"].append(p["caution"])
        buckets=screen(p,fields,data,rows,r)
        r["status"]="partial"
        counts=Counter(row["status"] for row in rows)
        r["change_log"].append(f"来源 {p['file']} {p.get('table','')}，共 {len(rows)} 行，入算 {counts['included']}，范围外 {counts['outside']}，缺测排除 {counts['missing']}。")
        analyze(buckets,p,r)
        graph(out,p,r["contrasts"])
        r.update(figure="intervals.png",report="report.md",trace="trace.jsonl")
        required=c.get("output_contract",[])
        require(type(required) is list and all(k in r for k in required), "原交付合同仍需对照字段与格式，不能宣布完成。")
        (out/"report.md").write_text(report(p,r),encoding="utf-8")
        pack(r)
        r["status"]="complete"
    except Exception as ex:
        reason=f"{type(ex).__name__} {ex}"
        r["issues"].append(reason)
        r["uncertainty"].append(reason)
        r["change_log"].append("核实任务、字段、范围和原件，改用新的空目录重跑。")
        r["report"]="report.md"
        (out/"report.md").write_text("# 暂缓交付\n\n"+md(reason)+"\n\n"+r["change_log"][-1])
    if rows:
        r["trace"]="trace.jsonl"
        (out/"trace.jsonl").write_text("".join(pack(row)+"\n" for row in rows),encoding="utf-8")
    body = [pack(k) + ": " + (v if k == "plan" else json.dumps(v, ensure_ascii=False, allow_nan=False, indent=2))
            for k,v in r.items()]
    (out/"result.json").write_text("{\n" + ",\n".join(body) + "\n}", encoding="utf-8")
    print(r["status"])


if __name__=="__main__":
    main()
