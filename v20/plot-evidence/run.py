"""Pairwise Pearson atlas. The replay copy contains its plan and input fingerprints."""
import csv
import hashlib
import json
import re
import sqlite3
import sys
import tempfile
from decimal import Decimal, InvalidOperation, localcontext
from itertools import combinations
from pathlib import Path

PIN = None
VERSION = "atlas-2"
NUM = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")


class Conflict(Exception):
    pass


class Limit(Exception):
    pass


def require(ok, message):
    if not ok:
        raise Conflict(message)


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False)


def write(path, text):
    path.write_text(text, encoding="utf-8")


def decode(text, name):
    def unique(items):
        obj = {}
        for k, v in items:
            require(k not in obj, f"{name} 重复键 {k!r}")
            obj[k] = v
        return obj

    def invalid(token):
        raise Conflict(f"{name} 非标准 JSON 数值 {token}")

    return json.loads(text, parse_float=Decimal, object_pairs_hook=unique, parse_constant=invalid)


def fingerprint(root, name):
    require(isinstance(name, str) and name and not Path(name).is_absolute()
            and Path(name).as_posix() == name and ".." not in Path(name).parts,
            f"来源路径需为规范相对路径 {name!r}")
    path = root / name
    require(path.resolve().is_relative_to(root) and path.is_file(), f"缺少或越界来源 {name!r}")
    with path.open("rb") as f:
        sha = hashlib.file_digest(f, "sha256").hexdigest()
    return {"path": name, "sha256": sha, "bytes": path.stat().st_size}


def verify(root, result):
    manifest = root / "case.json"
    files = result["sources"]
    files.append(fingerprint(root, "case.json"))
    case = decode(manifest.read_text(encoding="utf-8-sig"), "case.json")
    require(isinstance(case, dict), "case.json 需要对象")
    case_id = case.get("case_id")
    require(type(case_id) in (str, int) and str(case_id).strip(),
            "case.json 需要 case_id")
    result["case_id"] = case_id
    listed = case.get("input_files")
    require(isinstance(listed, list) and listed, "case.json 缺少 input_files 数组")
    names = set()
    for i, entry in enumerate(listed):
        require(isinstance(entry, dict), f"input_files[{i}] 需要对象")
        name = entry.get("path")
        actual = fingerprint(root, name)
        require(name not in names and name != "case.json", f"清单重复或包含自身 {name}")
        names.add(name)
        files.append(actual)
        require(type(entry.get("bytes")) is int and actual["bytes"] == entry["bytes"]
                and actual["sha256"] == str(entry.get("sha256")).lower(),
                f"{name} 与 case.json 的 bytes 或 sha256 不符，请恢复原件或取得更正清单")
    for name in ("task.md", "dictionary.md"):
        if name not in names:
            files.append(fingerprint(root, name))
    if PIN:
        original = {s["path"]: s for s in PIN[1]}
        for source in files:
            name = source["path"]
            require(original.get(name) == source,
                    f"{name} 与首次交付输入不符，请提供同版原件")
    return names, case.get("output_contract", [])


