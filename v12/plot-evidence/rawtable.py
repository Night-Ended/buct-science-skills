"""Read one reviewed source, retaining original cells and record coordinates."""
import csv
import math
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from contract import digest


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def label(s):
    check(isinstance(s, str) and s and s.strip() == s and
          not re.search(r"[\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]",s),
          f"invalid label or identifier {s!r}")
    return s


def snapshot(src):
    files = sorted(src.iterdir())
    check(all(p.is_file() and not p.is_symlink() for p in files), "flat ordinary files required")
    return {p.name: digest(p) for p in files}


def confirm(src, c, m, hashes):
    files = {"case.json","task.md",label(m["dictionary"]),label(m["source"])}
    check(len(files)==4 and files==hashes.keys(), "check all attachments, dictionary and data file")
    if "input_files" in c:
        names = []
        for e in c["input_files"]:
            n = e if type(e) is str else e["path"]
            n = label(n).removeprefix("/input/")
            check(n in files, "unknown input "+n)
            names.append(n)
            if type(e) is dict and "bytes" in e:
                check(type(e["bytes"]) is int and e["bytes"]==(src/n).stat().st_size,
                      "declared size differs for "+n)
            if type(e) is dict and "sha256" in e:
                check(e["sha256"] == hashes[n], "conflicting digest for "+n)
        check(len(names)==len(set(names)) and set(names)==files-{"case.json"}, "input_files mismatch")
    fields = c["output_contract"]
    check(type(fields) is list and fields and all(type(x) is str for x in fields)
          and len(set(fields))==len(fields), "review the full output schema separately")
    check(type(c["case_id"]) in (str, int) and str(c["case_id"]).strip(), "case_id")


def quoted(s):
    return '"' + label(s).replace('"','""') + '"'


