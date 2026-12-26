#!/usr/bin/env python3
"""Field inventory only. No implied endpoint, recoding, deletion or comparison."""
import argparse
import csv
import itertools
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from run import number, require


def inventory(names, records, limit):
    require(names and len(names) == len(set(names)) and all(n.strip() for n in names),
            "表头为空或重名。无表头文件请先核准列序再加 --headerless。")
    columns = {k: {"null":0, "empty_text":0, "decimal_like":0, "other":0} for k in names}
    seen, dup, bad, n, more = set(), 0, [], 0, False
    for i, row in enumerate(records, 1):
        if i > limit:
            more = True
            break
        n = i
        if len(row) != len(names):
            bad.append(i)
            continue
        raw = tuple((type(x).__name__, x) for x in row)
        dup += int(raw in seen)
        seen.add(raw)
        for k,x in zip(names, row):
            what = ("null" if x is None else "empty_text" if x == "" else
                    "decimal_like" if number(x) is not None else "other")
            columns[k][what] += 1
    return dict(scanned=n, truncated=more, bad_width=len(bad), first_bad=bad[:10],
                identical_extra_rows=dup, columns=columns)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("file", type=Path)
    ap.add_argument("--headerless", action="store_true")
    ap.add_argument("--delimiter", default=",")
    ap.add_argument("--limit", type=int, default=50000)
    ap.add_argument("--table", help="SQLite ordinary table name")
    args = ap.parse_args()
    p = args.file.resolve(strict=True)
    require(args.limit > 0, "limit 须大于零。")
    with p.open("rb") as f:
        db = f.read(16) == b"SQLite format 3\x00"
    if db:
        require(not any(Path(str(p)+s).exists() for s in ("-wal","-journal")), "需提供一致的 SQLite 快照。")
        with closing(sqlite3.connect(p.as_uri()+"?mode=ro&immutable=1", uri=True)) as con:
            con.execute("PRAGMA query_only=ON")
            con.execute("PRAGMA trusted_schema=OFF")
            tables = [r[1] for r in con.execute("PRAGMA main.table_list") if r[2]=="table" and not r[1].startswith("sqlite_")]
            info = dict(tables=tables)
            if args.table:
                require(args.table in tables, "请按 tables 核对表名。")
                key = '"' + args.table.replace('"','""') + '"'
                info["schema"] = [dict(field=r[1], declared=r[2], pk=r[5]) for r in con.execute("PRAGMA main.table_xinfo("+key+")")]
                cur = con.execute("SELECT * FROM main."+key)
                info.update(inventory([d[0] for d in cur.description], cur, args.limit))
    else:
        require(not args.table and len(args.delimiter)==1, "文本输入需指定单个分隔符并省略 --table。")
        with p.open(encoding="utf-8-sig", newline="") as f:
            reader = csv.reader(f, delimiter=args.delimiter, strict=True)
            first = next(reader, [])
            names = [f"col_{i+1}" for i in range(len(first))] if args.headerless else first
            info = inventory(names, itertools.chain([first],reader) if args.headerless else reader, args.limit)
    print(json.dumps(info, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
