"""Markdown report and self-contained SVG drawn from one result object."""
import html
import json
import math
import re
import shlex
import unicodedata
from decimal import Decimal, localcontext


def text(x):
    s = str(x)
    return "".join(c if c.isprintable() else f"\\u{ord(c):04x}" for c in s)


def md(x):
    return re.sub(r"([\\|`*_\[\]~])", r"\\\1", html.escape(text(x)))


def fmt(x, n=6):
    if x is None:
        return "—"
    return format(x, f".{n}g") if type(x) in (float, Decimal) else str(x)


def pval(x):
    return "&lt;1e-300" if x is not None and x < 1e-300 else fmt(x)


def practical(c, threshold, unit):
    if threshold is None or not c["ci"]:
        return ""
    verdict = {
        "beyond": "整个边际区间都超过预定幅度，方向一致",
        "inside": "边际区间落在预定幅度以内，未进行正式等效性检验",
        "crosses": "边际区间跨过阈值，实际重要性有不确定性",
        "boundary": "区间端点接近阈值，数值精度不足以作边界判定"
    }[c["threshold_relation"]]
    return f"以 ±{threshold} {unit} 为参照，{verdict}。"


def diagnostic(s):
    msg = "、".join(s["warnings"]) or "现有描述未见突出警示，仍须核对设计"
    return f"偏度 {fmt(s['skewness'], 4)}，Shapiro–Wilk p {pval(s['shapiro_p'])}。{msg}。"


