#!/usr/bin/env python3
"""离线核对汇总表转录。支持外部列映射、原始码表、只读盘点和脱包复算。"""
import sys
sys.dont_write_bytecode = True

import argparse
import csv
import hashlib
import json
import os
import platform
import tempfile
import unicodedata
from decimal import Decimal
from pathlib import Path

import errata
import portable
import transcript
from sheets import load_sheets, META, check_precedence
from grid import configure, Grid
from contract import HASH_KEYS, fields, validate, verify_sources, verify_table
from audit import FILES, dump, write_outputs
from engine import compile_plan, read_cells, require, resolve

HERE = Path(__file__).resolve().parent
MANIFEST = "result.json"
csv.field_size_limit(32 * 1024 * 1024)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def local(root, name):
    p = Path(name)
    require(not p.is_absolute() and ".." not in p.parts and p.as_posix() == name,
            name, "请使用规范的输入相对路径")
    path = root / p
    require(path.resolve() == path and path.is_file(), name, "缺文件或含符号链接")
    return path


def unique(pairs):
    d = {}
    for k, v in pairs:
        require(k not in d, "JSON", f"重复字段 {k!r}")
        d[k] = v
    return d


def reject_constant(token):
    raise ValueError(f"JSON 非有限数 {token}")


def inspect(args):
    # 只读列目录和首条记录。编码和分隔符为人工指定的候选，不会写回规则。
    for p in sorted(args.input.rglob("*")):
        if p.is_symlink() or not p.is_file():
            continue
        rec = dict(file=p.relative_to(args.input).as_posix(), size=p.stat().st_size)
        if p.suffix.casefold() in (".csv", ".tsv"):
            sep = args.delimiter or ("\t" if p.suffix.casefold() == ".tsv" else ",")
            try:
                with p.open(encoding=args.encoding, newline="") as f:
                    rec.update(encoding=args.encoding, delimiter=sep,
                               header=next(csv.reader(f, delimiter=sep, strict=True), []))
            except (UnicodeError, LookupError, csv.Error, TypeError) as exc:
                rec.update(error=str(exc))
        print(dump(rec))


def expand_columns(plan):
    """Expand only explicit value columns, preserving every physical locator."""
    if not isinstance(plan.get("tables"),list):return
    expanded=[]
    for i,tab in enumerate(plan["tables"]):
        if not isinstance(tab,dict) or "wide" not in tab:
            expanded.append(tab)
            continue
        where=f"tables[{i}].wide"
        cols=tab.get("columns")
        require(isinstance(cols,dict) and "key" in cols and cols.keys() <= {"key","ref"}
                and "footnotes" not in tab,where,"宽表简写只共用键和出处。逐格脚注请按列分别声明")
        spec=tab["wide"]
        require(isinstance(spec,list) and spec,where,"需要按来源顺序逐列列明读数")
        for cell in spec:
            require(isinstance(cell,dict) and set(cell)=={"column","metric","unit"} and
                    all(isinstance(v,str) for v in cell.values()) and cell["column"].strip()
                    and cell["metric"].strip(),where,"需要列名、指标、原单位")
            entry={k:v for k,v in tab.items() if k!="wide"}
            entry["columns"]=dict(cols,value=cell["column"],metric={"constant":cell["metric"]},
                                  unit={"constant":cell["unit"]})
            expanded.append(entry)
    plan["tables"]=expanded


