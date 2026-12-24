"""Evidence bindings and read-only source inspection for a natural-language work order."""
import csv
import sqlite3
from contextlib import closing
from decimal import Decimal
from pathlib import Path

from contract import Conflict, require, digest


def inside(src, name):
    relative = Path(name)
    require(not relative.is_absolute() and ".." not in relative.parts, f"{name} 需要输入目录内相对路径")
    p = src / relative
    require(src in p.resolve().parents and not p.is_symlink() and p.is_file(),
            f"{name} 缺失、不是常规文件或超出输入目录")
    return p


def evidence(src, args, trace, source):
    docs = []
    for role, name in (("task", args.task), ("dictionary", args.dictionary)):
        path = inside(src, name)
        try:
            content = source(path, trace, name).decode("utf-8-sig")
        except UnicodeError as exc:
            raise Conflict(f"{name} 不是可读的 UTF-8 证据") from exc
        require(content.strip() and "\x00" not in content, f"{name} 为空白或含 NUL，不能作为 {role} 的依据")
        trace["sources"][-1]["role"] = role
        docs.append((name, content))
    citation = args.evidence
    if args.group_policy != "strict" or citation is not None:
        require(citation and citation.strip(), "--group-policy 明确改动时须用 --evidence 绑定原文")
        for name, content in docs:
            if citation in content:
                trace["policy_basis"] = {"file": name, "line": content[:content.index(citation)].count("\n")+1,
                                         "quote": citation}
                break
        else:
            raise Conflict("--evidence 未在工单或字典中逐字找到")
    trace["group_policy"] = args.group_policy
    trace["bindings"] = {"task": args.task, "dictionary": args.dictionary}


def collision(labels, g, policy):
    """Within a declared scope, reject potentially ambiguous storage representations."""
    if policy == "typed" or type(g) not in (str, float, int):
        return None
    for label in labels:
        if type(label) is type(g):
            continue
        a, b = (label, g) if isinstance(label, str) else (g, label)
        if type(a) is not str:
            if a == b:
                return label
        elif a == str(b):
            return label
        elif policy == "numeric" and "_" not in a:
            try:
                decimal = Decimal(a)
            except ArithmeticError:
                continue
            if decimal.is_finite() and decimal == Decimal(str(b)):
                return label
    return None


def snapshot_db(path):
    for suffix in ("-wal", "-journal"):
        sidecar = Path(str(path) + suffix)
        require(not sidecar.exists() or not sidecar.stat().st_size,
                f"{sidecar.name} 存在，须先取得一致的只读快照")
    db = sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)
    db.execute("PRAGMA query_only=ON")
    db.execute("PRAGMA trusted_schema=OFF")
    return db


def tables(db):
    return {r[1]: r for r in db.execute("PRAGMA main.table_list")
            if r[0] == "main" and r[2] == "table" and not r[1].lower().startswith("sqlite_")}


def inspect_file(src, name):
    path = inside(src, name)
    info = dict(file=name, sha256=digest(path.read_bytes()))
    if path.suffix.lower() == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as fp:
            rows = csv.reader(fp, strict=True)
            info["header"] = next(rows, [])
            info["records"] = sum(1 for _ in rows)
    else:
        with closing(snapshot_db(path)) as db:
            info["tables"] = {
                tab: [dict(column=r[1], affinity_hint=r[2], pk_order=r[5]) for r in
                      db.execute("SELECT * FROM pragma_table_xinfo(?)", (tab,))]
                for tab in tables(db)
            }
    return info
