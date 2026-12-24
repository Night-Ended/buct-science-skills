#!/usr/bin/env python3
"""Read observed records, validate the design, run the plan, and write an audit bundle."""
import argparse
import csv
import hashlib
import json
import math
import platform
import re
import sqlite3
import sys
from collections import Counter
from contextlib import closing
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

sys.dont_write_bytecode = True
import support
import technical
import influence
from inference import analyze, BACKEND
from present import report, forest
from contract import Conflict, require, digest, check_dest, schema, check_contract, verify_bundle
from mapping import inside, evidence, collision, snapshot_db, tables, inspect_file

NUM = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
INT = re.compile(r"0|-?[1-9][0-9]*")
CODE = ("run.py", "inference.py", "present.py", "contract.py", "mapping.py", "support.py", "influence.py", "technical.py")


def source(path, trace, label=None):
    require(not path.is_symlink() and path.is_file(), f"{path} 缺失、非普通文件或为符号链接")
    data = path.read_bytes()
    trace["sources"].append(dict(file=label or path.name, bytes=len(data), sha256=digest(data)))
    return data


def document(data, label, decimal=False):
    def unique(pairs):
        out = {}
        for key, value in pairs:
            require(key not in out, f"{label} 重复字段 {key}")
            out[key] = value
        return out

    def bad(value):
        raise Conflict(f"{label} 非法 JSON 数值 {value}")

    obj = json.loads(data.decode("utf-8-sig"), object_pairs_hook=unique,
                     parse_float=Decimal if decimal else float, parse_constant=bad)
    require(type(obj) is dict, f"{label} 须为对象")
    return obj


def validate(plan):
    def label(s):
        return type(s) is str and s.strip() and "\x00" not in s

    required = {"file", "id", "group", "value", "unit", "design", "groups",
                "comparisons", "alpha", "missing"}
    require(required <= plan.keys(), "plan.json 缺少 " + ", ".join(sorted(required - plan.keys())))
    unknown = plan.keys() - required - {"table", "metric", "threshold", "basis", "technical", "unit_column", "locator", "review", "invalid_policy", "missing_policy"}
    require(not unknown, "plan.json 有未映射字段 " + ", ".join(sorted(unknown)))
    plan.setdefault("metric", plan["value"])
    design = plan["design"]
    require(design in ("independent", "paired"), "plan.design 只支持 independent 和 paired")
    ids = plan["id"]
    require(isinstance(ids, list) and ids and all(map(label, ids)), "plan.id 应为非空列名数组")
    for k in ("file", "group", "value", "metric", "unit", *(["table"] if "table" in plan else [])):
        require(label(plan[k]), f"plan.{k} 需要非空文本")
    fields = ids + [plan["group"], plan["value"]]
    require(len(fields) == len(set(fields)), "plan.id、group、value 列重叠或重复")
    groups = plan["groups"]
    require(type(groups) is list and len(groups) >= 2 and
            (all(type(g) is int for g in groups) or all(label(g) for g in groups))
            and len(set(groups)) == len(groups), "plan.groups 需要至少两个不同的同类型整数或文本")
    require(design != "paired" or len(groups) == 2, "plan.groups 配对设计限两组")
    for field in ("locator", "unit_column"):
        if field in plan:
            require(label(plan[field]) and plan[field] not in fields,
                    f"plan.{field} 需要单独的原表字段")
    if "unit_column" in plan and "locator" in plan:
        require(plan["locator"] != plan["unit_column"], "定位列不能用作量纲列")
    if "review" in plan:
        checks = plan["review"]
        require(isinstance(checks, dict) and set(checks) == {
                    "omnibus", "dispersion", "standardize", "simultaneous"}
                and all(type(v) is bool for v in checks.values()),
                "review 要明确给出四个布尔值 omnibus、dispersion、standardize、simultaneous")
        require(not checks["omnibus"] or (design == "independent" and len(groups) >= 3),
                "总体 Welch 检验仅对独立三组及以上启用")
        require(not checks["dispersion"] or design == "independent",
                "配对设计请诊断差值，不能把两侧当独立组做方差齐性检验")
    contrasts = plan["comparisons"]
    require(type(contrasts) is list and contrasts, "plan.comparisons 需要非空预设清单")
    seen_pairs = {}
    for i, pair in enumerate(contrasts):
        require(type(pair) is list and len(pair) == 2 and pair[0] != pair[1] and
                all(type(x) is type(groups[0]) and x in groups for x in pair),
                f"plan.comparisons[{i}] 需要两个已声明、类型匹配且不同的组名")
        identity = frozenset(pair)
        if identity in seen_pairs:
            j = seen_pairs[identity]
            raise Conflict(f"comparisons[{j}] 与 comparisons[{i}] 属于同一双侧假设，请核对预设族，未另作去重")
        seen_pairs[identity] = i
    for k in ("alpha", *(["threshold"] if "threshold" in plan else [])):
        val = plan[k]
        require(type(val) in (Decimal, int) and 0 < float(val) < (1 if k == "alpha" else math.inf),
                f"plan.{k} 数值无效")
        if k == "alpha":
            plan[k] = float(val)
    for k in ("invalid_policy", "missing_policy"):
        require(plan.get(k, "stop") in ("exclude", "stop"), f"{k} 只能为 exclude 或 stop")
    missing = plan["missing"]
    require(type(missing) is list and all(x is None or type(x) in (str, int, Decimal)
                                         for x in missing), "plan.missing 只接受 null、原串或十进制数")
    file = Path(plan["file"])
    require(not file.is_absolute() and ".." not in file.parts, "plan.file 必须位于输入目录内")
    require("table" in plan or file.suffix.lower() == ".csv", "plan.table SQLite 必须指定表名")
    return fields