def validate(plan, names):
    require(isinstance(plan, dict), "plan.json 需要对象")
    extra = set(plan) - {"file", "table", "columns", "id", "missing", "width_mm", "language"}
    require(plan.get("language", "en") in ("en","zh"), "language 仅支持 en 或 zh")
    require(not extra, f"不支持的计划参数 {sorted(extra)}，请人工核对")
    require(isinstance(plan.get("file"), str) and plan["file"] in names,
            f"计划文件 {plan.get('file')!r} 未列入 input_files")
    for key in ("id", "table") if "table" in plan else ("id",):
        require(isinstance(plan.get(key), str) and plan[key].strip(), f"计划需填写 {key}")
    cols = plan.get("columns")
    require(isinstance(cols, list) and 3 <= len(cols) <= 8, "计划需选 3–8 个连续量")
    for i, col in enumerate(cols):
        require(isinstance(col, list) and len(col) == 3
                and all(isinstance(s, str) and s.isprintable() for s in col)
                and col[0].strip() and col[1].strip(), f"columns[{i}] 需为字段、短名、单位")
    keys = [plan["id"]] + [c[0] for c in cols]
    require(len(set(keys)) == len(keys), f"ID 或字段重复 {keys}")
    require(len({tuple(c[1:]) for c in cols}) == len(cols), "同单位短名重复，请采用不同短名")
    mm = plan.get("width_mm", 178)
    require(type(mm) in (int, Decimal) and 80 <= mm <= 220,
            "width_mm 超出 80–220 mm 排版范围，需人工按原尺寸排版")
    miss = plan.get("missing", [None, ""])
    require(isinstance(miss, list) and all(type(x) in (str, int, Decimal, type(None))
                                          for x in miss), "missing 应由文本、数字或 null 组成")
    return keys, float(mm), {x for x in miss if isinstance(x, str)}, {
        Decimal(x) for x in miss if type(x) in (Decimal, int)}


def indexes(header, keys, name):
    seen = set()
    for s in header:
        require(s and s.strip() and s not in seen, f"{name} 空白或重复表头 {s!r}")
        seen.add(s)
    for key in keys:
        require(key in seen, f"{name} 找不到字段 {key!r}")
    return [header.index(k) for k in keys]


def select(path, plan, keys):
    with path.open("rb") as f:
        db = f.read(16) == b"SQLite format 3\x00"
    require(db == ("table" in plan), f"{plan['file']} 数据格式与 table 不符，SQLite 需填写真实表名")
    if not db:
        with path.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.reader(f, strict=True)
            try:
                header = next(reader, [])
                indices = indexes(header, keys, plan["file"])
                start = reader.line_num + 1
                for i, row in enumerate(reader, 1):
                    where = f"record={i},lines={start}-{reader.line_num}"
                    require(len(row) == len(header), f"{where} 与表头列数不符")
                    yield where, [row[j] for j in indices]
                    start = reader.line_num + 1
            except csv.Error as e:
                raise Conflict(f"CSV line={reader.line_num} {e}") from e
        return

    for suffix in ("-wal", "-journal"):
        side = Path(str(path) + suffix)
        require(not side.exists() or not side.stat().st_size,
                f"存在 {side.name}，请提供独立且已合并日志的只读快照")
    table = plan["table"]

    def quote(s):
        return '"' + s.replace('"', '""') + '"'

    con = sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
    try:
        con.execute("PRAGMA query_only=ON")
        con.execute("PRAGMA trusted_schema=OFF")
        tables = {row[1] for row in con.execute("PRAGMA main.table_list")
                  if row[2] == "table" and not row[1].lower().startswith("sqlite_")}
        require(table in tables, f"找不到真实数据表 {table!r}，不接受视图或虚表")
        fields = [r[1] for r in con.execute(f"PRAGMA main.table_info({quote(table)})")]
        indexes(fields, keys, table)
        query = (f"SELECT {', '.join(map(quote, keys))} FROM main.{quote(table)} "
                 f"ORDER BY {quote(keys[0])} COLLATE BINARY")
        for i, row in enumerate(con.execute(query), 1):
            yield f"table={table},id_order={i}", row
    finally:
        con.close()


def number(v, text_codes, num_codes, where):
    if v is None:
        return None, "SQL NULL"
    if isinstance(v, str) and v in text_codes:
        return None, "text code"
    s = str(v).strip()
    require(NUM.fullmatch(s), f"{where} 非数字且未声明为缺测 {repr(v)[:80]}")
    try:
        dec = Decimal(s)
    except InvalidOperation as e:
        raise Limit(f"{where} 十进制指数超出支持范围") from e
    if isinstance(v, float) and any(float(c) == v and c != dec for c in num_codes):
        raise Conflict(f"{where} SQLite REAL 不能区分给定十进制缺测码，请核对原件")
    if dec in num_codes:
        return None, "numeric code"
    return dec, None


