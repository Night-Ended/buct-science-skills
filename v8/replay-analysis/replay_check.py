"""Offline demonstration. No contest data, tools or working outputs required."""
import csv
import sqlite3
import tempfile
from pathlib import Path
from contextlib import closing
from math import sqrt
from contract import parse, verify_delivery
from deliver import run, write


def require(test, why):
    if not test:
        raise ValueError(why)


def replay(root):
    root = root.resolve()
    src = root/"source"
    src.mkdir()
    write(src/"case.json", dict(case_id="calibration", output_contract=["case_id","status",
          "result","change_log","sources","exceptions","uncertainty"]))
    spec = dict(basis="one reading per sample", unit="mg", source="generated calibration series")
    plan = dict(basis=spec["basis"], unit="mg", metric="Mass", missing=[None],
                fact=dict(file="readings.db", columns=dict(id="sid", key="lot", value="mass"),
                          sql="SELECT sid, lot, mass FROM readings ORDER BY sid", **spec),
                lookup=dict(file="key.csv", columns=dict(key="lot", group="batch"), **spec))
    write(root/"plan.json", plan)
    with closing(sqlite3.connect(src/"readings.db")) as conn:
        conn.execute("CREATE TABLE readings(sid INTEGER PRIMARY KEY, lot TEXT, mass REAL)")
        conn.executemany("INSERT INTO readings VALUES(?,?,?)",
                         [(1,"01",2), (2,"01",6), (3,"1",0), (4,"1",None), (5,"x",None)])
        conn.commit()
    snapshots = []
    for batch, reading in enumerate([6,8,6,6]):
        with closing(sqlite3.connect(src/"readings.db")) as conn:
            conn.execute("UPDATE readings SET mass=? WHERE sid=2", (reading,))
            conn.commit()
        with (src/"key.csv").open("w", newline="", encoding="utf-8") as f:
            table = csv.writer(f)
            table.writerows([["lot","batch"],["01","A"],["1","B"],["x","C"]])
            if batch == 3:
                table.writerow(["01","D"])
        out = root/str(batch)
        code = run(root/"plan.json", src, out)
        envelope = parse(out/"result.json")
        verify_delivery(src, out, envelope)
        flow = out/"chain"
        if batch == 3:
            require(code == 2 and envelope["status"] == "partial"
                    and "non-unique lookup key" in str(envelope["exceptions"])
                    and not (flow/"analysis").exists(), "duplicate key was not isolated")
            continue
        require(code == 0 and envelope["status"] == "complete", "incomplete calibration")
        expected = [dict(group="A", n=2, missing=0, mean=(2+reading)/2, sd=(reading-2)/sqrt(2)),
                    dict(group="B", n=1, missing=1, mean=0, sd=None),
                    dict(group="C", n=0, missing=1, mean=None, sd=None)]
        actual = envelope["result"]["estimates"]
        require(len(actual) == 3 and abs(actual[0]["sd"] - expected[0]["sd"]) < 1e-12, "bad SD")
        expected[0]["sd"] = actual[0]["sd"]
        require(actual == expected, "unexpected group or estimate")
        require([r["lookup_csv_line"] for r in parse(flow/"clean/rows.json")] == [2,2,3,3,4],
                "incorrect join evidence")
        names = ["analysis/stats.json", "plots/means.png", "plots/means-portable.svg", "report/report.md"]
        rendered = [(flow/name).read_bytes() for name in names]
        plan_name = str((out/"plan.json").resolve()).encode()
        require(rendered[-1].count(plan_name) == 1, "replay path is missing or ambiguous")
        rendered[-1] = rendered[-1].replace(plan_name, b"<plan>")
        snapshots.append(rendered)
    require(all(a != b and c == a for a,b,c in zip(*snapshots)), "change or restoration failed")
    # No observations and a prohibited contrast are independent disclosures.
    (src/"key.csv").write_text("lot,batch\n01,A\n1,B\nx,C\n", encoding="utf-8")
    with closing(sqlite3.connect(src/"readings.db")) as conn:
        conn.execute("UPDATE readings SET mass=NULL")
        conn.commit()
    for case, requested in [("empty", dict(plan, inference={}, allow_inference=False)),
                            ("label", dict(plan, metric=""))]:
        write(root/"plan.json", requested)
        out = root/case
        require(run(root/"plan.json", src, out) == 2, "expected partial return")
        obj = parse(out/"result.json")
        require(obj["status"] == "partial", "did not stop")
        reasons = obj["exceptions"]
        if case == "empty":
            require(len(reasons) == 2 and "no finite group means" in reasons[0]
                    and "prohibited" in reasons[1] and (out/"chain/report/report.md").is_file(),
                    "missing recovery or inference disclosure")
        else:
            require("metric" in reasons[0] and not (out/"chain/ingest").exists(), "late label failure")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        replay(Path(tmp))
    print("Verified original, one edit, restoration duplicate lookup, combined failures and invalid label.")