def build(args, folder):
    sources = {}
    result = dict(case_id=None, status="blocked", issues=[], sources=[],
                  change_log=[], uncertainty=[], input_sha256=sources,
                  environment=dict(python=platform.python_version(), unicode=unicodedata.unidata_version),
                  code_sha256={p: digest(HERE / p) for p in ("engine.py", "audit.py", "contract.py", "sheets.py", "grid.py", "errata.py", "transcript.py", "portable.py", "run.py")})

    def read(name, override=None):
        if override is None:
            path, label = local(args.input, name), name
        else:
            path, label = override, f"@{name}/{override.name}"
            require(path.is_file() and not path.is_symlink(), label, "缺指定文件或含符号链接")
            require(not path.resolve().is_relative_to(args.output), label, "源文件不可放在输出中")
        data = path.read_bytes()
        h = sha(data)
        require(label not in sources or sources[label] == h, label, "运行期间文件内容变化")
        sources[label] = h
        return data

    def load(name, override=None, markdown=False, manifest=False):
        try:
            s = read(name, override).decode("utf-8-sig")
            require(s.strip(), name, "文件为空")
            if markdown:
                return s
            obj = json.loads(s, parse_float=Decimal, parse_constant=reject_constant, object_pairs_hook=unique)
            require(isinstance(obj, dict) or manifest and isinstance(obj, list), name, "根须为对象或清单")
            return obj
        except (ValueError, OSError) as e:
            raise ValueError(f"{name}: {e}") from e

    try:
        case = load("case.json", args.case)
        cid = case.get("case_id")
        require(type(cid) in (str, int) and str(cid).strip(), "case.json.case_id", "缺有效编号")
        result["case_id"] = cid
        spec = fields(case.get("output_contract"))
        task = load("task.md", args.order, markdown=True)
        for name in args.source:
            read(name)
        require(args.bind or not (args.approve or args.roster),"--bind","核准码或名册需与原件映射一起使用")
        if args.bind:
            plan,proof=transcript.bind(args,case,task,read)
        else:
            require(args.dictionary or (args.input/"dictionary.json").is_file(),"dictionary.json",
                    "未提供转写，先用 --inspect 查表头，再按说明 --bind 配合 --inspect 核对原件或显式 --dictionary")
            plan = load("dictionary.json", args.dictionary)
        expand_columns(plan)
        refs = None
        try:
            extra = set(plan) - {"tables", "key_ops", "metrics", "rule_tables", "key_schema", "expected_cells", "errata", "code_precedence","reference_only"}
            require(not extra, "dictionary", f"未知配置 {sorted(extra)}")
            items = plan.get("tables")
            require(isinstance(items, list) and items, "tables", "须非空表列表")
            for i, t in enumerate(items):
                pos = f"tables[{i}]"
                require(isinstance(t, dict), pos, "须为表映射对象")
                require(isinstance(t.get("file"), str) and t["file"], pos, "缺 file")
                require(isinstance(t.get("columns"), dict), pos, "缺列映射 columns")
                require(t.get("decimal", ".") in (".", ","), pos, "小数符 decimal 须为 . 或 ,")
                extra = set(t) - META - {"columns", "encoding", "delimiter", "footnotes", "decimal"}
                require(not extra, f"tables[{i}]", f"未知配置 {sorted(extra)}")
                roles = set(t.get("columns", {})) - {"key", "metric", "value", "unit", "ref"}
                require(not roles, f"tables[{i}]", f"未知列角色 {sorted(roles)}")
            order = plan.get("code_precedence")
            if "code_precedence" in plan:
                require("rule_tables" in plan and isinstance(order, dict) and
                        set(order) == {"first", "evidence", "task_sha256"} and order["first"] == "text",
                        "code_precedence", "仅支持以独立规则表核实的文字码优先")
                quote = order["evidence"]
                require(isinstance(quote,str) and quote.strip() and task.count(quote) == 1
                        and order["task_sha256"] == sources.get("task.md") and not args.order,
                        "code_precedence", "优先级原句缺失、重复或工单已变，须逐项回到原文核准")
                check_precedence(task, quote)
                result["code_precedence"] = order
            if "rule_tables" in plan:
                plan["metrics"], refs = load_sheets(plan, read, args.input, order)
            schema = configure(plan)
            tables, ops, rules = compile_plan(plan)
            grid = Grid(plan,schema,rules,args.input,read) if schema else None
        except ValueError as e:
            raise ValueError(("原件转录" if args.bind else "dictionary.json")+f": {e}") from e

        pinned = set()
        result["verified_inputs"] = verify_sources(
            case, read, lambda name: load(name, manifest=True), args.input, pinned, args.absolute["inputs"])
        # An external transcription must account for every tabular attachment
        # on the original manifest. A digest by itself is not evidence of use.
        if args.dictionary or "reference_only" in plan:
            files={t["file"] for t in tables}|{s["file"] for s in plan.get("rule_tables",{}).values()}
            if grid and grid.file:files.add(grid.file)
            unused={n for n in result["verified_inputs"] if n.lower().endswith((".csv",".tsv"))}-files
            refs_only=plan.get("reference_only",{})
            require(isinstance(refs_only,dict) and set(refs_only)==unused and
                    all(isinstance(v,str) and v.strip() for v in refs_only.values()),"reference_only",
                    f"未归入数据表、规则或名册的附件 {sorted(unused)}。请核实是否漏读，确属旁证才逐件说明")
            if refs_only:result["reference_only"]=refs_only
        bindings = {}
        def record_binding(t):
            file = t["file"]
            pins = []
            if file in pinned:
                pins.append("manifest")
            if HASH_KEYS.intersection(t):
                pins.append("dictionary")
            bindings[file] = sorted(set(bindings.get(file, ())) | set(pins))
            if pins and file not in result["verified_inputs"]:
                result["verified_inputs"].append(file)

        def cells():
            for i, t in enumerate(tables):
                data = read(t["file"])
                verify_table(t, i, args.input, data)
                record_binding(t)
                yield from read_cells(t, i, data)

        if refs is not None:
            for tab in plan["rule_tables"].values():
                record_binding(tab)
        if grid and grid.file:
            record_binding(plan["expected_cells"])
        checked = errata.apply(cells(), plan, task, result["verified_inputs"], sources, read, rules)
        if args.bind:
            if args.inspect:
                proof.pop("physical_from_record_2")
                print(dump(dict(status="preview", review=proof)))
                return
            require(args.approve==proof["token"],"--approve","原件或映射已变或尚未核准，须按 --inspect 重读并核定工单、未用列和全部规则")
            result["transcription"]=proof
        rows = resolve(checked, ops, rules, refs, grid)
        result["sha256_checks"] = bindings
        q = write_outputs(folder, rows, rules, ops, grid)
        if args.bind:
            transcript.append_report(folder / FILES["report"],proof)
        if result.get("reference_only"):
            from audit import escape
            with (folder / FILES["report"]).open("a",encoding="utf-8") as f:
                f.write("\n## 核准后仅作旁证的表格\n")
                for name,why in result["reference_only"].items():
                    f.write("\n- "+escape(name)+"　"+escape(why)+"\n")
        if order:
            from audit import escape
            with (folder / FILES["report"]).open("a",encoding="utf-8") as f:
                f.write("\n## 码表判定顺序\n\n文字码优先，再按数值等价匹配。工单原句为「"
                        + escape(order["evidence"]) + "」。原句存在及摘要相符不代表语义核准无误。\n")
        extra_paths = {}
        if args.portable:
            summary, exceptions = portable.summarize(rows, q, folder / FILES["report"])
            result.update(result=summary, exceptions=exceptions, replay=portable.ENTRY)
            extra_paths["replay"] = portable.ENTRY
        # 只复用首次按合同验证过的绝对文件指针，重放期间不打开旧目录。
        for k, name in {**FILES, **extra_paths}.items():
            rule = spec.get(k, {})
            for kind in ("value", "const"):
                label = rule.get(kind)
                if not isinstance(label, str) or not Path(label).is_absolute():
                    continue
                recorded = args.absolute["outputs"]
                if label in recorded and recorded[label] == name and label.endswith("/"+name):
                    actual = str(args.output / name)
                    if label != actual:
                        result.setdefault("relocated", {})[k] = {"declared": label, "actual": actual}
                        rule[kind] = actual
                elif label in (str(args.output / name), str(args.output_label / name)):
                    recorded[label] = name
        hashes = {p: digest(folder / p) for p in FILES.values()}
        if args.portable:
            hashes.update(portable.package(folder, args, sources, result["code_sha256"], hashes))
        result.update(FILES)
        changes = "格式、换算或勘误" if q.get("corrections") else "格式或换算"
        result.update(status="complete", artifact_sha256=hashes,
                      checks=["clean_trace", "value_status", "group_decisions",
                              "usable_projection", "qc_balance"],
                      change_log=[
                          f"依据字典处理 {q['total']} 个来源值，{q['changed_records']} 条有{changes}变更。",
                          f"保留 {q['usable']} 个独立点，隔离 {q['isolated']} 条。"
                          f"详见 trace.jsonl 和 qc.json，未插补或反推个体。"],
                      uncertainty=[f"按当前字典共 {q['event_count']} 个事件，涉及 {q['affected_records']} 条记录。"
                                   "隔离原因不能证明原文有误，未替原作者裁定冲突。"])
        if q.get("corrections"):
            result["checks"].append("errata_scope")
            result["change_log"].append(f"按 {plan['errata']['file']} 逐句核对 {len(q['corrections'])} 格，原文与出处见追踪。")
            result["uncertainty"].append("仅核对声明的授权、原文和摘要，签发真实性须由人核验。")
        if grid:
            result["checks"].append("key_projection")
            if grid.file:
                result["checks"].append("expected_cells")
                sums=q["coverage"]["counts"]
                result["change_log"].append(f"按核准清单核对 {sums['total']} 个位置，未到 {sums['absent']} 项。清单外来源 {len(q['coverage']['outside_ids'])} 条。")
                if sums["absent"]==sums["total"]:
                    result["uncertainty"].append("未匹配任何清单项，须复核表头、字段对应和范围来源。")
                result["uncertainty"].append("覆盖度只相对于本次核准清单。未到项无观测，不估算其值。")
            else:
                result["uncertainty"].append("无完整清单，不能判定整项漏录。")
        unbound = [name for name, checks in bindings.items() if not checks]
        if unbound:
            result["uncertainty"].append("仅记录本次所读内容，无预期摘要可比对。须复核原件 " + dump(unbound))
        result["sources"] = list(sources)
        for k, name in {**FILES, **extra_paths}.items():
            rule = spec.get(k, {})
            path = rule.get("value",rule.get("const"))
            if path in (str(args.output / name), str(args.output_label / name)):
                result[k] = path
        result["checks"].append("output_contract")
        errors = validate(spec, result, folder, args.output_label, digest, extra_paths)
        if errors:
            raise ValueError("输出合同未满足，暂停交付可用表。"+" / ".join(errors))
    except Exception as exc:
        if folder is None:
            raise ValueError(str(exc)) from exc
        for key in (*FILES, "artifact_sha256", "checks", "result", "exceptions", "replay"):
            result.pop(key, None)
        result.update(status="blocked", issues=[f"{type(exc).__name__}: {exc}"],
                      change_log=["本次未发布清洗数据。"], uncertainty=["需核对工单、字典、来源及错误位置。"])
    result["sources"] = list(sources)
    # 转义 JSON 中的孤立代理码位，让错误回执本身仍可读。
    with (folder / MANIFEST).open("w", encoding="utf-8", errors="backslashreplace") as f:
        f.write(dump(result, pretty=True) + "\n")
    return result