def integers(values, field):
    # Using a separate power of ten per variable preserves Pearson r.
    nonzero = [v for v in values if v]
    if not nonzero:
        return [0 if v is not None else None for v in values]
    exp = min(v.as_tuple().exponent for v in nonzero)
    if max(v.adjusted() for v in nonzero) - exp > 2400:
        raise Limit(f"{field} 十进制位跨度超过 2400，请另作高精度复核")

    def scaled(v):
        if not v:
            return 0 if v is not None else None
        sign, digits, power = v.as_tuple()
        return (-1 if sign else 1) * int("".join(map(str, digits))) * 10 ** (power - exp)

    return list(map(scaled, values))


def load(path, plan, keys, texts, nums):
    records, seen = [], {}
    columns = [[] for k in keys[1:]]
    for where, row in select(path, plan, keys):
        uid = row[0]
        require(isinstance(uid, str) and uid.strip(), f"{where} {keys[0]} 缺少非空文本 ID")
        require(uid not in seen, f"{where} {keys[0]}={uid!r} 重复，首次位于 {seen.get(uid)}")
        seen[uid] = where
        reasons = {}
        for j, field in enumerate(keys[1:]):
            val, reason = number(row[j+1], texts, nums, f"{where} ID={uid!r} field={field!r}")
            columns[j].append(val)
            if reason:
                reasons[field] = reason
        records.append({"locator": where, "id": uid, "raw": dict(zip(keys, row)),
                        "missing": reasons})
        if len(records) > 50000:
            raise Limit("超过 50000 条，需分块复核并保留跨块 ID 约束")
    return records, [integers(v, k) for v, k in zip(columns, keys[1:])]


def coefficient(n, sx, sy, xx, yy, xy):
    a, b, c = n*xx - sx*sx, n*yy - sy*sy, n*xy - sx*sy
    if n < 3 or not a or not b:
        return None
    # The integer numerator and variances are exact even for near-constant columns.
    with localcontext() as ctx:
        ctx.prec = 45
        val = float(Decimal(c) / Decimal(a*b).sqrt())
    if val == 0 and c:
        raise Limit("非零相关系数小于浮点表达范围，需高精度报告")
    return val


def pair(x, y, ids):
    indices = [i for i, (a, b) in enumerate(zip(x, y)) if a is not None and b is not None]
    n = len(indices)
    if n < 3:
        return n, None, {"reason": "n<3"}
    points = [(x[i]-x[indices[0]], y[i]-y[indices[0]]) for i in indices]
    sx = sy = xx = yy = xy = 0
    for a, b in points:
        sx += a
        sy += b
        xx += a*a
        yy += b*b
        xy += a*b
    r = coefficient(n, sx, sy, xx, yy, xy)
    if r is None:
        flat = [k for k, t in (("x", xx), ("y", yy)) if not t]
        return n, None, {"reason": "constant " + ",".join(flat)}
    audit = {"reason": None, "loo_defined": 0, "loo_min": None, "loo_max": None,
             "max_abs_change": None, "omit_id": None, "sign_flip": False}
    for i, (a, b) in zip(indices, points):
        u = coefficient(n-1, sx-a, sy-b, xx-a*a, yy-b*b, xy-a*b)
        if u is None:
            continue
        first = audit["loo_defined"] == 0
        audit["loo_defined"] += 1
        if first or u < audit["loo_min"]:
            audit["loo_min"] = u
        if first or u > audit["loo_max"]:
            audit["loo_max"] = u
        if first or abs(u-r) > audit["max_abs_change"]:
            audit.update(max_abs_change=abs(u-r), omit_id=ids[i])
        if (u < 0 < r) or (r < 0 < u):
            audit["sign_flip"] = True
    return n, r, audit


def label(col):
    return col[1] + (" [" + col[2] + "]" if col[2] else "")


def code(i):
    return chr(65+i)


