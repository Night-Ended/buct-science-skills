"""Run a declared plan in the installed environment and verify its envelope."""
from pathlib import Path
import json
import shutil
import subprocess
import sys
from contract import parse, digest, verify_delivery

S = Path(__file__).resolve().parent


def write(path,value):
    path.write_text(json.dumps(value,ensure_ascii=False,allow_nan=False,indent=2)+"\n",encoding="utf-8")


def run(plan_file, source, out):
    source, out, plan_file = map(lambda p:Path(p).resolve(), (source,out,plan_file))
    case = parse(source/"case.json")
    spec = case["output_contract"]
    allowed = {"case_id","status","result","sources","uncertainty","exceptions","change_log","group_table"}
    if set(spec)-allowed:
        raise ValueError("custom contract requires a separate packaging script")
    if source==out or source in out.parents or out in source.parents:
        raise ValueError("keep inputs and delivery separate")
    out.mkdir(parents=True,exist_ok=True)
    for k in ["plan.json","chain","execution.json","result.json","receipt.json"]:
        if (out/k).exists() or (out/k).is_symlink():
            raise ValueError("use a fresh output folder")
    def inventory():
        return [dict(path=str(p.relative_to(source)),sha256=digest(p))
                for p in sorted(source.rglob("*")) if p.is_file()]
    archived="archive" in parse(plan_file)
    if archived and (out/"replay").exists():
        raise ValueError("use a new directory")
    sources = inventory()
    shutil.copyfile(plan_file,out/"plan.json")
    chain = out/"chain"
    cmd = [sys.executable,"-B",str(S/"pipeline.py"),str(out/"plan.json"),str(source),str(chain)]
    proc = subprocess.run(cmd,capture_output=True,text=True)
    write(out/"execution.json",dict(command=cmd,exit=proc.returncode,stdout=proc.stdout,stderr=proc.stderr))
    if not (chain/"stages.jsonl").is_file():
        raise ValueError("no stage was recorded, inspect execution.json")
    logs = [json.loads(s) for s in (chain/"stages.jsonl").read_text().splitlines()]
    files = {str(p.relative_to(out)):digest(p) for p in sorted(chain.rglob("*"))
             if p.is_file() and not p.relative_to(chain).parts[0].startswith("pending-")}
    result = dict(artifacts=files)
    if (chain/"analysis/stats.json").is_file():
        result["estimates"]=parse(chain/"analysis/stats.json")
    if (chain/"analysis/extras.json").is_file():
        result["extras"]=parse(chain/"analysis/extras.json")
    issues = [logs[-1].get("reason", "analysis failed")] if proc.returncode else []
    limits = ["Means exclude declared missing codes. Sample SD requires two observations."]
    if "inference" in result.get("extras",{}):
        test = result["extras"]["inference"]
        if test["status"]!="estimated":
            limits.append(test["reason"])
            issues.append("Welch contrast not estimated. "+test["reason"])
    if sources!=inventory():
        raise ValueError("input changed before packaging")
    obj = dict(case_id=case["case_id"],sources=sources,result=result,
               change_log=[dict(stage=x["name"],status=x["status"]) for x in logs],
               status="partial" if issues else "complete",exceptions=issues,uncertainty=limits)
    if "group_table" in spec:
        obj["group_table"]=result.get("estimates",[])
    if archived:
        replay=out/"replay";replay.mkdir()
        for module in ("deliver","pipeline","reconcile","contract","chain","source","options"):
            shutil.copyfile(S/(module+".py"),replay/(module+".py"))
        result["replay"]=dict(command="python3 -B replay/deliver.py plan.json",
                environment="fresh /app/output, /input; Python 3.11 Matplotlib Pillow NumPy Noto Sans CJK",
                sha256={str(p.relative_to(out)):digest(p)for p in sorted(replay.iterdir())})
        if (chain/"ingest/reconciliation.json").is_file():
            result["reconciliation"]="chain/ingest/reconciliation.json"
    verify_delivery(source,out,obj)
    write(out/"result.json",obj)
    receipt = dict(result_sha256=digest(out/"result.json"),plan_sha256=digest(out/"plan.json"),
                   execution_sha256=digest(out/"execution.json"),entry_sha256=digest(Path(__file__)))
    write(out/"receipt.json",receipt)
    if (source,out)==(Path("/input"),Path("/app/output")):
        subprocess.run([sys.executable,"-B",str(S/"contract.py"),"check"],check=True)
    return 2 if issues else 0


if __name__=="__main__":
    if len(sys.argv)!=2:
        sys.exit("Usage: python deliver.py /app/work/plan.json")
    sys.exit(run(sys.argv[1],"/input","/app/output"))
