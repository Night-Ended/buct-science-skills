"""Render from an operator-reviewed map. Replay from untouched originals and this folder."""
import argparse
import csv
import io
import os
import re
import shutil
import sys
import tempfile
from datetime import datetime
from decimal import Decimal
from importlib.metadata import version
from pathlib import Path
from contract import parse,digest
from rawtable import check,label,snapshot,confirm,extract
from run import dump

HERE = Path(__file__).resolve().parent
STANDARD = dict(qa="qa.json",script="redraw/make.py",mapping="redraw/map.json",
                provenance="original.json",caption="caption.txt")


def verify_fields(obj,required,extra=()):
    absent = set(required)-obj.keys()
    unseen = obj.keys()-set(required)-set(extra)
    check(not absent and not unseen, f"check required fields {sorted(absent)} and extras {sorted(unseen)}")


def numeric(values):
    from intervals import measurement
    projections = {}
    for ident,value in values:
        try:
            coord = measurement(value)
            exact = Decimal(str(value))
        except (ValueError,ArithmeticError) as exc:
            raise ValueError(f"{ident}: invalid reading {value!r}") from exc
        check(projections.setdefault(coord,exact)==exact, f"{ident}: different values share a float")


def categories(src,d,m,plan):
    from intervals import plot
    from proof import reread, index_marks
    verify_fields(m["columns"], ["group","value"], ["unit","period"])
    verify_fields(plan,["unit","label","xlabel","order","dispersion","width_mm","max_height_mm","spacing","missing"],
                  ["zero","period_rule"])
    unit,x,y = (label(plan[k]) for k in ["unit","xlabel","label"])
    err = plan["dispersion"]
    strict = plan["spacing"]=="separated"
    check(err in ("sd","se") and (strict and err=="sd" or plan["spacing"]=="report-overlap"),
          "separated requires SD, or confirm overlap policy")
    check(type(plan.get("zero",False)) is bool and 76.2<=plan["max_height_mm"]<=508,"height/zero")
    info = extract(src,m,{"id":m["id"],**m["columns"]})
    rows = []
    periods = {}
    rule = plan.get("period_rule")
    if "period" in m["columns"]:
        check(rule == "label" or (type(rule) is list and len(rule)==2 and
              all(type(v) is int for v in rule) and 1<=rule[0]<=rule[1]<=9999),
              "核实期次。plan.period_rule 填起止公历年整数对，或仅在没有范围约束且按原标签计数时填 label。")
    else:
        check("period_rule" not in plan, "先核准 columns.period，再设置 period_rule。")
    if "period" in m["columns"]:
        check(err=="sd","within-group repeated measurements require descriptive SD")
    for rec in info["rows"]:
        t = rec["raw"]
        check(t.get("unit",unit)==unit, f"{rec['location']} {m['columns'].get('unit')}: {t.get('unit')!r} != {unit!r}. "
              "核准源单位及记录后从原表重画，勿自动换算。")
        if "period" in t:
            value = t["period"]
            missing = any(type(value)==type(v) and value==v for v in plan["missing"])
            try:
                check(type(value) in (int,str) and not missing and label(str(value)), "missing or invalid period")
            except ValueError as exc:
                raise ValueError(f"{m['source']} {rec['location']} {m['columns']['period']}={value!r} "
                                 "期次无效或缺测，请核对原始登记、期次和缺测码后重新生成。") from exc
            if rule != "label":
                check(re.fullmatch(r"[0-9]{4}",str(value)) and rule[0]<=int(value)<=rule[1],
                      f"{m['source']} {rec['location']} {m['columns']['period']}={value!r} "
                      f"需为 {rule[0]} 至 {rule[1]} 内四位公历年。核对原始登记与字典后重画，勿推算或截断年份。")
            key = (str(t["group"]),str(value))
            check(key not in periods, f"{m['source']} {m['columns']['period']} {key} 重复，"
                  f"{periods.get(key)} 和 {rec['location']}。核对分组与期次的唯一性后重画，保留原始记录。")
            periods[key] = rec["location"]
        rows.append(dict(id=str(t["id"]),record=rec["record"],group=str(t["group"]),
                         value=t["value"],unit=unit))
    numeric((r["id"],r["value"]) for r in rows)
    fig = d/"fig"
    def paint(folder,**opts):
        return plot(rows,"group","value",plan["order"],y+" ("+unit+")",folder,xlabel=x,
                    error=err,width_mm=plan["width_mm"],include_zero=plan.get("zero",False),**opts)
    if strict:
        table = paint(fig,countable_height_mm=plan["max_height_mm"])
    else:
        table = paint(fig,improve=True)
        geometry = parse(fig/"checked.json")
        height = parse(fig/"layout.json")["size_pt"][1]
        limit = plan["max_height_mm"]*72/25.4
        if height>limit+.001 or (geometry["overlap_pairs"] and height+1<limit):
            with tempfile.TemporaryDirectory(dir=d) as temp:
                trial = Path(temp)/"alternate"
                paint(trial,improve=True,full_height_mm=plan["max_height_mm"])
                alt = parse(trial/"checked.json")
                if height>limit+.001 or (alt["near_pairs"]<=geometry["near_pairs"] and
                                          alt["overlap_pairs"]<geometry["overlap_pairs"]):
                    fig.rename(Path(temp)/"initial")
                    trial.rename(fig)
    opts = dict(plan,dpi=300,diameter_pt=3.4,gap_pt=2)
    quality = reread(fig,rows,opts,strict=strict)
    index_marks(fig,rows,opts)
    brief = "，".join(f"{g}（n={n}）均值 {avg:.6g}" for g,n,avg,_,_ in table)
    interpretation = "样本标准差，表示样本离散程度" if err=="sd" else "均值标准误，按样本标准差除以有效数的平方根计算"
    text = ((fig/"caption.txt").read_text()+
            f"\n分类横轴不表示连续进程。{brief}，单位为{unit}。误差线为均值上下各一倍{interpretation}。"
            "未删值，单例不估计误差。不能据区间的重叠判断显著性。\n")
    singleton = [str(g) for g,n,avg,lo,hi in table if n==1]
    flat = [str(g) for g,n,avg,lo,hi in table if n>1 and
            len({Decimal(str(r["value"])) for r in rows if r["group"]==str(g)})==1]
    if singleton:
        text += "、".join(singleton)+" 组仅一次观测，离散度不可估。\n"
    if flat:
        text += "、".join(flat)+" 组内有多次观测且读数完全相同，样本标准差为零，区间两端相等。\n"
    if periods:
        quality["period_rule"] = rule
        if rule != "label":
            text += f"核准年份范围为 {rule[0]} 至 {rule[1]} 年。未登记年份不补值。"
        text += f"分组内按 {m['columns']['period']} 逐期计数，n 为实测期数。各期为组内重复观测，仅描述观测期内分布，不假设各期独立。\n"
    quality["geometry"] = parse(fig/"checked.json")
    out = dict(figure="fig/figure.png",print_file="fig/figure.pdf",vector="fig/figure.svg",
               trace="fig/marks.csv",statistics="fig/statistics.csv")
    return info,text,quality,out