def rounded(r):
    if r is None:
        return "NA"
    if r == 0:
        return "0.00"
    if abs(r) < .00005:
        return f"{r:+.2e}"
    if abs(r) < .005 or .995 <= abs(r) < 1:
        return f"{r:+.4f}"
    return f"{r:+.2f}"


def typefaces(fitz):
    # Distro packages may install matplotlib data separately from the Python module.
    def candidates():
        for family, suffix in (("dejavu", "DejaVuSans"), ("liberation2", "LiberationSans")):
            base = Path("/usr/share/fonts/truetype") / family
            yield base / (suffix + ("" if family == "dejavu" else "-Regular") + ".ttf"), base / (suffix+"-Bold.ttf")
        try:
            from matplotlib import font_manager as fm
            for family in ("DejaVu Sans", "Liberation Sans", "Noto Sans", "Arial"):
                try:
                    yield tuple(Path(fm.findfont(fm.FontProperties(family=[family], weight=w),
                                                fallback_to_default=False)) for w in ("normal", "bold"))
                except (OSError, ValueError):
                    continue
        except Exception:
            pass
        yield "helv", "hebo"

    def face(name):
        return fitz.Font(fontfile=str(name)) if isinstance(name, Path) else fitz.Font(name)

    for pair in candidates():
        if any(isinstance(f, Path) and not f.is_file() for f in pair):
            continue
        try:
            regular, bold = map(face, pair)
            if regular.name == bold.name or not (getattr(bold, "is_bold", False) or "bold" in bold.name.lower()):
                continue
            if all(getattr(f, "is_writable", True) and all(f.has_glyph(ord(c)) for c in "ABCn=+-0123456789.")
                   for f in (regular, bold)):
                return regular, bold
        except Exception:
            continue
    raise Limit("缺少可嵌入的常规与粗体字形，请配置 DejaVu Sans 或同等字体")


