"""生成可交付的表格和核对证据，并在发布前回读。"""
import csv
import html
import json
from collections import Counter, defaultdict
from decimal import Decimal
from itertools import zip_longest

from engine import fmt, require

FILES = dict(clean="clean.csv", usable="usable.csv", trace="trace.jsonl",
             qc="qc.json", report="report.md")
FIELDS = ("file", "record", "metric", "raw", "value", "unit", "status", "decision",
          "key", "raw_unit", "operator", "limit", "ref", "value_column", "id","limit_op","limit_value")


def dump(obj, *, pretty=False):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False,
                      indent=2 if pretty else None, separators=None if pretty else (",", ":"))


def project(r):
    view=dict(r,limit_op=r["operator"],limit_value=r["limit"])
    return {k: dump(view[k]) if k == "key" else str(view[k]) for k in FIELDS}


def summary(rows, *, one_metric=True):
    events = Counter(e for r in rows for e in r["events"])
    sample = {event: [] for event in events}
    for r in rows:
        for event in r["events"]:
            if len(sample[event]) < 3:
                sample[event].append(r["id"])
    kept = [r for r in rows if r["decision"] == "keep"]
    # 可用数可以相加，极值只在相同的单项指标和目标单位内计算。
    values = []
    if one_metric and len({(r["metric"], r["unit"]) for r in kept}) == 1:
        values = [Decimal(r["value"]) for r in kept]
    repeated = [r for r in rows if r["group_size"] > 1 and r["group"] == r["id"]]
    return dict(total=len(rows), usable=len(kept), isolated=len(rows) - len(kept),
                status=dict(Counter(r["status"] for r in rows)),
                decision=dict(Counter(r["decision"] for r in rows)),
                status_counts=dict(Counter(r["status"] for r in rows)),
                decision_counts=dict(Counter(r["decision"] for r in rows)),
                missing_categories=dict(Counter(r["status"] for r in rows if "match" in r)),
                affected_records=sum(bool(r["events"]) for r in rows),
                event_count=sum(events.values()), event_counts=dict(events), event_examples=sample,
                change_counts=dict(Counter(c for r in rows for c in r["changes"])),
                changed_records=sum(bool(r["changes"]) for r in rows),
                repeated_groups=len(repeated),
                conflict_groups=sum(r["decision"] == "conflict" for r in repeated),
                usable_min=fmt(min(values)) if values else None,
                usable_max=fmt(max(values)) if values else None)


def quality(rows, rules):
    parts = defaultdict(list, {name: [] for name in rules})
    for r in rows:
        parts[r["metric"]].append(r)
    return dict(**summary(rows, one_metric=len(parts) == 1),
                by_metric={k: summary(v) for k, v in parts.items()})


def escape(text):
    # 让含 HTML、换行或 Markdown 分隔符的原始类别无法破坏汇总表。
    s = html.escape(str(text)).replace("\r", "␍").replace("\n", "␊")
    for ch in "\\|`*[]~":
        s = s.replace(ch, f"&#{ord(ch)};")
    return s or "（空）"


def counts(counter):
    return "、".join(f"{escape(k)} {v}" for k, v in counter.items()) or "无"