def trend(src,d,m,p):
    from run import calendar,trace,render
    verify_fields(m["columns"],[],["unit"])
    verify_fields(p,["time","grain","start","end","series","unit","ylabel","missing","width_mm","height_mm"],
                  ["date_format"])
    check(isinstance(p["series"],list) and len(set(p["series"]))==len(p["series"]), "unique series")
    check(p.get("date_format","iso") in ("iso","YYYYMMDD"),"use ISO or explicitly approved YYYYMMDD")
    check(76.2<=p["width_mm"]<=508 and 60<=p["height_mm"]<=508, "page dimensions")
    roles = dict(id=m["id"],time=p["time"],**m["columns"])
    for j,s in enumerate(p["series"]):
        roles[f"v{j}"] = label(s)
    info = extract(src,m,roles)
    missing_cells = set()
    with io.StringIO(newline="") as buf:
        wr = csv.writer(buf,lineterminator="\n")
        wr.writerow([m["id"],p["time"],*p["series"],"__unit"])
        for rec in info["rows"]:
            r = rec["raw"]
            date = str(r["time"])
            if p.get("date_format")=="YYYYMMDD":
                check(re.fullmatch(r"[0-9]{8}", date),f"{rec['location']} invalid date {date!r}")
                date = datetime.strptime(date,"%Y%m%d").date().isoformat()
            for j,field in enumerate(p["series"]):
                value = r[f"v{j}"]
                if any(type(value) is type(code) and value==code for code in p["missing"]):
                    missing_cells.add((rec["record"]+1,field))
                else:
                    check(value is not None,f"{m['source']} {rec['location']} {field}: NULL 未获缺测授权，请核准字典")
            check(all((v is None and k.startswith("v")) or
                      (type(v) in (str,int,float) and not re.search(r"[\r\n]",str(v))) for k,v in r.items()),
                  f"{rec['location']} NULL or multiline field requires explicit handling")
            wr.writerow([r["id"],date,*[r[f"v{j}"] for j in range(len(p["series"]))],
                         r.get("unit",p["unit"])])
        data = buf.getvalue()
    cfg = dict(p, layout="wide", id=m["id"], units="__unit", dpi=300, cap_height=True, mapped_table=True)
    issues = []
    dates, rows = calendar(cfg,data,issues,missing_cells=missing_cells)
    if issues:
        def raw_line(hit):
            n = int(hit[1] or hit[2])-2
            if not 0<=n<len(info["rows"]):
                return hit[0]
            rec = info["rows"][n]
            where = "首条 " if hit[2] else m["source"]+" "
            return where+str(rec["location"])+" "+str(rec["raw"])
        raise ValueError(re.sub(r"data\.csv:(\d+)|首行 (\d+)",raw_line," / ".join(issues[:12]))+"。请对照原始登记和采样计划，确认时间、编号与读数一致后再画，勿擅自合并或丢弃。")
    trace(d,rows)
    render(d,cfg,dates,rows,(src/m["dictionary"]).read_text(encoding="utf-8-sig"))
    qa = parse(d/"qa.json")
    qa["missing_cells"] = [dict(record=n-1,field=field) for n,field in sorted(missing_cells)]
    qa["source_line"] = "trace.csv source_line minus one is record in original.json. Use location for the original row."
    stats = []
    text = (d/"caption.txt").read_text()
    for s in p["series"]:
        obs = [r for r in rows if r["series"]==s and r["status"]=="observed"]
        check(obs, s+" has no observations")
        first,last = obs[0],obs[-1]
        links = sum(b["offset"]-a["offset"]==1 for a,b in zip(obs,obs[1:]))
        text += f"{s} 首个实测 {first['time']} 为 {first['value']} {p['unit']}，末个实测 {last['time']} 为 {last['value']} {p['unit']}，共 {links} 段相邻连接。\n"
        stats.append(dict(series=s,points=len(obs),links=links,first=first,last=last))
    text += "首末值仅描述已测部分，不能代表期间单调变化。追踪表 source_line 减一对应 original.json 中的 record。\n"
    dump(d/"connections.json",stats)
    return info,text,qa,dict(figure="plot.png",print_file="plot.pdf",vector="plot.svg",
                             trace="trace.csv",statistics="connections.json")