def ident(s):
    return '"' + s.replace('"', '""') + '"'


def sqlite_records(path, table, fields, trace):
    with closing(snapshot_db(path)) as db:
        catalog = tables(db)
        require(table in catalog,
                f"plan.table {table!r} 不是当前库的真实用户表")
        cols = [r[1] for r in db.execute("SELECT * FROM pragma_table_xinfo(?)", (table,))]
        absent = [s for s in fields if s not in cols]
        require(not absent, f"SQLite {table!r} 缺列 {absent!r}")
        rowid = None if catalog[table][4] else next(
            (x for x in ("rowid", "_rowid_", "oid") if x not in {c.lower() for c in cols}), None)
        projection = ([rowid] if rowid else []) + fields
        query = f"SELECT {', '.join(map(ident, projection))} FROM main.{ident(table)}"
        trace["reader"] = dict(kind="sqlite", table=table, select=query, columns=fields,
                               mode="ro immutable query_only", rowid=rowid)
        for i, row in enumerate(db.execute(query), 1):
            if rowid:
                yield f"{table} {rowid}={row[0]}", row[1:]
            else:
                yield f"{table} record #{i}", row


def csv_records(path, fields, trace):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        header = next(reader, [])
        require(header and len(set(header)) == len(header), f"{path.name} 表头缺失或重复")
        absent = [s for s in fields if s not in header]
        require(not absent, f"{path.name} 表头缺列 {absent!r}")
        indices = [header.index(s) for s in fields]
        trace["reader"] = dict(kind="csv", columns=fields, encoding="utf-8-sig")
        try:
            while True:
                line = reader.line_num + 1
                row = next(reader, None)
                if row is None:
                    break
                require(len(row) == len(header), f"{path.name} line {line} 列数与表头不符")
                yield f"{path.name} line {line}", [row[i] for i in indices]
        except csv.Error as exc:
            raise Conflict(f"{path.name} line {reader.line_num} CSV 格式错误 {exc}") from exc


def raw(v):
    if type(v) is bytes:
        return {"blob_hex": v.hex()}
    if type(v) is float and not math.isfinite(v):
        return {"real": str(v)}
    if type(v) is Decimal:
        return {"number": str(v)}
    return v


def classify(value, texts, numbers):
    if value is None:
        return "missing", "null", None
    if type(value) is str and value in texts:
        return "missing", "text_code", None
    text = str(value).strip()
    if not NUM.fullmatch(text):
        return "invalid", "not_decimal", None
    if len(text) > 2048 or (("e" in text.lower()) and abs(int(text.lower().split("e")[1])) > 2000):
        raise Conflict("读数超出支持的十进制范围，未作为缺失删除")
    number = Decimal(text)
    if number in numbers:
        return "missing", "numeric_code", None
    return "used", None, Fraction(number)