def report(q, rules, ops):
    edited = bool(q.get("corrections"))
    categories = "格式、单位或勘误" if edited else "格式或单位"
    separate = "格式、单位及勘误" if edited else "格式、单位"
    lines = [
        "# 汇总表清洗核对单", "",
        f"共 {q['total']} 个来源值，保留 {q['usable']} 个独立点，隔离 {q['isolated']} 个。"
        f"问题涉及 {q['affected_records']} 条记录，共 {q['event_count']} 个事件。"
        f"{categories}发生变化的记录有 {q['changed_records']} 条。", "",
        "每条记录只有一个状态和一个处置。事件可叠加，例如缺测值同时属于冲突组。"
        "同值组只给后续记录记 duplicate，冲突组每条记 conflict。"
        f"exclude 不重复计入事件。{separate}变更另计。", "",
        f"- 状态分布为 {counts(q['status_counts'])}。",
        f"- 处置分布为 {counts(q['decision_counts'])}。",
        f"- 事件分布为 {counts(q['event_counts'])}。",
        f"- 变更分布为 {counts(q['change_counts'])}。",
        f"- 重复组共 {q['repeated_groups']} 组，其中 {q['conflict_groups']} 组整体隔离。",
        "", "## 按指标复算", "",
        "|指标|目标单位|点值区间|来源|可用|可用最小至最大|受影响记录|事件|重复组|冲突组|",
        "|---|---|---|---:|---:|---|---:|---:|---:|---:|"]
    for metric, s in q["by_metric"].items():
        unit, domain = "未定义", "未判断"
        if metric in rules:
            rule = rules[metric]
            unit = escape(rule["target"])
            lo = "−∞" if rule["lower"] is None else fmt(rule["lower"])
            hi = "+∞" if rule["upper"] is None else fmt(rule["upper"])
            domain = rule["bounds"][0] + lo + ", " + hi + rule["bounds"][1]
        extent = f"{s['usable_min']} 至 {s['usable_max']}" if s["usable"] else "无"
        lines.append(f"|{escape(metric)}|{unit}|{domain}|{s['total']}|{s['usable']}|{extent}|"
                     f"{s['affected_records']}|{s['event_count']}|{s['repeated_groups']}|{s['conflict_groups']}|")
    lines.extend(["", "|指标|状态|处置|缺失类别|事件|变更|", "|---|---|---|---|---|---|"])
    for metric, s in q["by_metric"].items():
        fields = ("status_counts", "decision_counts", "missing_categories", "event_counts", "change_counts")
        lines.append("|" + "|".join([escape(metric)] + [counts(s[k]) for k in fields]) + "|")
    lines.extend(["", "## 问题索引", "",
                  "每个指标每类事件依来源顺序列出最多三个 id，可直接打开 trace.jsonl 对应行。", ""])
    if not q["event_count"]:
        lines.append("本批无事件。")
    for metric, s in q["by_metric"].items():
        if s["event_examples"]:
            refs = [f"{escape(event)} → " + ", ".join(map(str, ids))
                    for event, ids in s["event_examples"].items()]
            lines.append(f"- {escape(metric)}　" + "；".join(refs))
    lines.extend([
        "", "## 复核路径", "",
        "联合键操作顺序为 " + (" → ".join(ops) or "原样保留") + "，再与映射后的指标共同判重。"
        "先判状态，再处置。键不全的记录不参与归组。完整组仅在所有成员均为合格点且"
        "目标值精确相等时保留首条，先后由映射顺序和逻辑记录号决定。",
        "", "按 clean.csv 的 id 读取 trace.jsonl 同一行，用 file、record、value_column 和 ref 回查。"
        "record 按 CSV 逻辑记录计数，表头为 1。映射序号 mapping_index 从 0 开始。"
        "group 指向组内首条 id。核验时按 status 查看分类，按 decision 筛 keep 可逐行还原 usable.csv。",
        "", "仅对字典明示的单元格分离有依据的说明性脚注，原文留存。值和单位清理首尾空白、全角 ASCII、数学负号及希腊小写 μ。文本码优先，"
        "数字码按精确十进制比较。换算值为原数乘 factor 再加 offset。"
        "合格点填 value，超界点的 converted 留在追踪文件，带限定符的 operator 与 limit 单列保留。",
        "", "在 Skill 根目录执行 `python3 run.py` 可按默认路径复跑，"
        "执行 `python3 run.py --verify` 可只读复算并对比六个文件。"
        "如首次调用指定了路径或映射参数，复跑和复算均需保留原参数。",
        "", "优先复核未知指标、未知单位和整组冲突，再核查键缺失、无效格式、界外值与限定值。"
        "隔离说明当前规则下不能作为独立点使用。没有插补、截尾、反推个体或裁定原始文献正误。"
    ])
    return "\n".join(lines) + "\n"