def rows(src, m, info):
    file = src/m["source"]
    suffix = file.suffix.lower()
    table = m.get("table")
    if suffix in (".db",".sqlite",".sqlite3"):
        ident = quoted(table)
        key = quoted(m["id"])
        check("sheet" not in m and m["id"]!="@line", "SQLite requires an explicit key")
        check(file.read_bytes()[:16]==b"SQLite format 3\x00","invalid SQLite signature")
        with closing(sqlite3.connect(file.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            sql = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
                             (table,)).fetchone()
            check(sql and not re.search(r"CREATE\s+VIRTUAL",sql[0],re.I), "select a physical table")
            head = [r[0] for r in db.execute("SELECT * FROM "+ident+" LIMIT 0").description]
            check(m["id"] in head, "missing SQLite key "+m["id"])
            has_rowid = any(r[1]==table and r[2]=="table" and not r[4] for r in db.execute("PRAGMA main.table_list"))
            hidden = next((n for n in ("rowid","_rowid_","oid")
                           if n not in {h.lower() for h in head}),None) if has_rowid else None
            suffix_col = ","+hidden if hidden else ""
            info["query"] = "SELECT *"+suffix_col+" FROM "+ident+" ORDER BY "+key+" COLLATE BINARY"+suffix_col
            yield head, table
            for r in db.execute(info["query"]):
                loc = {"table":table,"key":m["id"],"value":r[head.index(m["id"])]}
                if hidden:
                    loc["rowid"] = r[-1]
                yield list(r[:len(head)]), loc
    elif suffix==".xlsx":
        import openpyxl
        check(table is None,"unexpected table")
        book = openpyxl.load_workbook(file, read_only=True, data_only=False, keep_links=False)
        try:
            sheet = book[label(m["sheet"])]
            sheet.reset_dimensions()
            for i, cells in enumerate(sheet.rows,1):
                for cell in cells:
                    if cell.data_type in ("e","f"):
                        raise ValueError(f"{sheet.title}!{cell.coordinate} error or formula, check original")
                yield [z.value for z in cells], {"sheet":sheet.title,"row":i}
        finally:
            book.close()
    else:
        check(suffix in (".csv",".tsv") and table is None and "sheet" not in m, "source format")
        with file.open(encoding="utf-8-sig",newline="") as f:
            rd = csv.reader(f,delimiter="\t" if suffix==".tsv" else ",",strict=True)
            start = 1
            for r in rd:
                yield r, {"first_line":start,"last_line":rd.line_num}
                start = rd.line_num+1


def extract(src,m,roles):
    if "row_ref" in m:
        roles = dict(roles,source_row=label(m["row_ref"]))
    source_ids = {}
    info = dict(file=m["source"],roles=roles)
    check(type(roles) is dict and len(set(map(label,roles.values())))==len(roles),
          "distinct role columns required")
    rd = rows(src,m,info)
    header, _ = next(rd, ([],None))
    check(header and len(set(map(label,header)))==len(header) and "@line" not in header,
          "missing, duplicate or reserved column")
    info["header"] = header
    check(roles["id"] == m["id"] and all(k in header or (k=="@line" and role=="id")
          for role,k in roles.items()), "verify field names and row ID against "+str(header))
    result, seen, kinds = [], {}, {}
    for i,(r,loc) in enumerate(rd,1):
        # XLSX may physically omit empty trailing cells. Never infer CSV columns.
        if m.get("sheet") and m.get("kind")=="calendar" and 0<len(r)<len(header):
            r = list(r)+[None]*(len(header)-len(r))
        check(i<=5000 and len(r)==len(header), f"{loc} inconsistent width or >5000 rows")
        row = dict(zip(header,r))
        row["@line"] = loc.get("first_line",loc.get("row"))
        record = {k:row[col] for k,col in roles.items()}
        for key,v in record.items():
            check(type(v) in (int,str,float,type(None)) and (type(v)!=float or math.isfinite(v)),
                  f"{loc} unsupported {roles[key]} value")
            if key in ("id","group"):
                check(type(v) in (str,int) and kinds.setdefault(key,type(v))==type(v),
                      f"{loc} mixed types or missing {key}")
                label(str(v))
        if "source_row" in record:
            ref = record["source_row"]
            check(type(ref) in (int,str) and kinds.setdefault("source_row",type(ref))==type(ref) and label(str(ref)), f"{loc} invalid source position")
            loc[m["row_ref"]+" (source)"] = ref
            check(str(ref) not in source_ids, f"{m['source']}: repeated {m['row_ref']} {ref!r}, "
                  f"{source_ids.get(str(ref))} and {loc}. 对照原件确认两处来源唯一后重新生成。")
            source_ids[str(ref)] = loc
        key = str(record["id"])
        check(key not in seen,f"{m['source']}: duplicate ID {key}, {seen.get(key)} and {loc}. "
              "对照原始登记簿查清两条编号，核准唯一键后再绘制，保留全部观测。")
        seen[key] = loc
        result.append(dict(record=i,location=loc,raw=record))
    check(result,"empty source")
    codes = m["plan"]["missing"]
    check(isinstance(codes,list) and all(type(t) in (int,float,str,type(None)) for t in codes),
          "confirm missing codes and their storage types")
    for rec in result:
        for role in ("id","source_row","time"):
            if role not in rec["raw"] or (role=="id" and m["id"] not in header):
                continue
            v=rec["raw"][role]
            check(not any(type(code) is type(v) and code==v for code in codes),
                  f"{m['source']} {rec['location']} {roles[role]}={v!r} 缺测码与编号、原行或日期冲突。请核对字典适用范围后重画。")
        if "group" in rec["raw"]:
            level = rec["raw"]["group"]
            check(not any(type(c)==type(level) and c==level for c in codes),
                  f"{rec['location']} {roles['group']}={level!r}: review missing or ambiguous group code")
        for role,value in rec["raw"].items():
            if role in ("value","x","y") and any(type(c)==type(value) and c==value for c in codes):
                raise ValueError(f"{rec['location']} {roles[role]}={value!r}: review missing reading")
    info["rows"] = result
    return info
