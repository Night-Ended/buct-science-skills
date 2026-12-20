"""Load a declared analysis unit, preserving the query and source identity."""

from pathlib import Path
import json
import sqlite3
import csv
from contract import digest
from decimal import Decimal, InvalidOperation
import re

_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?")


def decimal_value(value):
    """Decimal spelling, without float rounding or implicit separators."""
    text = str(value).strip()
    if not _NUMBER.fullmatch(text):
        raise ValueError("require decimal measurement")
    try:
        return Decimal(text)
    except InvalidOperation as exc:
        raise ValueError("out of decimal range") from exc


def missing_test(codes):
    """Only a numeric sentinel authorizes matching alternate decimal spellings."""
    if not isinstance(codes, (list, tuple)):
        raise ValueError("declare missing codes explicitly")
    literals, numbers = set(), set()
    for code in codes:
        if code is None or isinstance(code, str):
            literals.add(code)
        elif type(code) in (int, float):
            numbers.add(decimal_value(code))
        else:
            raise ValueError("invalid missing code")

    def matches(value):
        if value is None:
            return None in literals
        if isinstance(value, str) and value in literals:
            return True
        if not numbers:
            return False
        try:
            return decimal_value(value) in numbers
        except ValueError:
            return False
    return matches

def measurement(value):
    import math
    x = decimal_value(value)
    y = float(x)
    if not math.isfinite(y) or (y == 0 and x != 0):
        raise ValueError("nonfinite or underflow")
    # A stored REAL has already been rounded by the database. Check exact
    # integers in binary, and decimal tokens via their shortest decimal round trip.
    if type(value) is not float:
        restored = Decimal.from_float(y) if x == x.to_integral_value() else Decimal(str(y))
        if restored != x:
            raise ValueError("precision loss converting measurement to binary64")
    return y


def markdown(value):
    """Render as inline text. Preserve the original separately in the data files."""
    import html
    text = html.escape(str(value))
    for ch in ("|", "*", "_", "[", "]", chr(92), chr(96), "~", "$"):
        text = text.replace(ch, f"&#{ord(ch)};")
    return text


def short_id(value):
    if type(value) in (int, str) and len(str(value)) <= 32 and str(value).isprintable():
        return value
    return "[withheld]"


def location(spec, meta, i, row, role):
    ref = dict(file=spec["file"], field=spec["columns"][role], record=i,
               sample=short_id(row["id"]))
    if meta.get("csv_first_lines"):
        ref["csv_first_line"] = meta["csv_first_lines"][i-1]
    if "locator" in row:
        ref["locator"] = short_id(row["locator"])
    if role == "key":
        ref["key"] = short_id(row["key"])
    return ref


def numeric_at(row, i, spec, meta, *, exact=False):
    try:
        return (decimal_value if exact else measurement)(row["value"])
    except (ValueError, OverflowError) as err:
        info = location(spec, meta, i, row, "value")
        info["action"] = ("Check the original field, declared missing codes, decimal syntax and "
                          "numeric range. Do not impute. Correct the mapping or source and rerun.")
        if "precision loss" in str(err):
            info["action"] = "Retain the exact source and use exact decimal arithmetic or verified rescaling. Do not round silently."
        raise ValueError(str(err)+" "+json.dumps(info, separators=(",", ":"))) from None


def load(path, sql=None, params=(), delimiter=","):
    p = Path(path)
    lines = None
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
            reader = csv.reader(f, delimiter=delimiter, strict=True)
            names = next(reader, [])
            raw, lines = [], []
            while True:
                first = reader.line_num + 1
                row = next(reader, None)
                if row is None:
                    break
                raw.append(row)
                lines.append(first)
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
        n=len(rows), csv_first_lines=lines,
    )


if __name__ == "__main__":
    import sys

    f = Path(sys.argv[1])
    with sqlite3.connect(f.resolve().as_uri() + "?mode=ro", uri=True) as db:
        db.execute("PRAGMA query_only=ON")
        for table, ddl in db.execute(
            "SELECT name,sql FROM sqlite_master WHERE type='table' ORDER BY name"
        ):
            print(json.dumps([table, ddl], ensure_ascii=False))