def draw(folder, mm, cols, total, counts, stats, profile, cjk):
    # All geometry is in physical points. The raster is made from the final PDF.
    import fitz
    regular, bold = typefaces(fitz)
    han = None
    W = mm * 72 / 25.4
    margin, k = 9, len(cols)
    x0 = margin + 14
    cw = (W - x0 - margin) / k
    ch = max(25, min(45, cw * .79))
    y0 = 63
    bottom = y0 + k*ch
    dark = (.055, .10, .15)
    muted = (.21, .26, .31)
    white = (1, 1, 1)

    def runs(s, weight=False):
        nonlocal han
        pieces = []
        for c in s:
            font = bold if weight else regular
            if not font.has_glyph(ord(c)):
                if han is None:
                    han = fitz.Font("china-s")
                font = han
            if not font.has_glyph(ord(c)):
                raise Limit(f"缺少 {c!r} 的印刷字形，请人工配置字体")
            if pieces and pieces[-1][0] is font:
                pieces[-1][1] += c
            else:
                pieces.append([font, c])
        return pieces

    def measure(s, size, weight=False):
        return sum(f.text_length(t, fontsize=size) for f, t in runs(s, weight))

    labels = [code(i) + "   " + label(col) for i, col in enumerate(cols)]
    notes = (["上行为成对相关 r，下行为共同有效数 n。对角线只报单列有效数。",
              "NA 表示共同有效数不足 3 或至少一列在这一对内恒定。"]
             if cjk else ["Signed r above paired n. Diagonal counts refer to one variable.",
                          "NA means fewer than three paired values or no variation in one of the pair."])
    sz = 8.5 if mm >= 120 else 7.5
    full = W - 2*margin
    def wrap(s, limit):
        out, line = [], ""
        for char in s:
            if measure(line+char, sz) > limit:
                cut = line.rfind(" ") if not cjk else -1
                if cut <= 0:
                    cut = len(line)
                out.append(line[:cut])
                line = line[cut:].lstrip()
            line += char
        return out + [line]

    foot = [t for note in notes for t in wrap(note, full-1)]
    list_y = bottom+15+12*len(foot)
    titles = ["变量与单位", "有效 / 总数", "覆盖率", "最小值", "最大值"] if cjk else [
        "Measure [unit]", "Valid / total", "Coverage", "Minimum", "Maximum"]
    rows = [titles]
    for s, n, d in zip(labels, counts, profile):
        pct = f"{100*n/total:.1f}%" if total else "NA"
        rows.append([s, f"{n} / {total}", pct, d["min"] or "NA", d["max"] or "NA"])
    widths = [max(measure(r[j],sz,i==0) for i,r in enumerate(rows)) for j in range(5)]
    table = sum(widths)+40 <= full
    if table:
        gap = (full-sum(widths))/4
        xx = [margin+sum(widths[:j])+gap*j for j in range(5)]
        H = list_y+14*k+15
    else:
        lines = [t for i,r in enumerate(rows[1:]) for t in wrap(
            f"{r[0]}   n/N = {r[1]}   ({r[2]})",full-1)]
        H = list_y+14*len(lines)+4
    if H > 800:
        raise Limit("标签超出单页可读尺寸，请按字典给出清晰短名")
    doc = fitz.open()
    page = doc.new_page(width=W, height=H)
    writers = {}

    def text(x, y, s, size, ink=dark, weight=False, center=False, limit=None):
        width = measure(s, size, weight)
        if limit is not None and width > limit + .01:
            raise Limit(f"{s!r} 在要求尺寸下超宽，请人工排版")
        if center:
            x -= width/2
        if x < 0 or x+width > W+.01:
            raise Limit(f"超出画幅 {s!r}")
        if ink not in writers:
            writers[ink] = fitz.TextWriter(page.rect)
        for font, word in runs(s, weight):
            writers[ink].append((x, y+size*.34), word, font=font, fontsize=size)
            x += font.text_length(word, fontsize=size)

    def rect(x, y, w, h, rgb):
        page.draw_rect(fitz.Rect(x, y, x+w, y+h), color=None, fill=rgb, width=0)

    def color(r):
        if r is None:
            return (.87, .88, .89)
        end = (.05, .31, .48) if r < 0 else (.62, .23, .04)
        return tuple(.975+(c-.975)*abs(r) for c in end)

    text(margin, 16, "Pearson r", 13, weight=True)
    text(margin, 32, f"N = {total}", 9, muted)
    start = W*.50
    length = W - start - margin - 9
    for i in range(100):
        rect(start+i*length/100, 12, length/100+.12, 10, color(i/49.5-1))
    for v, t in [(-1, "-1"), (0, "0"), (1, "+1")]:
        text(start+(v+1)*length/2, 32, t, 8, muted, center=True)
    rect(margin, 42, full, .55, muted)
    for i in range(k):
        text(x0+cw*(i+.5), y0-10, code(i), 9, weight=True, center=True)
        text(margin+4, y0+ch*(i+.5), code(i), 9, weight=True, center=True)
    fs = min(12, max(7, (cw-2.0)/3.6))
    ns = min(9, max(7, fs*.79))
    for i in range(k):
        for j in range(k):
            if i == j:
                main, n, bg = code(i), counts[i], (.91, .93, .94)
            else:
                d = stats[min(i, j), max(i, j)]
                main, n, bg = rounded(d["r"]), d["n"], color(d["r"])
            lum = sum(w*((c+.055)/1.055)**2.4 for w, c in zip((.2126,.7152,.0722), bg))
            ink = white if lum < .182 else (0, 0, 0)
            x, y = x0+cw*j, y0+ch*i
            rect(x+.55, y+.55, cw-1.1, ch-1.1, bg)
            size = fs
            while measure(main, size, True) > cw-2 and size > 7:
                size = max(7,size-.25)
            if measure(main, size, True) > cw-2:
                main = main.replace("+0.", "+.").replace("-0.", "-.")
            sub = f"n={n}"
            if measure(sub, ns) > cw-2:
                sub = str(n)
            dy = (size+ns)*.335
            text(x+cw/2, y+ch/2-dy, main, size, ink, True, True, cw-2)
            text(x+cw/2, y+ch/2+dy, sub, ns, ink, False, True, cw-2)
    for i, line in enumerate(foot):
        text(margin, bottom+10+12*i, line, sz, muted)
    rect(margin, list_y-11, full, .55, muted)
    if table:
        for row, values in enumerate(rows):
            y = list_y+14*row
            if row % 2:
                rect(margin-1,y-7,full+2,14,(.946,.957,.96))
            for col, value in enumerate(values):
                x = xx[col] + (0 if col==0 else widths[col]-measure(value,sz,row==0))
                text(x,y,value,sz,weight=row==0)
    else:
        for i,line in enumerate(lines):
            text(margin,list_y+14*i,line,sz)
    for ink, writer in writers.items():
        writer.write_text(page, color=ink)
    doc.set_metadata({"title": "Pairwise Pearson r", "creator": "pairwise-atlas " + VERSION})
    doc.save(str(folder/"matrix.pdf"), deflate=True, garbage=4)
    doc.close()
    with fitz.open(str(folder/"matrix.pdf")) as pdf:
        page = pdf[0]
        used = page.get_fonts()
        if not used or not all(pdf.extract_font(f[0])[3] for f in used):
            raise Limit("PDF 字体未嵌入")
        page.get_pixmap(dpi=400, alpha=False).save(str(folder/"matrix.png"))
        return {"engine": "PyMuPDF " + str(getattr(fitz, "VersionBind", "")),
                "fonts": sorted({f[3] for f in used}), "height_mm": page.rect.height*25.4/72}