def report(a, trace):
    paired = a["design"] == "paired"
    unit, metric, plan = md(a["unit"]), md(a["metric"]), trace["plan"]
    level = fmt(100 * (1 - a["alpha"])) + "%"
    overall, contrasts = a["omnibus"], a["contrasts"]
    method = "配对 t" if paired else "独立样本 Welch t"
    m = len(contrasts)
    lines = [f"# {metric}的组间均差（{unit}）", "",
             f"**{a['status']}**　{method}，双侧 α = {fmt(a['alpha'])}，预设 {m} 项。左组减右组，正值表示左组均值较高。", ""]
    add = lines.append
    if overall:
        if overall["p"] is None:
            add("Welch 单因素总体检验未能完成。" + overall["reason"] + "。")
        else:
            conclusion = ("有证据反对各组总体均值相同。具体哪些组不同须看预设对比"
                          if overall["p"] <= a["alpha"] else "证据不足以拒绝各组总体均值相同，不能推断等效")
            add(f"Welch 单因素总体检验 F({overall['df1']}, {fmt(overall['df2'])}) = "
                f"{fmt(overall['F'])}，p {'' if overall['p'] < 1e-300 else '= '}{pval(overall['p'])}。{conclusion}。")
        add("总体检验与预设对比分开报告，前者不作为执行后者的条件。")
    elif len(a["groups"]) == 2:
        add("设计只有两组，无需另做多组总体检验。")
    else:
        add("按预设范围仅估计指定均差，未检验所有组的总体均值。")
    if "dispersion" in a:
        diag = a["dispersion"]
        if diag["p"] is None:
            add(diag["reason"] + "。")
        else:
            add(f"各组中位数中心 Levene 诊断 F({diag['df1']}, {diag['df2']}) = "
                f"{fmt(diag['F'], 8)}，p {pval(diag['p'])}。用于检查离散程度，不作为改选主检验的依据。")
    add("")
    if a["family_complete"]:
        add(f"Holm 校正覆盖计划中的全部 {m} 项，按校正 p ≤ α 判断，控制族错误率。")
    else:
        add("**预设族未完成**，所有校正 p 留空，不缩小检验族，也不据原始 p 作整族结论。")
    add(f"{level} 置信区间为普通边际区间，未做多重校正，不能据其是否跨零判定 Holm 结果。")
    add("")
    checks = plan.get("review", {})
    if checks.get("standardize"):
        scale = "配对差值的样本标准差" if paired else "两组样本方差等权平均的平方根"
        add(f"标准化差用均差除以{scale}，仅供描述，未作小样本校正。")
    if checks.get("simultaneous"):
        if a["family_complete"]:
            add(f"另列 Bonferroni 同时区间，按 {m} 项平分 α，整族目标覆盖率 {level}。"
                "覆盖依赖各项 t 近似，不用于替代 Holm 判定，图中仍为普通区间。")
        else:
            add("预设比较未完成，整族同时区间未发布。")
    for i, c in enumerate(contrasts, 1):
        title = f"{i}. **{md(c['left'])} − {md(c['right'])}**"
        d = c["effect"]
        local = c.get("local")
        rendered = str(d) if local or not c["ci"] else fmt(d)
        statement = "均差不可估" if d is None else f"均差 {rendered} {unit}"
        if c["ci"]:
            lo, hi = c["ci"]
            verdict = {True: "校正后有统计学差异", False: "校正后差异证据不足，不能断言相等",
                       None: "整族判断暂缺"}[c["reject_holm"]]
            direction = "左高" if d > 0 else ("左低" if d < 0 else "样本均值相同")
            if local:
                limits = f"[{lo}, {hi}]"
                detail = (f"以该均差为原点，局部区间 [{fmt(local['ci'][0], 10)}, "
                          f"{fmt(local['ci'][1], 10)}] {unit}，原尺度值等于原点加偏移。")
                if "signed_threshold_offset" in local:
                    detail += f"同方向阈值的偏移为 {local['signed_threshold_offset']} {unit}。"
            else:
                limits = f"[{fmt(lo)}, {fmt(hi)}]"
                detail = ""
            add(f"{title}　{statement}（{direction}），{level} CI {limits} {unit}。"
                f"{detail}{verdict}。" + practical(c, plan.get("threshold"), unit))
            if c.get("standardized") is not None:
                add(f"   描述性标准化差 {fmt(c['standardized'], 8)}。")
            if "simultaneous" in c:
                b = c["simultaneous"]
                lo, hi = b["ci"]
                if "local" not in b:
                    lo, hi = fmt(lo, 12), fmt(hi, 12)
                add(f"   同时区间 [{lo}, {hi}] {unit}。")
        else:
            add(f"{title}　{statement}。{c['reason']}。")
    add("")
    if "threshold" not in plan:
        add("工单映射未给最小实际重要差异。请结合原单位、成本或测量误差判断幅度，统计显著不能证明实际重要。")
    add("")
    add("| 对比序号 | 左 n | 右 n | SE（" + unit + "） | t | df | 双侧原 p | Holm p |")
    add("|---|---:|---:|---:|---:|---:|---:|---:|")
    for i, c in enumerate(contrasts, 1):
        add(f"| {i} | {c['n_left']} | {c['n_right']} | {fmt(c['se'])} | {fmt(c['t'])} | "
            f"{fmt(c['df'])} | {pval(c['p'])} | {pval(c['p_holm'])} |")
    add("")
    if any(c and c.get("p_underflow") for c in [overall, *contrasts]):
        add("极小尾概率在浮点计算中下溢，报告用上界表示。JSON 的数值 0 不代表概率严格为零。")
        add("")
    if any(c["ci"] for c in contrasts):
        add("![按计划排序的均差及普通边际区间](forest.svg)")
        if any(c.get("local") for c in contrasts):
            add("为避免大均差压缩区间，图中每行以自己的均差为原点展示偏移和精度。"
                "中线代表该行点估计，方向和绝对幅度见行标签。图仅含可估区间，颜色依据整族结果。")
        else:
            add("区间图用同一零线对照方向、幅度与精度。图仅含可估区间，颜色依据整族结果。")
    else:
        add("没有可估的边际区间，无法绘制均差区间图。")
    add("")
    add("## 行数核对与描述")
    add("")
    counts, reasons = trace["counts"], trace["reasons"]
    add(f"源表 {len(trace['records'])} 行。组外 {counts.get('outside', 0)} 行。"
        f"缺失按 NULL {reasons.get('null', 0)}、原串 {reasons.get('text_code', 0)}、"
        f"数值码 {reasons.get('numeric_code', 0)} 分列。非法 {counts.get('invalid', 0)} 行。")
    if a["other_groups"]:
        add("组外明细　" + "，".join(f"{md(json.dumps(o['group'], ensure_ascii=False))} "
                                     f"({o['type']}) × {o['n']}" for o in a["other_groups"]) + "。")
    if paired:
        add(f"按联合键识别 {len(trace['pairs'])} 个单位，其中完整对 {a['n_pairs']}。"
            "两列描述及检验均限完整对，单侧有效但另一侧缺行、缺测或非法时列入未配。")
    add("先检查目标组原键和重复，再按原始缺失码隔离，不插补。有效数包括未配值。")
    add("")
    tech = "units" in trace
    if tech:
        add("每个分析单位在每组内先平均有效技术读数。全缺记一次单位缺测，未配只记有值的一侧。下表先列点测行数，随后按单位计数。")
        add("")
        add("|组|原始点|有效点|缺测点|未配有效点|参与分析的点|")
        add("|---|---:|---:|---:|---:|---:|")
        for item in a["groups"]:
            r=item["readings"]
            add(f"|{md(item['group'])}|{r['total']}|{r['valid']}|{r['missing']}|{r['unpaired']}|{r['included']}|")
        add("")
    add("|组|单位数|全缺|非法|有效|未配|分析 n|" if tech else "|组|源行|缺失|非法|有效|未配|分析 n|")
    add("|---|---:|---:|---:|---:|---:|---:|")
    for s in a["groups"]:
        add(f"|{md(s['group'])}|{s['n_total']}|{s['n_missing']}|{s['n_invalid']}|"
            f"{s['n_valid']}|{s['n_unpaired']}|{s['n']}|")
    add("")
    add(f"下表均使用 {unit}。SD 用 n−1 作分母，分位数按 (n−1)q 线性插值。")
    add("")
    add("|分析样本|均值|SD|最小|Q1|中位数|Q3|最大|IQR|")
    add("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    samples = [(str(s["group"]), s) for s in a["groups"]]
    if paired:
        samples.extend((f"差值 {i}", c["differences"]) for i, c in enumerate(contrasts, 1))
    for title, s in samples:
        def cell(k):
            raw = s.get("decimal", {}).get(k)
            if raw and (not s["sd"] or abs(float(raw)) > 1e6 * s["sd"]):
                return raw
            return fmt(s[k], 8)
        add("|" + md(title) + "|" + "|".join(cell(k) for k in
            ("mean", "sd", "min", "q1", "median", "q3", "max", "iqr")) + "|")
    add("")
    add("## 假设与限制")
    add("")
    if paired:
        add("配对 t 假定对间独立，重点检查同一键内的差值分布。配对方向依计划，"
            "SE = 差值 SD / √完整对数，df = 完整对数 − 1。")
        diagnostics = samples[len(a["groups"]):]
    else:
        add("Welch 允许各组方差不同。SE² 是两组样本方差各除以组样本量之和，"
            "df 用 Welch–Satterthwaite 近似。检查各组分布和独立性。")
        diagnostics = samples
        sd = [s["sd"] for _, s in samples if s["sd"] is not None]
        if len(sd) >= 2 and min(sd) > 0:
            add(f"可估组中最大与最小 SD 之比为 {fmt(max(sd)/min(sd), 4)}。")
        elif sd and min(sd) == 0:
            add("出现零方差，SD 比不可用。即使另一组有变异使均差 SE 可估，仍须谨慎核对量化精度。")
    add("")
    for title, s in diagnostics:
        add(f"- {md(title)}　" + diagnostic(s))
    add("")
    add("偏度为经样本量修正的 Fisher–Pearson 系数。Shapiro–Wilk 为辅助诊断（参考 0.05），"
        "仅在 SciPy 可用、3≤n≤5000 且有变异时计算。小样本可能检不出明显偏离，大样本对轻微偏离敏感。"
        "偏度或检验结果不触发事后换检验。超出四分位数外 1.5 IQR 的观测只标记，不删除。")
    add("原键唯一不能证明抽样独立。原始重复行可能是重复录入，也可能代表不同单位，不能单凭读数相同删除。"
        + ("另对重复权重和共同条件作描述性复核。" if "sensitivity" in a else
           ("另列单个分析单位的影响或无法复算的原因。" if "influence" in a else "本次未做敏感性分析。"))
        + "若有共同批次、技术重复或比较单位不明，独立样本量和标准误可能不可靠，"
        "应回到抽样记录核实，必要时重新定义单位或采用聚类模型。"
        "样本选择或非随机缺测可能使结果偏移。没有随机化依据时不作因果解释。")
    add("")
    add("## 复核")
    add("")
    add(f"数据取自 {md(plan['file'])}" + (f" 的表 {md(plan['table'])}" if "table" in plan else "")
        + f"，标识 {md(plan['id'])}，按 {md(plan['group'])} 分组，读数列 {md(plan['value'])}。")
    if tech:
        add("trace.json 的 records 对应原行和采集流水。units 的 members 列出全部原行，contributors 列出实际用于单位内平均的原行。是否进入推断取决于 status。pairs 列出每侧单位和原行。组内 outliers 指单位编号，差值 outliers 指配对编号。授权原句见 technical_basis。")
    else:
        add("trace.json 的 records 列出源位置、键、原值、组外及排除去向，pairs 给出每侧记录编号。"
            "analysis.json 的 outliers 是记录编号，差值下的编号对应配对。decimal 保留高基线位置量的十进制表示。")
    add(f"字典依据 {md(trace['bindings']['dictionary'])}。组别类型策略 {md(trace['group_policy'])}。"
        "请复核原件指纹、所投影的字段和键、环境及合同比对记录。")
    if "policy_basis" in trace:
        cite = trace["policy_basis"]
        add(f"类型规则见 {md(cite['file'])} 第 {cite['line']} 行。")
    add("保留输入快照，在交付目录用相同环境复算到新目录。")
    add("")
    command = shlex.join(["python3", "reproduce/run.py", "--input", "/input", "--plan",
                          "reproduce/plan.json", "--output", "/app/work/recheck", *trace["replay_args"]])
    lines.extend("    " + line for line in command.split("\n"))
    if a["issues"]:
        add("")
        add("未完成项")
        add("")
        lines.extend("- " + md(issue) for issue in a["issues"])
    return "\n".join(lines) + "\n"


def forest(a):
    rows = [(i, c) for i, c in enumerate(a["contrasts"], 1) if c["ci"]]
    if not rows:
        return None
    def width(s):
        return sum(18 if unicodedata.east_asian_width(ch) in "WFA" else 13 for ch in s)

    def wrap(s, limit):
        lines, run, length = [], [], 0
        for ch in s:
            if run and length + width(ch) > limit:
                lines.append("".join(run))
                run, length = [], 0
            run.append(ch)
            length += width(ch)
        return lines + ["".join(run)]

    def numeric(val):
        return fmt(val).replace("-", "−")

    local = any(c.get("local") for _, c in rows)
    labels, values, coords = [], [], []
    for i, c in rows:
        # Keep each name intact if it fits a line free of the other group.
        a_name = f"{i}. 「{text(c['left'])}」"
        b_name = f"−「{text(c['right'])}」"
        label = ([a_name+b_name] if width(a_name+b_name)<=396 else
                 wrap(a_name,396)+wrap(b_name,396))
        label.append(f"左 n={c['n_left']}   右 n={c['n_right']}")
        if local:
            label.extend(wrap("均差原点 " + str(c["effect"]).replace("-", "−"), 396))
            d, lo, hi = 0., -c["half_width"], c["half_width"]
        else:
            d, lo, hi = float(c["effect"]), float(c["ci"][0]), float(c["ci"][1])
        raw = (d, lo, hi) if local else (c["effect"], *c["ci"])
        coords.append(tuple(Decimal(str(v)) for v in raw))
        labels.append(label)
        values.append(f"{numeric(d)}   [{numeric(lo)}, {numeric(hi)}]")
    left = max(200, max(width(v) for label in labels for v in label) + 75)
    right = left + 560
    title = (f"{text(a['metric'])}  ·  左 − 右（{text(a['unit'])}）  /  "
             f"{fmt(100 * (1 - a['alpha']))}% 普通边际置信区间")
    if local:
        title += "  ·  原尺度 = 每行均差原点 + 横轴偏移"
    w = right + max(340, max(map(width, values)) + 58)
    heading = wrap(title, (w-50)*.84)
    top = 79 + 27 * (len(heading)-1)
    heights = [max(50, len(label)*23 + 18) for label in labels]
    bottom = top + sum(heights) + 10
    # Project without quantizing to thousandths of a pixel. Keep a single axis
    # and the original marker radius. Flag intervals obscured by that marker.
    low = min([Decimal(0)] + [lo for _, lo, _ in coords])
    high = max([Decimal(0)] + [hi for _, _, hi in coords])
    order = [x.adjusted() for triple in coords for x in triple if x]
    if not order or high <= low:
        raise ArithmeticError("区间图跨度超出可显示范围")
    with localcontext() as ctx:
        ctx.prec = max(40, max(order) - min(order) + 28)
        span = high - low
        def project(x):
            return left + (x-low) / span * (right-left)
        points = [tuple(project(x) for x in triple) for triple in coords]
        zero = project(Decimal(0))
        ticks = [(left + (right-left)*j//4, low + span*j/4) for j in range(5)]

    radius = 6
    notes = []
    for (index, c), (_, l, r) in zip(rows, points):
        if r-l > 2*radius:
            continue
        if float(l) == float(r):
            reason = "绘制时端点可能重合，数值宽度为正"
        elif r-l < 1:
            reason = "区间不足 1 像素"
        else:
            reason = "区间不宽于点径"
        lo, hi = (str(v).replace("-", "−") for v in c["ci"])
        note = (f"第 {index} 项受显示分辨率限制（{reason}）。"
                f"原尺度区间 [{lo}, {hi}] {text(a['unit'])}。")
        notes.extend(wrap(note, w-64))
    h = bottom + 89 + (len(notes)*23 + 12 if notes else 0)
    color, accent, gray = "#1b3648", "#006e67", "#6c6677"
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" '
           f'font-family="Noto Sans CJK SC, Noto Sans, Arial, sans-serif"><title>{html.escape(title)}</title>',
           f'<rect width="{w}" height="{h}" fill="#fbfaf7"/>']
    def put(x, y, val, size=15, anchor="start", fill=color):
        svg.append(f'<text x="{x}" y="{y}" font-size="{size}" text-anchor="{anchor}" '
                   f'fill="{fill}">{html.escape(val)}</text>')
    def line(x1, y1, x2, y2, fill=color, stroke=1):
        svg.append(f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{fill}" '
                   f'stroke-width="{stroke}"/>')
    for j, val in enumerate(heading):
        put(22, 33+27*j, val, 19)
    put(22, top-11, "计划对比")
    put(right + 28, top-11, "偏移   [下限, 上限]" if local else "均差   [下限, 上限]")
    for x, v in ticks:
        if abs(x - zero) < 78:
            continue
        line(x, top, x, bottom, "#d3ddd9")
        put(x, bottom + 22, fmt(float(v), 4).replace("-", "−"), 14, "middle")
    line(zero, top, zero, bottom, color, 1.5)
    put(zero, bottom + 22, "0", 14, "middle")
    cursor = top
    for i, (_, c) in enumerate(rows):
        y = cursor + heights[i]/2
        cursor += heights[i]
        fill = accent if c["reject_holm"] else gray
        for j, val in enumerate(labels[i]):
            put(22, y + 5 + (j-(len(labels[i])-1)/2)*23, val)
        put(right + 28, y + 5, values[i])
        center, l, r = points[i]
        line(l, y, r, y, fill, 3)
        for x in (l, r):
            line(x, y - 7, x, y + 7, fill, 2)
        svg.append(f'<circle cx="{center}" cy="{y}" r="{radius}" fill="{fill}"/>')
    for x, tone, label in [(22, accent, "Holm 校正后显著"),
                           (242, gray, "校正后证据不足" if a["family_complete"] else "族未完成，未校正")]:
        if tone == accent and not a["family_complete"]:
            continue
        svg.append(f'<rect x="{x}" y="{bottom+50}" width="11" height="11" fill="{tone}"/>')
        put(x+18, bottom + 61, label, 14, fill=tone)
    put(right + 28, bottom + 61, "原点负值左低，正值左高" if local else "负值左低，正值左高", 14)
    for j, val in enumerate(notes):
        put(22, bottom + 93 + 23*j, val, 14)
    return "\n".join(svg + ["</svg>"]) + "\n"