def collect(path, plan, fields, trace, *, recovery=None):
    sqlite = "table" in plan
    conditions = trace.get('sensitivity_request', {}).get('keys', [])
    tech="technical" in plan
    origins={}
    fields = fields + conditions + ([plan["technical"]["origin"]] if tech else [])
    review_cols = [k for k in ("locator", "unit_column") if k in plan]
    require(not any(plan[k] in fields for k in review_cols),
            "来源序号与量纲列须独立于读数、条件和技术流水")
    fields = fields + [plan[k] for k in review_cols]
    locators = {}
    records = (sqlite_records(path, plan["table"], fields, trace)
               if sqlite else csv_records(path, fields, trace))
    groups, ids = plan["groups"], plan["id"]
    paired = plan["design"] == "paired"
    seen, issues, rows, other = {}, [], [], {}
    projection = hashlib.sha256()
    first, conflicts = {}, []
    for idx, (where, row) in enumerate(records, 1):
        projection.update((json.dumps([raw(v) for v in row], ensure_ascii=False,
                                      allow_nan=False, separators=(",", ":")) + "\n").encode("utf-8"))
        keys = row[:len(ids)]
        group, value = row[len(ids):len(ids)+2]
        extra = row[len(ids)+2:]
        if not sqlite and type(groups[0]) is int and INT.fullmatch(group):
            group = int(group)
        audit = dict(index=idx, source=where, id={k: raw(v) for k, v in zip(ids, keys)},
                     group=raw(group), value=raw(value), status="pending")
        if review_cols:
            attached = dict(zip(review_cols, extra[-len(review_cols):], strict=True))
            extra = extra[:-len(review_cols)]
            for k, item in attached.items():
                audit[k] = raw(item)
            if "locator" in attached:
                ref = attached["locator"]
                if type(ref) not in (str, int) or not str(ref).strip():
                    issues.append(f"{where} 来源列 {plan['locator']} 为空或类型无效")
                elif ref in locators:
                    issues.append(f"{where} 与 {locators[ref]} 的 {plan['locator']}={ref!r} 重复，请核对两条来源")
                else:
                    locators[ref] = where
            if "unit_column" in attached and attached["unit_column"] != plan["unit"]:
                issues.append(f"{where} id={audit['id']!r} 来源={attached.get('locator')!r} "
                              f"{plan['unit_column']}={audit['unit_column']!r} 与 {plan['unit']!r} 不符，先核准量纲")
        if conditions:
            audit["conditions"] = {k: raw(v) for k,v in zip(conditions,extra,strict=True)}
        trace["records"].append(audit)
        if tech:
            ref=extra[0]
            audit["origin"]=raw(ref)
            if type(ref) not in (str,int) or not str(ref).strip():
                issues.append(f"{where} 采集号缺失或类型非法，请核实流水")
            elif ref in origins:
                issues.append(f"{plan['technical']['origin']}={ref!r} 重复。见 {origins[ref]} 和 {where}，核准原始采集流水后再算")
            else:
                origins[ref]=where
        if type(group) is not type(groups[0]) or group not in groups:
            suspect = collision(groups, group, trace["group_policy"]) if sqlite else None
            if suspect is not None:
                conflicts.append((suspect, group, where))
                audit["status"] = "type_conflict"
                continue
            if tech:
                issues.append(f"{where} {plan['group']}={group!r} 不属于技术复测计划的组别。请核准原始标签及全部组别，不能自动排除或改组")
            audit["status"] = "outside"
            key = (type(group), group)
            other[key] = other.get(key, 0) + 1
            continue
        first.setdefault(group, where)
        key = tuple((type(k), k) for k in keys)
        bad = [col for col, val in zip(ids, keys) if val is None or
               (isinstance(val, (str, bytes)) and not val.strip()) or
               (isinstance(val, float) and not math.isfinite(val))]
        if bad:
            issues.append(f"{where} 空键或非法标识 {bad!r} id={audit['id']!r}")
        unit = (key, group) if paired else key
        if unit in seen and (not tech or group != seen[unit]["group"]):
            prev = seen[unit]
            kind = "配对同组重复" if paired else ("跨组重复" if group != prev["group"] else "独立单位重复")
            issues.append(f"{where} {kind} id={audit['id']!r} group={group!r}，"
                          f"另见 {prev['source']} group={prev['group']!r}")
        if tech:
            seen.setdefault(unit,audit)
        else:
            seen[unit] = audit
        rows.append(dict(index=idx, key=key, group=group, value=value, audit=audit))
    trace["projection"] = dict(columns=fields, records=len(trace["records"]),
                               sha256=projection.hexdigest(), encoding="UTF-8 compact JSON array per row + LF")
    for label, observed, where in conflicts:
        original = first.get(label, "plan.groups")
        issues.append(f"{where} 列 {plan['group']!r} 组别类型冲突，"
                      f"{observed!r} ({type(observed).__name__}) 与 {original} 的 "
                      f"{label!r} ({type(label).__name__}) 表示可能重叠，未合并")
    trace["other_groups"] = [dict(group=raw(g), type=typ.__name__, n=n)
                             for (typ, g), n in other.items()]
    if tech:
        issues.extend(technical.check_counts(rows,trace))
    if issues:
        if tech and not paired:
            bykey={}
            for r in rows:
                bykey.setdefault(r["key"],[]).append(r["audit"])
            for members in bykey.values():
                if len({v["group"] for v in members})>1:
                    issues.append("跨组原始位置 " + "、".join(v["source"] for v in members) + "。先核准单位归属")
        raise Conflict(*issues)
    trace["log"].append(f"整表读取 {len(trace['records'])} 行。指定组 {len(rows)} 行已完成原键检查")
    texts = {v for v in plan["missing"] if type(v) is str}
    numbers = {v for v in plan["missing"] if type(v) in (int, Decimal)}
    for row in rows:
        audit = row["audit"]
        try:
            status, reason, row["v"] = classify(row["value"], texts, numbers)
        except Conflict as exc:
            raise Conflict(f"{audit['source']} {exc}") from exc
        audit.update(status=status, reason=reason)
    if tech:
        excess=technical.check_counts(rows,trace,classified=True)
        if excess:
            raise Conflict(*excess)
    # Apply the approved exclusions to raw in-scope observations, before
    # unit averaging or pair matching. Never relax technical-point validation.
    policy = {k: plan.get(k + "_policy", "stop") for k in ("invalid", "missing")}
    if tech:
        policy["invalid"] = "stop"
    trace["reading_policy"] = policy
    withheld = []
    for row in rows:
        audit = row["audit"]
        kind = audit["status"]
        if policy.get(kind) == "stop":
            label = "缺测" if kind == "missing" else "非法或非点值"
            anchor = audit.get("locator", audit.get("origin"))
            ref = "" if anchor is None else f" 流水={anchor!r}"
            withheld.append(f"{audit['source']}{ref} 列 {plan['value']!r} "
                            f"{label}（{audit['reason']}），不允许排除。核准原始读数和处理规则后重算")
    if withheld:
        withheld.append(recovery or "未提供处理规则按停算执行。查阅任务和字典，仅在获准时分别给 missing_policy 或 invalid_policy 填 exclude，再用新空目录复跑。")
        raise Conflict(*withheld)
    return rows