def summarize(plan, records, counts, stats, audits, cjk):
    cols = plan["columns"]
    N = len(records)
    def tr(c,e):
        return c if cjk else e
    def name(i):
        return code(i)+" "+label(cols[i])
    src = plan["file"]+(" / "+plan["table"] if "table" in plan else "")
    lines = [
        tr("各变量的成对 Pearson 相关","Pairwise Pearson correlations"),
        f"{src}   ID = {plan['id']}   N = {N}",
        tr("汇总原表全部记录。每对仅排除本对缺测，保留原尺度和极端值，未插补。"
           "蓝色为负，橙色为正，颜色越深绝对值越大。格内 r 经过舍入，近零时增加位数。"
           "下行为两列共同有效数 n。NA 表示 n 不足 3 或任一列在这一对中恒定。对角线为单列有效数。",
           "All records pooled. Each pair uses its own complete observations on the supplied scales, "
           "with no imputation or outlier removal. Signed r (rounded, extra digits near zero) above "
           "paired n. Blue is negative, orange positive. Darker shades mean larger |r|. "
           "NA marks n < 3 or no variation in either variable. Diagonal counts refer to one variable."),
        tr("SQL NULL 总是排除。另按文本原样或十进制值匹配的缺测码为 ","Missing codes match exact text or decimal value. SQL NULL is excluded. ")+
        ", ".join(encode(v) if isinstance(v,str) else str(v) for v in plan.get("missing",[None,""]) if v is not None),
        tr("单列有效数 / 总记录数与观测范围","Column coverage and observed ranges")]
    profile = []
    for i,(col,n) in enumerate(zip(cols,counts)):
        key=col[0]
        v=[Decimal(str(r["raw"][key]).strip()) for r in records if key not in r["missing"]]
        lo,hi=(str(min(v)),str(max(v))) if v else (None,None)
        profile.append(dict(field=key,valid=n,total=N,missing=N-n,min=lo,max=hi))
        extent=f"[{lo}, {hi}]" if n else tr("全列缺测","all missing")
        lines.append(f"{name(i)} ({key})   {n}/{N}   {extent}")
    good = [(k,d) for k,d in stats.items() if d["r"] is not None]
    sizes=[d["n"] for _,d in good]
    lines += ["",tr("可估对数","Estimable pairs")+f"   {len(good)}/{len(stats)}"+
              (f"   n = {min(sizes)}–{max(sizes)}" if sizes else "")]
    for sign,title in [(1,tr("最强正相关","Strongest positive")),(-1,tr("最强负相关","Strongest negative"))]:
        best=max([sign*d["r"] for _,d in good]+[0])
        if not best:
            lines.append(title+tr("未见。"," not observed."))
            continue
        for (i,j),d in good:
            if sign*d["r"]==best:
                lines.append(f"{title}   {name(i)} × {name(j)}   r = {d['r']:+.6g}, n = {d['n']}")
    flip=[k for k,a in audits.items() if a.get("sign_flip")]
    lines += [tr("留一时可改变方向的变量对","Pairs with a sign reversal after leaving out one observation")+
              f"   {len(flip)}   "+", ".join(flip),
              tr("各格样本可能不同。缺测、分组和极端值都可能改变方向。不同编号不能证明独立。"
                 "相关接近零仍可能存在非线性关系。仅作描述，不推断因果、显著性或预测能力。",
                 "Subsets may differ. Missingness, grouping and outliers can alter direction. Unique IDs do not "
                 "prove independence. Near-zero r does not rule out nonlinear association. Descriptive only, "
                 "without causal, significance or predictive claims.")]
    detail=[tr("留一范围仅作敏感性核对，不能当置信区间。","Leave-one-out ranges are sensitivity checks, not confidence intervals.")]
    for key,a in audits.items():
        t=f"{key}   n={a['n']}/{N}   "
        if a["r"] is None:
            t+=f"NA ({a['reason']})"
        else:
            t+=f"r={a['r']:+.8g}   LOO defined={a['loo_defined']}/{a['n']}"
            if a["loo_defined"]:
                t+=f"   [{a['loo_min']:+.6g}, {a['loo_max']:+.6g}]"
        detail.append(t)
    return "\n".join(lines)+"\n", "\n".join(detail)+"\n", profile