def write_outputs(folder, rows, rules, ops, grid=None):
    q = quality(rows, rules)
    scope={}
    counts_by_file={}
    for r in rows:
        part=counts_by_file.setdefault(r["file"],dict(records=set(),total=0,usable=0))
        part["records"].add(r["record"])
        part["total"]+=1
        part["usable"]+=int(r["decision"]=="keep")
        if "code_scope" not in r:continue
        pair=(r["metric"],r["normalized_unit"])
        count=scope.setdefault(pair,Counter())
        count["total"]+=1
        count["keep"]+=int(r["decision"]=="keep")
        count["missing"]+=int("match" in r)
        count["conflict"]+=int(r["decision"]=="conflict")
        count["unknown_unit"]+=int(r["status"]=="unknown_unit")
    for part in counts_by_file.values():
        part["records"]=len(part["records"])
    q["by_file"]=counts_by_file
    if scope:
        q["unit_scope"]=[dict(metric=m,source_unit=u,**counts) for (m,u),counts in scope.items()]
    edits = [dict(id=r["id"], decision=r["decision"], **r["correction"]) for r in rows if "correction" in r]
    if edits:
        q["corrections"] = edits
    if grid:
        q["coverage"] = grid.summarize(rows,q["usable"])
    with ((folder / FILES["clean"]).open("w", encoding="utf-8", newline="") as clean,
          (folder / FILES["usable"]).open("w", encoding="utf-8", newline="") as usable,
          (folder / FILES["trace"]).open("w", encoding="utf-8", newline="") as trace):
        whole, selected = [csv.DictWriter(f, fieldnames=FIELDS) for f in (clean, usable)]
        whole.writeheader()
        selected.writeheader()
        for r in rows:
            view = project(r)
            whole.writerow(view)
            if r["decision"] == "keep":
                selected.writerow(view)
            trace.write(dump(r) + "\n")
    (folder / FILES["qc"]).write_text(dump(q, pretty=True) + "\n", encoding="utf-8")
    notes = report(q, rules, ["逐列处理，详见字段说明"] if grid else ops)
    notes+="\n## 逐表核对\n\n每份来源的逻辑记录只数一次。一个宽表记录可对应多个值。\n\n|原件|记录数|值格数|保留格数|\n|---|---:|---:|---:|\n"
    for name,part in q["by_file"].items():
        notes+=f"|{escape(name)}|{part['records']}|{part['total']}|{part['usable']}|\n"
    if scope:
        notes += "\n## 按原单位核对缺测\n\n先核原单位，再在本指标与该单位内匹配文字码、数字码。换算后的相同数字不能反推缺失。各计数可能交叠。\n\n|指标|原单位|来源|命中缺测码|未识别单位|冲突涉及|保留|\n|---|---|---:|---:|---:|---:|---:|\n"
        for (m,u),s in scope.items():
            notes += f"|{escape(m)}|{escape(u)}|{s['total']}|{s['missing']}|{s['unknown_unit']}|{s['conflict']}|{s['keep']}|\n"
    if edits:
        notes += "\n## 逐格签发勘误\n\n原文保留，按签发值重新分类和归组。原句与摘要见 qc.json 和 trace.jsonl。\n"
        for edit in edits:
            t = edit["target"]
            line = (f"id {edit['id']}　{t['file']}#{t['record']}.{t['value_column']} "
                    f"{t['metric']} {dump(t['source_key'])} {t['source_ref']}　"
                    f"{t['raw']} → {edit['reading']} {t['raw_unit']}　"
                    f"{edit['source']} {edit['issue']} 第{edit['clause']}句　{edit['decision']}")
            notes += "\n- " + escape(line)
        notes += "\n"
    if q["change_counts"].get("operator"):
        notes += "\n## 限定关系\n\n以下只给界限，不进点值列。逐条按 id 回查原格及换算因子。\n"
        for r in rows:
            if not r["operator"]:
                continue
            outcome = (f"{r['operator']} {r['limit']} {r['unit']}" if r["limit"] else
                       f"{r['operator']}　原单位未获字典换算授权，目标限值留空")
            line = f"id {r['id']}　{r['metric']} {r['ref']}　{r['raw']} {r['raw_unit']} → {outcome}"
            notes += "\n- " + escape(line)
        notes += "\n"
    if grid:
        from grid import display
        notes += display(q['coverage'],escape)
    if any("decimal" in row for row in rows):
        notes += "\n小数符按来源映射 decimal 读取，未声明时使用点号。先判原文文本码。逗号转写见 decimal_token，不移除千分位。\n"
    if any("unit_source" in row for row in rows):
        notes += "\n按 trace.jsonl 的 unit_source 核对原质控表，命中缺失码再查 code_source。编号为含表头的逻辑记录号，规则原件摘要见 result.json。\n"
    (folder / FILES["report"]).write_text(notes, encoding="utf-8")
    audit(folder, rows, q)
    return q


