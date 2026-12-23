"""Strict single-column comparison. Invoke only after checking the work order."""
import argparse
import csv
import json
import shutil
import sys
import tempfile
from importlib.metadata import version
from pathlib import Path
from collections import defaultdict
from decimal import Decimal
from contract import parse, digest
from intervals import plot, measurement, category_kind
from proof import reread


def write(path, data):
    with path.open("x", encoding="utf8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False, allow_nan=False)
        f.write("\n")


def label(t):
    if not isinstance(t, str) or category_kind(t) is not str:
        raise ValueError("expected a nonempty label with no edge whitespace")
    return t


def prepare(data, plan, out):
    fixed = dict(scale="linear", dispersion="sd", diameter_pt=3.4, gap_pt=2, dpi=300)
    if not isinstance(plan, dict) or any(plan.get(k) != v for k, v in fixed.items()):
        raise ValueError("review scale, error bars, circle diameter, gap and resolution")
    extra = plan.keys() - fixed.keys() - {"label", "unit", "order", "width_mm",
                                          "max_height_mm", "columns", "xlabel"}
    if extra:
        raise ValueError("unrecognized settings " + str(sorted(extra)))
    label(plan["label"])
    label(plan["unit"])
    label(plan.get("xlabel", "组别"))
    for dim in ("width_mm", "max_height_mm"):
        if type(plan[dim]) not in (float, int) or not 0 < plan[dim] <= 508:
            raise ValueError("review page dimensions")
    roles = ("id", "group", "value", "unit")
    names = plan.get("columns", {n: n for n in roles})
    if not isinstance(names, dict) or names.keys() != set(roles) or len(set(map(label,names.values()))) != 4:
        raise ValueError("need four distinct column names")
    seen, values = defaultdict(list), {}
    rows, problems = [], []
    with data.open(encoding="utf-8-sig", newline="") as f:
        rd = csv.reader(f, strict=True)
        header = next(rd, [])
        if len(header) != len(set(header)) or not set(names.values()) <= set(header):
            raise ValueError("missing or duplicate column")
        for i, source in enumerate(rd, 1):
            row = dict(record=i, end_line=rd.line_num, errors=[])
            rows.append(row)
            if len(source) != len(header):
                row["errors"].append("wrong field count")
                continue
            raw = dict(zip(header,source))
            row.update({k: raw[names[k]] for k in roles})
            for k in ("id", "group"):
                try:
                    label(row[k])
                except ValueError:
                    row["errors"].append("invalid "+k)
            seen[row["id"]].append(row)
            if row["unit"] != plan["unit"]:
                row["errors"].append("unit mismatch")
            try:
                v = measurement(row["value"])
                d = Decimal(row["value"].strip())
                if values.setdefault(v,d) != d:
                    row["errors"].append("different readings collapse in float")
            except ValueError as e:
                row["errors"].append(str(e))
    for copies in seen.values():
        if len(copies) > 1:
            for item in copies:
                item["errors"].append("duplicate id")
    order = plan["order"]
    if (not isinstance(order,list) or not order or not all(isinstance(s,str) for s in order)
            or len(set(order)) != len(order) or set(order) != {r.get("group") for r in rows}):
        problems.append("group order does not match all groups exactly once")
    for item in rows:
        if item["errors"]:
            problems.append(f"record {item['record']} " + ", ".join(item["errors"]))
    write(out/"records.json", rows)
    if problems:
        raise ValueError(" | ".join(problems[:8]) + " (see records.json)")
    return rows


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("data", type=Path)
    p.add_argument("plan", type=Path)
    p.add_argument("--case", type=Path, default=Path("/input/case.json"))
    p.add_argument("--out", type=Path, default=Path("/app/output"))
    p.add_argument("--manifest",type=Path,help="verify input snapshots and zero option on replay")
    p.add_argument("--zero", action="store_true", help="explicit zero reference")
    a = p.parse_args()
    out = a.out
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        raise FileExistsError("use a new empty output directory")
    case = parse(a.case)
    record = dict(case_id=case["case_id"], status="partial", uncertainty=[],
                  change_records=[], sources=[], artifacts={})
    source = out/"replay"
    source.mkdir()
    for filename in ("draw.py","contract.py","intervals.py","rowpack.py","pdftext.py","proof.py"):
        shutil.copyfile(Path(__file__).with_name(filename),source/filename)
    for path,name in ((a.data,"data.csv"),(a.plan,"plan.json"),(a.case,"case.json")):
        shutil.copyfile(path,source/name)
        record["sources"].append(dict(file=path.name, snapshot="replay/"+name,sha256=digest(path)))
    record["versions"] = {n:version(n) for n in ("numpy","scipy","matplotlib","pillow","fonttools","PyMuPDF")}
    record["versions"]["python"] = sys.version.split()[0]
    manifest = {"digests":[entry["sha256"] for entry in record["sources"]],"zero":a.zero}
    write(source/"manifest.json", manifest)
    cmd = "python -B draw.py data.csv plan.json --case case.json --manifest manifest.json --out ../new" + (" --zero" if a.zero else "")
    (source/"README.txt").write_text("Run in this folder with a fresh destination.\n"+cmd+"\n",encoding="utf8")
    try:
        if a.manifest and parse(a.manifest)!=manifest:
            raise ValueError("snapshot mismatch or changed zero option")
        spec = case.get("output_contract")
        if not spec or not isinstance(spec, (list,dict)) or any(not isinstance(k,str) for k in spec):
            raise ValueError("adapt to the actual output schema")
        for item in case.get("input_files",[]) or []:
            if isinstance(item,dict) and item.get("sha256") and isinstance(item.get("path"),str):
                for filename in (a.data, a.plan):
                    if (a.case.parent/item["path"]).resolve()==filename.resolve() and digest(filename)!=item["sha256"]:
                        raise ValueError("declared source hash does not match")
        plan = parse(a.plan)
        rows = prepare(a.data, plan, out)
        record["change_records"].append(dict(step="validation",input_count=len(rows),
                                              excluded=0,index="records.json",unit=plan["unit"]))
        with tempfile.TemporaryDirectory() as tmp:
            temp = Path(tmp)/"fig"
            try:
                plot(rows, "group", "value", plan["order"], plan["label"]+" ("+plan["unit"]+")",
                     temp, xlabel=plan.get("xlabel","组别"), error="sd", width_mm=plan["width_mm"],
                     include_zero=a.zero, countable_height_mm=plan["max_height_mm"])
                checks = reread(temp, rows, plan)
                from proof import index_marks
                index_marks(temp, rows, plan)
            except Exception:
                if (temp/"limit.json").is_file():
                    limit = parse(temp/"limit.json")
                    limit["rows"] = "records.json"
                    limit["next"] = "核对原表和排版要求，调整版心等改动须事先确认。"
                    for group in limit["beyond_page"]:
                        group["ids"] = [rows[j-1]["id"] for j in group["records"]]
                    write(out/"limit.json", limit)
                    record["limit"] = "limit.json"
                raise
            write(temp/"readback.json", checks)
            shutil.copytree(temp,out/"fig")
        record["artifacts"] = {x.name:"fig/"+x.name for x in sorted((out/"fig").iterdir())}
        record["change_records"].append(dict(step="linear y, categorical x, horizontal packing",
                                              include_zero=a.zero,plot="fig/layout.json",check="fig/readback.json"))
        record["uncertainty"].append("描述统计。n 为记录数，不推定独立性。SVG 依赖阅读端字体，投稿前按栏宽核对字形。")
        record["uncertainty"].extend(parse(out/"fig/checked.json")["short"])
        if "change_log" in spec:
            record["change_log"] = record["change_records"]
        if "result" in spec:
            record["result"] = dict(files=record["artifacts"], counts=checks["counts"],
                                    summaries="fig/statistics.csv",point_index="fig/marks.csv")
        if not isinstance(spec,list) or set(spec)-record.keys():
            for k in spec:
                record.setdefault(k,None)
            raise ValueError("map and verify the complete task-specific contract before delivery")
        record["status"] = "complete"
    except (ValueError, KeyError, TypeError, RuntimeError, csv.Error, OSError, ArithmeticError, Warning) as ex:
        record["error"] = f"{type(ex).__name__} {ex}"
        record["uncertainty"].append(record["error"])
    if isinstance(case.get("output_contract"),(list,dict)):
        for field in case["output_contract"]:
            if isinstance(field,str):
                record.setdefault(field,None)
    if "change_log" in record:
        record["change_log"] = record["change_records"]
    if record.get("result","") is None and "error" in record:
        record["result"] = dict(reason=record["error"],details=record.get("limit"))
    write(out/"result.json",record)
    print(record["status"],record.get("error",""))
    return 0 if record["status"] == "complete" else 2


if __name__ == "__main__":
    sys.exit(main())