def verify(analysis, plan, counts):
    """Check accounting independently of the report, before publishing."""
    groups, contrasts = analysis["groups"], analysis["contrasts"]
    valid = (sum(s["n_total"] for s in groups) + counts["outside"] == sum(counts.values())
             and sum(s["n"] for s in groups) == counts["used"]
             and all(s["n"] + s["n_unpaired"] + s["n_invalid"] + s["n_missing"] == s["n_total"]
                     for s in groups))
    if plan["design"] == "paired":
        valid = valid and counts["used"] == 2 * analysis["n_pairs"]
    require(valid, "trace.records 与组别样本量不守恒")
    require([[c["left"], c["right"]] for c in contrasts] == plan["comparisons"],
            "analysis.contrasts 与计划顺序不一致")
    require(all((c["p_holm"] is not None) == analysis["family_complete"] for c in contrasts),
            "analysis.contrasts 多重校正范围与计划不一致")
    for i, c in enumerate(contrasts):
        if c["ci"] is not None:
            require(c["ci"][0] < c["effect"] < c["ci"][1] and 0 <= c["p"] <= 1 and
                    (c["p_holm"] is None or c["p"] <= c["p_holm"] <= 1),
                    f"analysis.contrasts[{i}] 置信限或概率无效")


def save(path, data):
    payload = data.encode("utf-8") if isinstance(data, str) else data
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as out:
        out.write(payload)