def audit(folder, rows, expected):
    """从落盘结果验证投影、组内守恒、事件数与可用表顺序。"""
    groups = defaultdict(list)
    counters = Counter()
    with ((folder / FILES["clean"]).open(encoding="utf-8", newline="") as a,
          (folder / FILES["usable"]).open(encoding="utf-8", newline="") as b,
          (folder / FILES["trace"]).open(encoding="utf-8") as c):
        full, usable = csv.DictReader(a), csv.DictReader(b)
        require(full.fieldnames == usable.fieldnames == list(FIELDS), "CSV", "输出字段不一致")
        for i, (view, src, line) in enumerate(zip_longest(full, rows, c), 1):
            where = f"输出 id={i}"
            require(src is not None and line and json.loads(line) == src and view == project(src),
                    where, "追踪与全表不一致")
            good = view["status"] == "ok"
            require(bool(view["value"]) == good, where, "点值列与状态不一致")
            key, decision = tuple(json.loads(view["key"])), view["decision"]
            if "" in key:
                expect = "invalid_key" if any(e["problem"]!="blank" for e in src.get("key_errors",[])) else "missing_key"
                require(decision == expect, where, "键不全")
            elif decision=="outside":
                require(expected.get("coverage",{}).get("mode")=="closed" and
                        src.get("expected_record") is None and not src["group_size"],where,"清单外行参与归组")
            else:
                groups[(key, view["metric"])].append((view["value"], decision))
            if decision == "keep":
                require(next(usable, None) == view, where, "可用表内容或顺序不符")
                counters["usable"] += 1
            counters["total"] += 1
            counters["event_count"] += len(src["events"])
            counters["affected_records"] += bool(src["events"])
        require(next(usable, None) is None, "usable.csv", "可用表多行")
    # Recover file totals from the written cells before trusting the summary.
    seen=defaultdict(set)
    totals=Counter()
    accepted=Counter()
    with (folder / FILES["clean"]).open(encoding="utf-8",newline="") as stream:
        for rec in csv.DictReader(stream,strict=True):
            f=rec["file"]
            address=(rec["record"],rec["value_column"])
            require(address not in seen[f],f,"一个来源格被重复登记")
            seen[f].add(address)
            totals[f]+=1
            accepted[f]+=int(rec["decision"]=="keep")
    counted={f:dict(records=len({a for a,b in cells}),total=totals[f],usable=accepted[f])
             for f,cells in seen.items()}
    require(counted==expected["by_file"],"qc.by_file","来源记录、值格或可用数不守恒")
    for key, values in groups.items():
        points = {v for v, _ in values}
        if "" not in points and len(points) == 1:
            decisions = ["keep"] + ["duplicate"] * (len(values) - 1)
        else:
            decisions = ["exclude"] if len(values) == 1 else ["conflict"] * len(values)
        require([d for _, d in values] == decisions, "decision", f"组内不守恒 {key!r}")
    q = json.loads((folder / FILES["qc"]).read_text(encoding="utf-8"))
    require(q == expected, "qc.json", "序列化不一致")
    for k in ("total", "usable", "event_count", "affected_records"):
        require(counters[k] == q[k] == sum(m[k] for m in q["by_metric"].values()),
                "qc.json", f"{k} 分项与总计不一致")