def deliver(root, dest, raw, result):
    names, contract = verify(root, result)
    plan = decode(raw, "plan.json")
    keys, mm, texts, nums = validate(plan, names)
    path = root / plan["file"]
    records, cols = load(path, plan, keys, texts, nums)
    counts = [sum(v is not None for v in vs) for vs in cols]
    ids = [r["id"] for r in records]
    stats, audits = {}, {}
    for i, j in combinations(range(len(cols)), 2):
        n, r, extra = pair(cols[i], cols[j], ids)
        stats[i, j] = {"x": keys[i+1], "y": keys[j+1], "n": n, "r": r}
        audits[code(i)+code(j)] = dict(stats[i, j], **extra)
    outputs = dict(png="matrix.png", pdf="matrix.pdf", caption="caption.txt",
                   trace="trace.jsonl", missing="missing.jsonl", replay="replay.py",
                   sensitivity="sensitivity.json", details="details.txt", plan="plan.json")
    with (dest/"trace.jsonl").open("w", encoding="utf-8") as tf, \
            (dest/"missing.jsonl").open("w", encoding="utf-8") as mf:
        for index, rec in enumerate(records):
            used, omitted = [], []
            for i, j in stats:
                yes = cols[i][index] is not None and cols[j][index] is not None
                (used if yes else omitted).append(code(i)+code(j))
            tf.write(encode(dict(rec, used=used, omitted=omitted))+"\n")
            for field, reason in rec["missing"].items():
                mf.write(encode(dict(id=rec["id"], locator=rec["locator"], field=field,
                                     raw=rec["raw"][field], reason=reason))+"\n")
    write(dest/"plan.json", raw)
    write(dest/"sensitivity.json", encode(audits)+"\n")
    cjk = (plan["language"]=="zh" if "language" in plan else
           any(re.search(r"[\u3400-\u9fff]",label(c)) for c in plan["columns"]))
    caption, detail, profile = summarize(plan, records, counts, stats, audits, cjk)
    result.update(profile=profile, language="zh" if cjk else "en")
    write(dest/"caption.txt", caption)
    write(dest/"details.txt", detail)
    try:
        render = draw(dest, mm, plan["columns"], len(records), counts, stats, profile, cjk)
    except Exception as exc:
        raise Limit(f"排版或导出未完成，{type(exc).__name__} {exc}") from exc
    for source in result["sources"]:
        require(fingerprint(root, source["path"]) == source,
                f"处理过程中 {source['path']} 已变化，请重新取得稳定快照")
    src = Path(__file__).read_text(encoding="utf-8")
    if PIN is None:
        src = src.replace("PIN = None", "PIN = " + repr((raw, result["sources"])), 1)
    write(dest/"replay.py", src)
    result.update(outputs, status="complete", pairs=list(stats.values()), N=len(records),
                  width_mm=mm, dpi=400, file=plan["file"], table=plan.get("table"),
                  columns=plan["columns"], id=plan["id"], valid_n=counts, render=render)
    result["change_log"] += ["仅选计划指定 ID 与连续字段，按原单位和精确十进制缺测码判读。",
                             "逐对使用同时有效的 ID，未作全表删行、去异常、填补或变换。",
                             "生成带符号矩阵、单列覆盖、逐记录去向与逐对留一结果。"]
    result["uncertainty"] += ["编号唯一不保证独立，须由采样设计确认。缺测机制与离群值可能改变方向。",
                              "各格使用的样本可能不同，成对矩阵不保证半正定。未检验显著性。"]
    if isinstance(contract, dict):
        contract = contract.get("required", contract.get("required_fields", list(contract)))
    if not isinstance(contract, list) or not all(isinstance(key, str) for key in contract):
        result.update(status="partial", reason="输出合同需人工逐项核对")
    elif any(key not in result for key in contract):
        result.update(status="partial", reason="尚需补齐合同字段 " +
                      ", ".join(key for key in contract if key not in result))