def produce(src,d,c,m,hashes):
    verify_fields(m,["kind","source","dictionary","id","columns","plan"],["table","sheet","row_ref","task_sha256","dictionary_sha256","case_id"])
    check(m.get("case_id")==c.get("case_id") and type(m.get("case_id"))==type(c.get("case_id")),
          "check case_id before using this map")
    check(hashes.get(m["dictionary"]) and m.get("dictionary_sha256")==hashes[m["dictionary"]],
          "dictionary changed; verify units, types, roles and missing values again")
    check(hashes.get("task.md") and m.get("task_sha256")==hashes["task.md"],
          "task.md and reviewed mapping do not match. 重新读任务和字段字典，逐项核实图型、组序、尺度与单位后另建映射。")
    confirm(src,c,m,hashes)
    for name in ("task.md",m["dictionary"]):
        check((src/name).read_text(encoding="utf-8-sig").strip(), "empty "+name)
    check("missing" in m["plan"], "check and declare missing codes, [] if absent")
    check(m["kind"] in ("category","calendar","scatter","composition","association"),"select a supported chart family")
    if m["kind"] in ("composition","association"):
        from layers import render
        worker = render
    elif m["kind"]=="scatter":
        from points import scatter
        worker = scatter
    else:
        worker = trend if m["kind"]=="calendar" else categories
    info,caption,qa,files = worker(src,d,m,m["plan"])
    if m["kind"]=="category":
        caption += "原始点如有重合，以标记表和样本数为准。\n" if qa["geometry"]["overlap_pairs"] else ""
    dump(d/"original.json",info)
    (d/"caption.txt").write_text(caption+f"数据取自 {m['source']}，字段依据 {m['dictionary']}。\n")
    kit = d/"redraw"
    kit.mkdir()
    needed = {"association":{"layers.py","relations.py","source.py","pdftext.py"},
              "composition":{"layers.py","pdftext.py"},
              "category":{"intervals.py","pdftext.py","proof.py","rowpack.py"},
              "calendar":set(),"scatter":{"points.py","relations.py","source.py","pdftext.py"}}
    for name in sorted({"make.py","rawtable.py","contract.py","run.py"} | needed[m["kind"]]):
        shutil.copyfile(HERE/name,kit/name)
    dump(kit/"map.json",m)
    dump(kit/"lock.json",dict(originals=hashes,map=digest(kit/"map.json")))
    packages = ["matplotlib","numpy","scipy","fonttools","Pillow","PyMuPDF"]
    if "sheet" in m:
        packages.append("openpyxl")
    qa.update(python=sys.version.split()[0],packages={p:version(p) for p in packages},
              files={str(f.relative_to(d)):digest(f) for f in sorted(d.rglob("*"))
                     if f.is_file() and f.name!="qa.json"},
              replay="python3 -B redraw/make.py --input /input --out /app/output",
              inspection="核对原工单、单位、缺测含义、字号、图注和最终纸面。")
    dump(d/"qa.json",qa)
    out = dict(case_id=c["case_id"],status="complete",sources=hashes,**STANDARD,**files,
               change_log=["从原件按留存字段映射逐条读取。original.json 记录原始类型、源位置和字段。",
                           "按图注所述的统计口径或周期绘制。未插补或合并同值观测。"],
               uncertainty=["字段、图型和缺测规则须对照原始任务核准。读数不足以证明因果关系。"])
    check(set(c["output_contract"])<=out.keys(),"unsupported result field")
    check(snapshot(src)==hashes,"source changed while rendering")
    dump(d/"result.json",out)