def encoded(obj):
    """Write decimal literals as JSON numbers without an intermediate binary64 cast."""
    def emit(v):
        if isinstance(v, Decimal):
            require(v.is_finite(), "非有限十进制数")
            return str(v)
        if isinstance(v, dict):
            return "{" + ", ".join(emit(k) + ": " + emit(value) for k, value in v.items()) + "}"
        if isinstance(v, list):
            return "[" + ", ".join(emit(x) for x in v) + "]"
        return json.dumps(v, ensure_ascii=False, allow_nan=False)
    return "{\n" + ",\n".join("  " + emit(k) + ": " + emit(v) for k,v in obj.items()) + "\n}\n"


def compare_lineage(prior, fresh):
    def typed(value):
        return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False)
    for key in ("records", "pairs"):
        expected, given = fresh[key], prior.get(key)
        require(type(given) is list and len(given) == len(expected),
                f"trace.{key} 条目数量与原件复算不一致")
        for index, (old, new) in enumerate(zip(given, expected)):
            require(typed(old) == typed(new),
                    f"trace.{key}[{index}] 身份、来源、组别或去向与原件复算不一致")
    for key in ("reader", "other_groups", "counts", "reasons"):
        require(typed(prior.get(key)) == typed(fresh[key]), f"trace.{key} 与原件复算不一致")


def attach(src, plan, fields, trace, override):
    filename='sensitivity.json'
    supplied=(src/filename).exists()or(src/filename).is_symlink()
    trace['mapping_origin']='file' if supplied else ('argument' if override is not None else 'absent')
    if override is not None and not supplied:
        trace['external_support_digest']=digest(override.encode('utf-8'))
        require(override.strip(),'外部条件映射为空，未运行补充分析')
    if supplied:
        data=source(inside(src,filename),trace,filename)
        trace['sources'][-1]['role']='condition_mapping'
    cfg=support.request(src,plan,fields,trace['bindings'],document,override)
    if cfg:
        if supplied:
            require(cfg['sha256']==digest(data),'条件声明读取时改变，请重取一致快照')
        trace['sensitivity_request']=cfg

def same(left,right):
    return json.dumps(left,ensure_ascii=False,sort_keys=True,allow_nan=False)==json.dumps(right,ensure_ascii=False,sort_keys=True,allow_nan=False)