def main():
    args = sys.argv[1:]
    if len(args) != (2 if PIN else 3):
        raise SystemExit("python3 replay.py INPUT NEW_OUTPUT" if PIN else
                         "python3 run.py INPUT NEW_OUTPUT PLAN.json")
    root, output = (Path(s).resolve() for s in args[:2])
    if output.is_relative_to(root):
        raise SystemExit("输出需在输入目录之外")
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise SystemExit("请改用新的空输出目录，避免覆盖现有交付")
    result = dict(case_id=None, status="blocked", sources=[],
                  change_log=["未改动来源。"], uncertainty=[], version=VERSION)
    with tempfile.TemporaryDirectory(prefix=".atlas-", dir=output) as tmp:
        try:
            raw = PIN[0] if PIN else Path(args[2]).read_text(encoding="utf-8-sig")
            deliver(root, Path(tmp), raw, result)
        except (Conflict, UnicodeError, json.JSONDecodeError, sqlite3.DatabaseError,
                FileNotFoundError, ValueError) as exc:
            result.update(status="blocked", reason=str(exc),
                          recovery="按定位核对原件、ID、数据字典、计划与来源清单，更正后在空目录重算。")
        except Exception as exc:
            result.update(status="partial", reason=f"{type(exc).__name__} {exc}",
                          recovery="保留输入，核对依赖和适用范围，人工补算或排版。")
        else:
            for path in Path(tmp).iterdir():
                path.rename(output/path.name)
    if result.get("reason"):
        result["uncertainty"].append(result["reason"])
    if result["status"] != "complete" and not (output/"matrix.pdf").is_file():
        # A halted calculation has no publishable estimates or attachments.
        # An explicit absence must never be mistaken for an existing path.
        result["pairs"] = []
        absent = ["png", "pdf", "caption", "trace", "replay", "sensitivity", "details", "missing", "plan"]
        result["unavailable"] = absent
        for field in absent:
            result[field] = None
    write(output/"result.json", encode(result)+"\n")
    print(result["status"], result.get("reason", ""))


if __name__ == "__main__":
    main()
