"""Load a declared analysis unit, preserving the query and source identity."""

from pathlib import Path
import sqlite3
import csv
from contract import digest


def load(path, sql=None, params=(), delimiter=","):
    p = Path(path)
    if sql:
        if (
            not sql.lstrip()
            .lower()
            .startswith(("select ", "with ", "select\n", "with\n"))
        ):
            raise ValueError("read-only SELECT/CTE")
        db = sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            cur = db.execute(sql, params)
            names = [col[0] for col in cur.description]
            raw = cur.fetchall()
        finally:
            db.close()
    else:
        with p.open(encoding="utf-8-sig", newline="") as f:
            names, *raw = csv.reader(f, delimiter=delimiter, strict=True)
    if (
        not names
        or any(not x.strip() for x in names)
        or len(set(names)) != len(names)
        or any(len(r) != len(names) for r in raw)
    ):
        raise ValueError("schema mismatch")
    rows = [dict(zip(names, r)) for r in raw]
    return rows, dict(
        file=p.name,
        sha256=digest(p),
        sql=sql,
        params=params,
        columns=names,
        n=len(rows),
    )


if __name__ == "__main__":
    import sys
    import json

    f = Path(sys.argv[1])
    with sqlite3.connect(f.resolve().as_uri() + "?mode=ro", uri=True) as db:
        db.execute("PRAGMA query_only=ON")
        for table, ddl in db.execute(
            "SELECT name,sql FROM sqlite_master WHERE type='table' ORDER BY name"
        ):
            print(json.dumps([table, ddl], ensure_ascii=False))