def main(args):
    src, dest = args.input.resolve(), args.output.resolve()
    if args.inspect:
        return inspect_file(src, args.inspect)
    if args.verify:
        require(args.plan_json is None and args.support_json is None and args.evidence is None and
                args.case_id is None and args.sha256 is None and args.task=="task.md" and
                args.dictionary=="dictionary.md" and args.group_policy=="strict",
                "核验请只给输入和交付目录，可另传 --plan 比对原映射文件或 --influence 确认开关")
        receipt = verify_bundle(src, dest, args.plan)
        if receipt["status"] != "blocked":
            # Reconstruct only known inputs. Never execute strings from a receipt.
            import tempfile
            prior = document((dest / "trace.json").read_bytes(), "trace.json")
            expected=prior.get("influence_requested")
            require(type(expected) is bool and (not args.influence or expected),"暂去开关不一致")
            files=prior["sources"]
            bound=prior["bindings"]
            ext=any(e.get("role")=="external_plan" for e in files)
            recipe=inside(dest,"reproduce/plan.json")
            if args.plan is not None:
                require(args.plan.read_bytes()==recipe.read_bytes(), "核验计划与登记的映射不符")
            override=None
            if prior["mapping_origin"]=="argument":
                override=inside(dest,"reproduce/sensitivity.json").read_bytes().decode("utf8")
            source_hash=[e["sha256"] for e in files if e.get("role")=="data"]
            require(len(source_hash)==1,"数据文件声明数量不符")
            pol=prior["group_policy"]
            require(pol in ("strict","numeric","typed"),"无效的组别类型策略")
            options=argparse.Namespace(input=src,verify=False,inspect=None,
                case_id=prior["case_option"],task=bound["task"],dictionary=bound["dictionary"],
                evidence=prior.get("policy_basis",{}).get("quote"),group_policy=pol,
                plan_json=None,plan=recipe if ext else None,support_json=override,
                influence=expected,sha256=source_hash[0])
            with tempfile.TemporaryDirectory(prefix="mean-recheck-")as directory:
                options.output=tmp=Path(directory)
                outcome=main(options)
                require(outcome["status"]==receipt["status"],"按登记原件重新执行的交付状态不符")
                fresh=document((tmp/"trace.json").read_bytes(),"trace.json")
                require(same(fresh["replay_args"],prior["replay_args"]),"复跑参数与原件、选项不符")
                compare_lineage(prior,fresh)
                for k in ("condition_cells","sensitivity_request"):
                    require(same(prior.get(k),fresh.get(k)),"共同条件成员或证据与原件不符")
                for name in fresh["outputs_sha256"]:
                    require(inside(dest,name).read_bytes()==(tmp/name).read_bytes(),
                            f"{name} 与原件复算不符，请核对输入、代码和环境")
                require((dest/"trace.json").read_bytes()==(tmp/"trace.json").read_bytes(),
                        "来源或复跑清单与本次核验不符")
                if expected:
                    a=document((tmp/"analysis.json").read_bytes(),"analysis.json")
                    receipt["influence_checked"]=len(a["influence"]["omissions"])
                receipt.update(projection=fresh["projection"]["sha256"],records=len(fresh["records"]),
                               pairs=len(fresh["pairs"]))
        receipt["scope"]=("bound file fingerprints only; no computed results" if receipt["status"]=="blocked"
                          else "same environment re-execution from original inputs and registered options")
        return receipt
    check_dest(src, dest)
    trace = dict(sources=[], records=[], pairs=[], other_groups=[], log=[],
                 environment=dict(python=sys.version, platform=platform.system(),
                                  sqlite=sqlite3.sqlite_version, statistics=BACKEND))
    result = dict(case_id=args.case_id, status="blocked", analysis="analysis.json",
                  report="report.md", trace="trace.json", plot=None, issues=[],
                  sources=[], change_log=trace["log"], uncertainty=[])
    code = {k: Path(__file__).with_name(k).read_bytes() for k in CODE}
    trace["code_sha256"] = {k: digest(v) for k, v in code.items()}
    plan_data = svg = None
    stage = "case.json"
    try:
        trace["contract"] = contract = {}
        trace["case_option"]=args.case_id
        casefile = src / stage
        if args.case_id is not None:
            require(type(args.case_id) is str and args.case_id.strip(), "缺少有效 case_id")
        if casefile.exists() or args.case_id is None:
            case = document(source(casefile, trace), stage)
            ident = case.get("case_id")
            require(type(ident) in (int, str) and str(ident).strip(), "case.json 缺少有效 case_id")
            result["case_id"] = ident
            require(args.case_id is None or str(ident) == args.case_id, "case_id 与工单冲突")
            trace["contract"] = contract = schema(case.get("output_contract"))
        stage = "task / dictionary"
        evidence(src, args, trace, source)
        stage = "plan.json"
        if args.plan_json is not None:
            plan_data = args.plan_json.encode("utf-8")
            trace["sources"].append(dict(file="plan.json", bytes=len(plan_data), sha256=digest(plan_data)))
        else:
            plan_data = source(args.plan or src / stage, trace, stage)
        if args.plan or args.plan_json is not None:
            trace["sources"][-1]["role"] = "external_plan"
        plan = document(plan_data, stage, decimal=True)
        fields = validate(plan)
        trace["plan"] = plan
        stage = plan["file"]
        path = inside(src, stage)
        source(path, trace, stage)
        trace["sources"][-1]["role"] = "data"
        if args.sha256:
            require(trace["sources"][-1]["sha256"] == args.sha256.lower(),
                    f"{stage} SHA-256 与核准的输入指纹不符")
        replay = []
        def option(k,v):
            # Values beginning with a dash must be a single argv token.
            replay.extend([k+"="+v] if v.startswith("-") else [k,v])
        for k,v in [("--task",args.task),("--dictionary",args.dictionary),
                    ("--group-policy",args.group_policy),("--sha256",trace["sources"][-1]["sha256"])]:
            option(k,v)
        if args.evidence is not None:
            option("--evidence",args.evidence)
        if args.case_id is not None:
            option("--case-id",args.case_id)
        if args.influence:
            replay.append("--influence")
        trace["influence_requested"] = args.influence
        trace["replay_args"] = replay
        data_sha=trace['sources'][-1]['sha256']
        attach(src,plan,fields,trace,args.support_json)
        if args.support_json is not None:
            option('--support-json',args.support_json)
        tech="technical" in plan
        if tech:technical.authorize(src,plan,fields,trace)
        rows = collect(path, plan, fields, trace)
        require(digest(path.read_bytes()) == data_sha,
                f"{stage} 在读取期间发生变化，需固定快照")
        stage = "统计计算"
        supplement=support.compute(plan,rows,trace)
        analysis = technical.run(plan, rows, trace, analyze) if tech else analyze(plan, rows, trace)
        if args.influence:
            extra=influence.compute(plan,analysis,rows,trace)
            analysis['influence']=extra
            if extra.get('reason'):
                analysis['issues'].append(extra['reason'])
            trace['log'].append(f"复核单单位影响，实际暂去诊断 {len(extra['omissions'])} 次，保持全样本结果")
            result['uncertainty'].append("暂去分析单位仅用于核查影响，不能据此选择纳入名单或另报显著性")
        if supplement:
            analysis['sensitivity']=supplement
            trace['log'].append('按授权保留全部有效原行，另核条件等权和双方共有条件的描述性均差')
            result['uncertainty'].append('同条件不能证明来自同一试件，重复权重和条件构成均可能影响比较。无共同条件时无法给出该均差')
        counts = Counter(r["status"] for r in trace["records"])
        unit_counts=Counter(v["status"]for v in trace["units"]) if tech else counts
        verify(analysis, plan, unit_counts)
        if tech:trace["unit_counts"]=dict(unit_counts)
        trace["log"].append("核实分析行与组内去向守恒、比较原序、区间与校正范围")
        trace["counts"] = dict(counts)
        trace["reasons"] = dict(Counter(r["reason"] for r in trace["records"] if r.get("reason")))
        trace["log"].append(f"只读。分析 {counts['used']} 行，组外 {counts['outside']}，"
                            f"缺失 {counts['missing']}，非法 {counts['invalid']}，"
                            f"有效但未配对 {counts['unpaired']}。未插补或剔除离群值")
        trace["log"].append(f"{plan['design']}。按原序左减右，预设 {len(plan['comparisons'])} 项。"
                            + ("整族 Holm" if analysis["family_complete"] else "族不完整，未校正"))
        result["issues"] = analysis["issues"]
        result["uncertainty"].append("独立性和抽样代表性须由设计支持。缺测若有选择性，均差可能偏移")
        result["uncertainty"].append("普通双侧边际区间未做多重校正。"
                                     + ("已按计划给定阈值解读" if "threshold" in plan else "未给实际意义阈值"))
        result["reproduce"] = "reproduce/run.py"
        stage = "交付"
        svg = forest(analysis)
        if svg:
            result["plot"] = "forest.svg"
        planned = {"analysis.json", "trace.json", "report.md", "reproduce/run.py"}
        if svg:
            planned.add("forest.svg")
        result["sources"] = [s["file"] for s in trace["sources"]]
        trace["log"].append("核对合同字段、类型与产物路径，未满足项列入 issues")
        result["status"] = "partial" if result["issues"] else "complete"
        limitations = check_contract(contract, result, planned)
        if limitations:
            result["status"] = "partial"
            previous = limitations
            limitations = check_contract(contract, result, planned)
            result["issues"].extend(limitations or previous)
        analysis["status"] = result["status"]
        trace["contract_errors"] = limitations
        narrative = report(analysis, trace)
        if supplement:
            narrative += '\n'+support.describe(supplement)
        if args.influence:
            narrative += influence.describe(analysis)
        encoded(analysis)
    except (ValueError, OSError, ArithmeticError, sqlite3.Error, csv.Error, RecursionError) as exc:
        result["issues"] = getattr(exc, "issues", [f"{stage} {type(exc).__name__} {exc}"])
        result.update(status="blocked", plot=None)
        svg = None
        analysis = dict(status="blocked", groups=[], omnibus=None, contrasts=[], issues=result["issues"])
        trace["log"].append(f"{stage} 停算，未发布推断结果")
        result["uncertainty"] = ["请依据来源修复问题后全量复算"]
        narrative = "# 分析受阻\n\n" + "\n".join("    " + json.dumps(x, ensure_ascii=False)
                                                   for x in result["issues"]) + "\n"
    result["sources"] = [s["file"] for s in trace["sources"]]
    trace.update(status=result["status"], issues=result["issues"], case_id=result["case_id"])
    files = {"analysis.json": encoded(analysis), "report.md": narrative,
             **{f"reproduce/{k}": data for k, data in code.items()}}
    if svg:
        files["forest.svg"] = svg
    if plan_data:
        files["reproduce/plan.json"] = plan_data
    if args.support_json and trace.get('mapping_origin')=='argument':
        files['reproduce/sensitivity.json']=args.support_json.encode('utf-8')
    trace["outputs_sha256"] = {}
    for name, data in files.items():
        save(dest / name, data)
        written = (dest / name).read_bytes()
        require(written and written == (data if isinstance(data, bytes) else data.encode("utf-8")),
                f"{name} 写入校验失败")
        trace["outputs_sha256"][name] = digest(written)
    result_text = encoded(result)
    trace["outputs_sha256"]["result.json"] = digest(result_text.encode("utf-8"))
    save(dest / "trace.json", encoded(trace))
    if result["status"] != "blocked":
        actual = [f for f in [*files, "trace.json"] if (dest / f).is_file() and (dest / f).stat().st_size]
        require(check_contract(contract, result, actual) == trace["contract_errors"],
                "实际成品路径与合同复核结果不一致")
    save(dest / "result.json", result_text)
    return dict(case_id=result["case_id"], status=result["status"],
                issues=len(result["issues"]), output=str(dest / "result.json"))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--input", type=Path, default=Path("/input"))
    p.add_argument("--output", type=Path, default=Path("/app/output"))
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--inspect", help="只读查看 CSV 表头或 SQLite 用户表与列及原件指纹")
    mode.add_argument("--verify", action="store_true", help="只读核对现有产物及原件的指纹与路径")
    recipe = p.add_mutually_exclusive_group()
    recipe.add_argument("--plan", type=Path, help="工单映射后的外置 JSON 路径")
    recipe.add_argument("--plan-json", help="直接传入映射后的 JSON 文本")
    p.add_argument("--task", default="task.md", help="输入目录中的工单文本")
    p.add_argument("--dictionary", default="dictionary.md", help="输入目录中的字典证据文本")
    p.add_argument("--group-policy", choices=["strict", "numeric", "typed"], default="strict")
    p.add_argument("--evidence", help="非默认组别解释须提供能在工单或字典中定位的原文")
    p.add_argument("--influence", action="store_true", help="按工单对主分析逐一暂去独立记录或整对，保留全样本主结果")
    p.add_argument("--support-json", help="依据工单核准的共同条件描述映射，不覆盖输入文件")
    p.add_argument("--sha256", help="已核准的数据文件 SHA-256")
    p.add_argument("--case-id", help="无 case.json 时提供原工单编号")
    try:
        print(json.dumps(main(p.parse_args()), ensure_ascii=False))
    except (ValueError, OSError, ArithmeticError, sqlite3.Error, csv.Error, KeyError) as exc:
        print(json.dumps({"status": "blocked", "issues": getattr(exc, "issues", [str(exc)])},
                         ensure_ascii=False))
        sys.exit(2)