def main():
    os.environ["SOURCE_DATE_EPOCH"]="946684800"
    cmd = argparse.ArgumentParser(description=__doc__)
    cmd.add_argument("--input",type=Path,default=Path("/input"))
    cmd.add_argument("--out",type=Path,default=Path("/app/output"))
    cmd.add_argument("--map",type=Path)
    args = cmd.parse_args()
    src,dest = args.input.resolve(),args.out.resolve()
    check(src!=dest and src not in dest.parents and dest not in src.parents,"separate source and destination")
    dest.mkdir(exist_ok=True,parents=True)
    check(not any(dest.iterdir()),"use empty output")
    c,hashes = {},{}
    try:
        hashes = snapshot(src)
        c = parse(src/"case.json")
        lock = HERE/"lock.json"
        if lock.exists():
            check(args.map is None,"replay uses the saved map")
            args.map = HERE/"map.json"
            check(parse(lock)==dict(originals=hashes,map=digest(args.map)),
                  "data, dictionary, task, contract or mapping changed; review before reuse")
        check(args.map is not None, "review task and supply --map")
        m = parse(args.map)
        with tempfile.TemporaryDirectory(dir=dest) as folder:
            d = Path(folder)
            produce(src,d,c,m,hashes)
            for f in sorted(d.iterdir(),key=lambda p:p.name=="result.json"):
                f.replace(dest/f.name)
    except Exception as exc:
        case = c if type(c) is dict else {}
        out = dict(case_id=case.get("case_id"),status="blocked",sources=hashes,change_log=[],
                   uncertainty=["No verified figure."],issues=[f"{type(exc).__name__}: {exc}"])
        if type(case.get("output_contract")) in (list,dict):
            for k in case["output_contract"]:
                if type(k) is str:
                    out.setdefault(k,None)
        dump(dest/"result.json",out)
        return 2
    return 0


if __name__=="__main__":
    sys.exit(main())
