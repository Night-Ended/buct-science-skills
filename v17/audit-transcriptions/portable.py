"""可读的重放目录。只复制已加载的程序和明确指定的规则转写，不复制输入表和工作区。"""
import argparse
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ENTRY = "replay/portable.py"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def need(condition, reason):
    if not condition:
        raise ValueError(reason)


def summarize(rows, q, report):
    from audit import dump, escape
    groups = {}
    for row in rows:
        if row["decision"] == "conflict":
            groups.setdefault(row["group"], []).append(row)
    stats = {}
    notes = ["", "## 缺失比例与优先复核的键", "",
             "分母是该指标全部来源值，包含重复项。分子只计字典中明确的缺失码。"
             "没有转录记录时比例未定义。其他异常不计作缺失。", "",
             "|指标|缺失码命中|来源值|比例|可用点|", "|---|---:|---:|---:|---:|"]
    for m, a in q["by_metric"].items():
        n = a["total"]
        lost = sum(a["missing_categories"].values())
        need(0 <= lost <= n and lost == a["event_counts"].get("missing_code", 0), "缺测计数不符")
        rate = format(Decimal(100*lost) / n, ".2f") if n else None
        stats[m] = dict(total=n, usable=a["usable"], missing=lost, missing_percent=rate)
        notes.append(f'|{escape(m)}|{lost}|{n}|{rate+"%" if n else "未定义"}|{a["usable"]}|')
    need(len(groups) == q["conflict_groups"], "冲突组数不符")
    notes += ["", f"有 {len(groups)} 个键整组待核，不能据录入先后裁定。"
              "以下最多列出前 20 组。全量见 trace.jsonl 的 decision=conflict，按 group 归组。", ""]
    for g, members in list(groups.items())[:20]:
        first = members[0]
        lines = "、".join(escape(f'{r["file"]}#{r["record"]}') for r in members[:10])
        more = f" 等 {len(members)} 条" if len(members) > 10 else ""
        notes.append(f'- 组 {g}，{escape(first["metric"])}，键 {escape(dump(first["key"]))}，{lines}{more}。')
    notes += ["", "## 从原始附件重放", "",
              "核对本批 result.json 中的文件摘要和 replay 的源码。保留原件和完整 replay 目录，"
              "使用同版本 Python 3.11+ 标准库和新的空输出目录。", "",
              "~~~sh", "python3 -I -B replay/portable.py --input /input --output /app/work/rebuilt", "~~~", "",
              "引导程序核对输入、代码、选项及字典，重新计算并比对五项正文产物。"
              "这能检出与记录不一致的文件，不能证明原始授权、解释或规则必然正确。"]
    with report.open("a", encoding="utf-8") as fp:
        fp.write("\n".join(notes) + "\n")
    summary = dict(total=q["total"], usable=q["usable"], isolated=q["isolated"],
                   by_metric=stats, conflict_groups=len(groups))
    return summary, [dict(event=k, count=n, sample_ids=q["event_examples"][k],
                          trace="trace.jsonl") for k, n in q["event_counts"].items()]


def package(folder, args, sources, programs, primary):
    from audit import dump
    need(args.case is None and args.order is None, "重放要求原始 case.json 和 task.md 均在输入根目录")
    dest = folder / "replay"
    dest.mkdir()
    recipe = dict(sources={}, files={}, primary=primary, dictionary=None, sources_extra=args.source,
                  absolute=args.absolute,
                  bind=args.bind, roster=args.roster, approve=args.approve)
    for name, expected in programs.items():
        raw = (HERE / name).read_bytes()
        need(hashlib.sha256(raw).hexdigest() == expected, f"程序已变动 {name}")
        (dest / name).write_bytes(raw)
        recipe["files"][name] = expected
    external = None
    if args.dictionary is not None:
        name = args.dictionary.name
        need(not args.bind and name.endswith(".json") and not name.startswith("@"), "复跑仅接受核准的 JSON 映射，不能与 --bind 并用")
        external = "@dictionary.json/" + name
        need(external in sources and digest(args.dictionary) == sources[external], "工作区字典与读取时不一致")
        target = dest / "mapping" / name
        target.parent.mkdir()
        target.write_bytes(args.dictionary.read_bytes())
        need(digest(target) == sources[external], "转写复制不一致")
        recipe["dictionary"] = "mapping/" + name
        recipe["files"]["mapping/" + name] = sources[external]
    recipe["sources"] = {k:v for k,v in sources.items() if k != external}
    for name, expected in recipe["sources"].items():
        need(digest(args.input/name) == expected, f"原件已变动 {name}")
    (dest / "recipe.json").write_text(dump(recipe, pretty=True)+"\n", encoding="utf-8")
    return {f"replay/{s}":digest(dest/s) for s in [*recipe["files"], "recipe.json"]}


def checked(root, name):
    p = root / name
    need(not Path(name).is_absolute() and p.resolve() == p and root in p.parents
         and ".." not in Path(name).parts and p.is_file(), f"路径越界、缺件或链接 {name}")
    return p


def main():
    ap = argparse.ArgumentParser(description="从原始表复核本批清洗结果")
    ap.add_argument("--input", type=Path, required=True)
    ap.add_argument("--output", type=Path, required=True)
    args = ap.parse_args()
    src = args.input.resolve()
    out = args.output.resolve()
    need(src.is_dir() and not out.is_relative_to(src) and not src.is_relative_to(out)
         and not out.is_relative_to(HERE) and not HERE.is_relative_to(out), "请分开输入、输出和复跑目录")
    need(not args.output.is_symlink() and (not out.exists() or (out.is_dir() and not any(out.iterdir()))),
         "仅允许新的空目录")
    r = json.loads(checked(HERE,"recipe.json").read_text(encoding="utf-8"))
    for folder, files in [(src, r["sources"]), (HERE, r["files"])]:
        for name, expected in files.items():
            need(digest(checked(folder,name)) == expected, f"文件已变化 {name}")
    need(set(r["primary"]) == {"clean.csv","usable.csv","trace.jsonl","report.md","qc.json"}, "清单不完整")
    need({p.name for p in HERE.glob("*.py")} == {k for k in r["files"] if k.endswith(".py")}
         and "run.py" in r["files"], "复跑程序清单不符")
    cmd = [sys.executable, "-E", "-s", "-B", str(checked(HERE,"run.py")),
           "--input",str(src),"--output",str(out),"--portable","--from-recipe"]
    if r["dictionary"]:
        need(r["dictionary"] in r["files"],"缺字典记录")
        cmd += ["--dictionary", str(checked(HERE,r["dictionary"]))]
    if r["bind"]:
        cmd += ["--bind", *r["bind"], "--approve",r["approve"]]
        if r["roster"]:
            cmd += ["--roster", *r["roster"]]
    for s in r["sources_extra"]:
        cmd.append("--source="+s)
    subprocess.run(cmd, check=True)
    result = json.loads(checked(out,"result.json").read_text(encoding="utf-8"))
    need(result["status"] == "complete", "复算未完成，请检查本次 result.json")
    for name, expected in r["primary"].items():
        need(digest(checked(out,name)) == expected, f"重放差异 {name}")
    print("核对完成，五份正文逐文件一致。")


if __name__ == "__main__":
    main()