def publish(stage, output, names):
    """先保护旧版成品和回执，再替换本轮文件。无关文件留在原处。"""
    existing = []
    for name in [MANIFEST, *FILES.values()]:
        path = output / name
        require(not path.is_symlink() and (not path.exists() or path.is_file()), name, "不安全的输出目标")
        if path.exists():
            existing.append(name)
    if set(existing) == set(names) and all(digest(output / f) == digest(stage / f) for f in names):
        return None
    if "replay" in names:
        require(not (output/"replay").exists() and not (output/"replay").is_symlink(),
                "replay", "为避免覆盖已有复算文件，请选新目录")
    archive = Path(tempfile.mkdtemp(prefix=".previous-", dir=output)) if existing else None
    moved, installed = [], []
    try:
        for name in existing:
            os.replace(output / name, archive / name)
            moved.append(name)
        for name in names:  # result.json 最后发布
            os.replace(stage / name, output / name)
            installed.append(name)
    except OSError:
        for name in reversed(installed):
            os.replace(output / name, stage / name)
        for name in reversed(moved):
            os.replace(archive / name, output / name)
        raise
    return archive.name if archive else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=Path("/input"))
    parser.add_argument("--output", type=Path, default=Path("/app/output"))
    parser.add_argument("--case", type=Path, help="显式指定合同文件")
    parser.add_argument("--order", type=Path, help="显式指定 UTF-8 工单")
    parser.add_argument("--dictionary", type=Path, help="显式指定转写后的映射")
    parser.add_argument("--source", action="append", default=[], help="补记输入根下的规则原件，可重复")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--verify", action="store_true", help="从源文件重算并逐文件比对，不写输出")
    mode.add_argument("--inspect", action="store_true", help="只读文件清单和候选表头")
    parser.add_argument("--encoding", default="utf-8-sig", help="仅供盘点的候选编码")
    parser.add_argument("--delimiter", help="仅供盘点的候选分隔符")
    parser.add_argument("--bind",nargs=9,metavar=("表","字典","复核页","键","指标","值","单位","页格","键处理"))
    parser.add_argument("--roster",nargs=2,metavar=("完整名册","位置列"))
    parser.add_argument("--approve",help="逐项核对预览后抄录 token，勿自动确认")
    parser.add_argument("--portable", action="store_true", help="交付汇总、异常索引和可脱包重跑的源码目录")
    parser.add_argument("--from-recipe", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    args.absolute = {"inputs": {}, "outputs": {}}
    if args.from_recipe:
        require(args.portable, "replay", "迁移仅用于独立复算")
        snapshot = json.loads((HERE/"recipe.json").read_text(encoding="utf-8"))
        args.absolute = snapshot["absolute"]
        for relative in args.absolute["inputs"].values():
            require(relative in snapshot["sources"], "replay", "未封存的输入指针")
    args.input = args.input.resolve()
    require(not args.output.is_symlink(), str(args.output), "输出目录不能是符号链接")
    args.output_label = args.output.absolute()
    args.output = args.output.resolve()
    if args.inspect:
        require(args.input.is_dir(), str(args.input), "找不到输入目录")
        if not args.bind:
            inspect(args)
            return 0
        require(not args.approve,"--inspect","盘点阶段不接受确认码")
        build(args,None)
        return 0
    require(not args.input.is_relative_to(args.output) and not args.output.is_relative_to(args.input),
            str(args.output), "输入输出目录不能重叠")
    if not args.verify:
        if args.portable:
            require(not args.output.exists() or not any(args.output.iterdir()), "--portable", "请用新的空输出目录")
        args.output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=None if args.verify else args.output) as temp:
        stage = Path(temp)
        result = build(args, stage)
        status = result["status"]
        names = ([] if status == "blocked" else list(FILES.values())) + [MANIFEST]
        if args.portable and status != "blocked":
            names.insert(-1, "replay")
        if args.verify:
            differing = []
            if "replay" in names:
                names.remove("replay")
                actual_root = args.output / "replay"
                expected = {p for p in result["artifact_sha256"] if p.startswith("replay/")}
                actual_names = {p.relative_to(args.output).as_posix() for p in actual_root.rglob("*") if p.is_file()}
                if actual_root.is_symlink() or expected != actual_names or any(p.is_symlink() for p in actual_root.rglob("*")):
                    differing.append("replay")
                names += sorted(expected)
            for name in names:
                actual = args.output / name
                if (actual.is_symlink() or not actual.is_file()
                        or digest(stage / name) != digest(actual)):
                    differing.append(name)
            print(dump(dict(status=status, different=differing, issues=result["issues"])))
            return 0 if status == "complete" and not differing else 2
        prior = publish(stage, args.output, names)
        print(dump(dict(status=status, result=str(args.output / MANIFEST),
                        previous=prior, issues=result["issues"])))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError) as err:
        print(dump(dict(status="blocked", issues=[str(err)])), file=sys.stderr)
        sys.exit(2)
