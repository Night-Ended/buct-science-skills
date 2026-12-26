"""可复用的字典编译、逐格判定、跨来源归组。只依赖 Python 标准库。"""
import codecs
import csv
import io
import re
from collections import defaultdict
from decimal import Decimal, DecimalException, Inexact, localcontext

FULL = {n: n - 0xFEE0 for n in range(0xFF01, 0xFF5F)}
FULL.update({ord("−"): "-", ord("μ"): "µ"})
NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
LIMIT = re.compile(r"(<=|>=|<|>|≤|≥)\s*(" + NUMBER.pattern + r")")
OPS = {"trim": str.strip, "casefold": str.casefold}


def require(ok, where, detail):
    if not ok:
        raise ValueError(f"{where}: {detail}")


def norm(text):
    return text.strip().translate(FULL)


def local_decimal(x, mode):
    """先判文本码。逗号模式不接纳原生点号，也不剥除分组符。"""
    if mode == ".":
        return x
    require(mode == ",", "decimal", "小数符须为 . 或 ,")
    return None if "." in x else x.replace(",", ".")


def number(text, where):
    """仅对已确认使用十进制语法的字符串调用。拒绝耗尽资源的指数。"""
    require(NUMBER.fullmatch(text), where, "需要十进制数")
    try:
        d = Decimal(text)
    except DecimalException as exc:
        raise ValueError(f"{where}: 十进制表示超限") from exc
    t = d.as_tuple()
    require(len(t.digits) <= 10000 and abs(t.exponent) <= 10000,
            where, "有效位或十进制指数超出 10000 的资源边界")
    return d


def decimal_rule(value, where):
    return number(norm(str(value)), where)


def fmt(d):
    if not d:
        return "0"
    s = format(d, "f")
    return s.rstrip("0").rstrip(".") if "." in s else s


def affine(x, a, b):
    # 两整数尾数相乘最多占 len(x)+len(a) 位。加法对齐到更小的量级，再留进位。
    p, q, r = x.as_tuple(), a.as_tuple(), b.as_tuple()
    xp, xb = p.exponent + q.exponent, r.exponent
    high = max(len(p.digits) + len(q.digits) + xp, len(r.digits) + xb)
    with localcontext() as ctx:
        ctx.prec = high - min(xp, xb) + 1
        ctx.traps[Inexact] = True
        return x.fma(a, b)


def mapping(m, where):
    require(isinstance(m, dict), where, "需要对象")
    return m


def insert(d, key, value, where):
    require(key not in d or d[key] == value, where, f"规范化后定义冲突 {key!r}")
    d[key] = value


RESERVED = {"ok", "invalid", "qualified", "out_of_range", "unknown_unit", "unknown_metric"}


def compile_rule(r, where):
    mapping(r, where)
    unknown = set(r) - {"target","units","lower","upper","bounds","text_codes","number_codes"}
    require(not unknown, where, f"未识别的规则名 {sorted(unknown)}")
    target = r.get("target")
    require(isinstance(target, str), where, "缺 target 字符串")
    # Whole-metric rules are different from a set of separate source books.
    raw_units = mapping(r.get("units"), where + ".units")
    if any(isinstance(u,dict) for u in raw_units.values()):
        require(not ({"text_codes","number_codes"} & set(r)), where,
                "请明确每个原单位的码表，不可混合指标级和单位级缺测码")
        pairs, books = {}, {}
        for u, spec in raw_units.items():
            pos = f"{where}.units[{u!r}]"
            require(isinstance(spec,dict) and {"factor","offset"} <= spec.keys()
                    <= {"factor","offset","text_codes","number_codes"},pos,
                    "单位级规则须逐项指定 factor、offset 和适用码表")
            m = norm(u)
            require(m not in books,pos,"重复原单位或规范化后单位冲突")
            pairs[u] = [spec["factor"],spec["offset"]]
            sub = compile_rule(dict(r, units={u:pairs[u]},text_codes=spec.get("text_codes",{}),
                                   number_codes=spec.get("number_codes",{})),pos)
            books[m] = (sub["text"],sub["numeric"])
        rule = compile_rule(dict(r,units=pairs),where)
        rule["scopes"] = books
        return rule
    units = {}
    for u, pair in mapping(r.get("units"), where + ".units").items():
        pos = f"{where}.units[{u!r}]"
        require(isinstance(pair, list) and len(pair) == 2, pos, "期望 [因子,偏移]")
        a, b = (decimal_rule(n, pos) for n in pair)
        require(a > 0, pos, "因子必须为正")
        require(norm(u) != norm(target) or (a == 1 and b == 0), pos,
                "与目标单位规范化后相同，必须恒等换算 [1,0]")
        insert(units, norm(u), (a, b), pos)
    require(units, where, "单位表为空，若无量纲请显式声明空单位")
    lower, upper = [None if r.get(k) is None else decimal_rule(r[k], where + "." + k)
                    for k in ("lower", "upper")]
    edges = r.get("bounds", "[]" if lower is None and upper is None else None)
    require(edges in ("[]", "[)", "(]", "()"), where + ".bounds", "缺少或无法解释端点")
    if lower is not None and upper is not None:
        require(lower < upper or lower == upper and edges == "[]", where, "空区间或逆序界限")
    text_codes, number_codes = {}, {}
    for name, book in (("text_codes", text_codes), ("number_codes", number_codes)):
        for code, label in mapping(r.get(name, {}), where + "." + name).items():
            pos = f"{where}.{name}[{code!r}]"
            require(isinstance(label, str) and label.strip() and label.strip() == label and label not in RESERVED, pos, "非法缺失类别")
            insert(book, norm(code) if name == "text_codes" else decimal_rule(code, pos), label, pos)
    return dict(target=norm(target), units=units, lower=lower, upper=upper,
                bounds=edges, text=text_codes, numeric=number_codes)


def compile_plan(plan):
    mapping(plan, "dictionary")
    tables, ops, metrics = plan.get("tables"), plan.get("key_ops", []), plan.get("metrics")
    require(isinstance(tables, list) and tables, "tables", "至少一个表")
    require(isinstance(ops, list) and all(isinstance(x, str) and x in OPS for x in ops),
            "key_ops", "只支持有序 trim、casefold")
    require(mapping(metrics, "metrics"), "metrics", "指标表为空")
    require(all(m.strip() for m in metrics), "metrics", "空指标名")
    if any(isinstance(r,dict) and isinstance(r.get("units"),dict) and
           any(isinstance(u,dict) for u in r["units"].values()) for r in metrics.values()):
        require(all(m==m.strip() for m in metrics), "metrics","按单位判码时指标定义不得带首尾空格")
    rules = {m: compile_rule(r, f"metrics[{m!r}]") for m, r in metrics.items()}
    arity, used, layouts, roles = None, set(), {}, {}
    for i, t in enumerate(tables):
        pos = f"tables[{i}]"
        mapping(t, pos)
        file = t.get("file")
        require(isinstance(file, str) and file, pos, "缺 file")
        pos += f" {file}"
        enc, sep = t.get("encoding", "utf-8-sig"), t.get("delimiter", ",")
        require(t.get("decimal", ".") in (".", ","), pos, "小数符须为 . 或 ,")
        require(isinstance(enc, str) and enc, pos, "encoding 须为非空字符串")
        require(isinstance(sep, str) and len(sep) == 1 and sep not in '\r\n"\0', pos, "非法分隔符")
        try:
            encoding = codecs.lookup(enc).name
        except LookupError as e:
            raise ValueError(f"{pos}: 未知编码 {enc!r}") from e
        insert(layouts, file, (encoding, sep), pos)
        cols = mapping(t.get("columns"), pos + ".columns")
        keys = cols.get("key")
        require(isinstance(keys, list) and keys and all(isinstance(x, str) for x in keys)
                and len(set(keys)) == len(keys), pos, "联合键须为有序不重复的列名列表")
        arity = arity or len(keys)
        require(len(keys) == arity, pos, "跨表联合键维数不符")
        for k in ("value", "metric", "unit", "ref"):
            spec = cols.get(k)
            if k == "ref" and k not in cols:
                continue
            fixed = (k in ("metric", "unit") and isinstance(spec, dict)
                     and set(spec) == {"constant"} and isinstance(spec["constant"], str))
            require(isinstance(spec, str) or fixed, pos + ".columns." + k, "列映射无效")
        # 同一文件多值列可共享键、单位或出处，但同一列不能扮演相冲突的角色。
        bindings = [(name, f"key[{j}]") for j, name in enumerate(keys)]
        bindings.extend((cols[k], k) for k in ("metric", "value", "unit", "ref")
                        if isinstance(cols.get(k), str))
        for name, role in bindings:
            old = roles.setdefault((file, name), role)
            require(old == role, pos, f"列 {name!r} 角色冲突 {old} 与 {role}")
        cell = (file, cols["value"])
        require(cell not in used, pos, "同一值列被重复声明")
        used.add(cell)
    return tables, ops, rules


def records(content, sep, file):
    """使用标准库解析转义与逻辑行。额外拒绝 strict 模式仍会接受的裸引号。"""
    stream = io.StringIO(content, newline="")
    reader = csv.reader(stream, delimiter=sep, strict=True)
    pos = 1
    while True:
        cursor = stream.tell()
        try:
            row = next(reader)
        except StopIteration:
            return
        except csv.Error as e:
            raise ValueError(f"{file}#{pos}: CSV 错误，物理行 {reader.line_num}，{e}") from e
        if any('"' in v for v in row):
            # 无跳空格、无反斜杠转义，带引号字段比解码值多一对引号和双写的引号。
            for j, field in enumerate(row, 1):
                if content[cursor:cursor+1] == '"':
                    cursor += 2 + field.count('"')
                else:
                    require('"' not in field, f"{file}#{pos}", f"第 {j} 列含未转义裸引号")
                cursor += len(field) + 1
        yield row
        pos += 1


def annotations(t):
    """仅处理字典明示、可逐格复核的说明性脚注。"""
    entries = t.get("footnotes", [])
    prefix = t["file"] + "." + t["columns"]["value"] + ".footnotes"
    require(isinstance(entries, list), prefix, "脚注应为有序的逐格声明")
    indexed = {}
    for i, item in enumerate(entries):
        pos = f"{prefix}[{i}]"
        note = mapping(item, pos)
        row = note.get("record")
        require(type(row) is int and row >= 2 and row not in indexed, pos, "记录号无效或重复")
        require(note.get("kind") == "annotation" and
                all(isinstance(note.get(k), str) and note[k].strip()
                    for k in ("metric", "raw", "marker", "evidence")), pos,
                "只接受逐格说明性脚注，必须给出指标、原文、标记和原件依据")
        require(re.fullmatch("[⁰¹²³⁴⁵⁶⁷⁸⁹ᵃᵇᶜ*†‡]+", note["marker"]) and
                note["raw"].endswith(note["marker"]), pos, "未支持的脚注后缀或与原文不符")
        indexed[row] = note
    return indexed


def read_cells(t, index, data):
    """按 CSV 逻辑记录编号。单文件多列展开时，值列名也是来源标识的一部分。"""
    file, cols = t["file"], t["columns"]
    enc, sep = t.get("encoding", "utf-8-sig"), t.get("delimiter", ",")
    try:
        content = data.decode(enc, errors="strict")
    except UnicodeDecodeError as e:
        raise ValueError(f"{file}: {enc} 解码失败，字节偏移 {e.start}") from e
    except (LookupError, UnicodeError) as e:
        raise ValueError(f"{file}: 无法按 {enc} 解码") from e
    reader = records(content, sep, file)
    header = next(reader, None)
    require(header, file, "无表头")
    selected = cols["key"] + [cols[k] for k in ("metric", "value", "unit", "ref")
                              if isinstance(cols.get(k), str)]
    for name in selected:
        require(header.count(name) == 1, file + "#1", f"列 {name!r} 缺失或重名")
    indices = {c: header.index(c) for c in selected}
    notes = annotations(t)
    # A repeated annotated literal cannot be authorized by a row index alone.
    # Compare source identifiers verbatim, before key normalisation or unit conversion.
    forms = {(a["metric"], a["raw"]): [] for a in notes.values()}
    tagged = []
    pos = 1
    for pos, row in enumerate(reader, 2):
        where = f"{file}#{pos}"
        require(len(row) == len(header), where,
                f"CSV 列数 {len(row)}，表头 {len(header)}，请查分隔符、引号或截断")
        def get(k):
            spec = cols[k]
            return row[indices[spec]] if isinstance(spec, str) else spec["constant"]
        cell = dict(file=file, record=pos, mapping_index=index,
                    value_column=cols["value"], column_index=indices[cols["value"]] + 1,
                    key_raw=[row[indices[n]] for n in cols["key"]],
                    metric=get("metric"), raw=get("value"), raw_unit=get("unit"),
                    ref=get("ref") if "ref" in cols else "")
        if "decimal" in t:
            cell["decimal"] = t["decimal"]
        form = (cell["metric"], cell["raw"])
        anchor = (tuple(cell["key_raw"]), cell["ref"])
        if form in forms:
            forms[form].append((pos, anchor))
        if pos in notes:
            note = notes.pop(pos)
            pinned = "source_key" in note or "source_ref" in note
            if pinned:
                require(note.get("source_key") == cell["key_raw"] and
                        any(s.strip() for s in cell["key_raw"]), where,
                        "脚注原件的逐项原始键与源格不符，核查授权及原表")
                if "ref" in cols or "source_ref" in note:
                    require(note.get("source_ref") == cell["ref"] and cell["ref"].strip(), where,
                            "脚注页格与原表不符或来源为空，请按原件核准")
            tagged.append((pos, form, anchor, pinned))
            require(note["metric"] == cell["metric"] and note["raw"] == cell["raw"],
                    where, f"脚注与 {cols['value']!r} 的指标或原文不符")
            reading = cell["raw"][:-len(note["marker"])]
            x = local_decimal(norm(reading), t.get("decimal", "."))
            require(x is not None and (NUMBER.fullmatch(x) or LIMIT.fullmatch(x)), where,
                    "脚注前不是有效数或限定值")
            cell.update(footnote=note, reading=reading)
        yield cell
    for rec, key, anchor, pinned in tagged:
        same = forms[key]
        if len(same) > 1:
            refs = ", ".join(str(p) for p, _ in same[:8])
            require(pinned and sum(a == anchor for _, a in same) == 1,
                    f"{file}#{rec} / {cols['value']}",
                    f"同指标同原文有 {len(same)} 格（记录 {refs}）。"
                    "请从脚注原件独立抄取 source_key 以及已映射的 source_ref，"
                    "如仍不能唯一定位，保留原文待核。")
    require(pos > 1, file + "#1", "仅有表头，无数据记录")
    if notes:
        raise ValueError(f"{file}#{min(notes)}: 逐格脚注所指记录不存在")


def in_bounds(v, rule):
    lo, hi, bounds = rule["lower"], rule["upper"], rule["bounds"]
    return ((lo is None or v > lo or v == lo and bounds[0] == "[")
            and (hi is None or v < hi or v == hi and bounds[1] == "]"))


def for_unit(rule, raw_unit):
    """Construct a per-cell view. Do not modify the shared metric or the grouping key."""
    if rule is None or "scopes" not in rule:
        return rule
    texts,numbers = rule["scopes"].get(norm(raw_unit), ({},{}))
    return dict(rule,text=texts,numeric=numbers)


def classify(r, rule, where):
    x, u, events = r["normalized"], r["normalized_unit"], r["events"]
    if rule is None:
        events.append("unknown_metric")
        return "unknown_metric"
    known = u in rule["units"]
    if not known:
        events.append("unknown_unit")
        if "scopes" in rule:
            return "unknown_unit"
    if x in rule["text"]:
        events.append("missing_code")
        r["match"] = "text_codes"
        return rule["text"][x]
    token = local_decimal(x, r.get("decimal", "."))
    if token is None:
        events.append("invalid")
        return "invalid"
    if x != token:
        r["changes"].append("decimal")
        r["decimal_token"] = token
    x = token
    limit = LIMIT.fullmatch(x)
    if limit:
        op, x = limit.groups()
        r["operator"] = {"≤": "<=", "≥": ">="}.get(op, op)
        if op != r["operator"]:
            r["changes"].append("operator")
        events.append("qualified")
    elif not NUMBER.fullmatch(x):
        events.append("invalid")
        return "invalid"
    n = number(x, where)
    if not limit and n in rule["numeric"]:
        events.append("missing_code")
        r["match"] = "number_codes"
        return rule["numeric"][n]
    if not known:
        return "unknown_unit"
    a, b = rule["units"][u]
    v = affine(n, a, b)
    r["factor"], r["offset"] = fmt(a), fmt(b)
    if a != 1 or b != 0 or u != rule["target"]:
        r["changes"].append("unit_conversion")
    if limit:
        r["limit"] = fmt(v)
        return "qualified"
    r["converted"] = fmt(v)
    if not in_bounds(v, rule):
        events.append("out_of_range")
        return "out_of_range"
    r["value"] = r["converted"]
    return "ok"


def resolve(cells, ops, rules, refs=None, grid=None):
    """一遍分类，一遍归组。组身份永远使用元组，不把键拼成字符串。"""
    groups = defaultdict(list)
    rows = []
    for rid, r in enumerate(cells, 1):
        original_metric = r["metric"]
        match = rules.get(original_metric.strip())
        if match and "scopes" in match and original_metric != original_metric.strip():
            require("footnote" not in r and "correction" not in r,r["file"]+"#"+str(r["record"]),
                    "签发格的指标名含边空格，请核对原文作用域")
            r["raw_metric"] = original_metric
            r["metric"] = original_metric.strip()
        rule = for_unit(rules.get(r["metric"]),r["raw_unit"])
        where = f'{r["file"]}#{r["record"]}.{r["value_column"]}'
        annotated = "footnote" in r
        if annotated:
            require(rule and norm(r["raw"]) not in rule["text"], where,
                    "脚注指标无规则或原文本身已是缺失码")
        r.update(id=rid, key=r["key_raw"].copy(), normalized=norm(r.get("reading", r["raw"])),
                 normalized_unit=norm(r["raw_unit"]), unit=rule["target"] if rule else "",
                 value="", operator="", limit="", changes=[], events=[], group=None, group_size=0)
        if "raw_metric" in r:
            r["changes"].append("metric_trim")
        if rule and "scopes" in rule:
            r["code_scope"] = dict(metric=r["metric"],source_unit=r["normalized_unit"])
        if annotated:
            r["changes"].append("footnote")
        if "correction" in r:
            r["changes"].append("erratum")
        for op in ops:
            after = [OPS[op](k) for k in r["key"]]
            if after != r["key"]:
                r["changes"].append(op)
            r["key"] = after
        for src, dest in (("raw", "normalized"), ("raw_unit", "normalized_unit")):
            if (r.get("reading", r[src]) if src == "raw" else r[src]) != r[dest]:
                r["changes"].append(dest)
        r["status"] = classify(r, rule, where)
        if refs and rule:
            book = refs[r["metric"]]
            r["unit_source"] = book["unit"].get(r["normalized_unit"])
            if "match" in r:
                key = r["normalized"]
                if r["match"] == "number_codes":
                    key = number(r.get("decimal_token", key), where)
                if "scopes" in rule:
                    key=(r["normalized_unit"],key)
                r["code_source"] = book[r["match"]][key]
        if not rule and any("scopes" in v for v in rules.values()):
            r["raw_metric"]=original_metric
        rows.append(r)
        hold = grid.apply(r) if grid else ("missing_key" if "" in r["key"] else None)
        if hold:
            r["decision"] = hold
            r["events"].append(hold)
        else:
            groups[(tuple(r["key"]), r["metric"])].append(r)
    for group in groups.values():
        first = group[0]
        equal = all(r["status"] == "ok" and r["value"] == first["value"] for r in group)
        for i, r in enumerate(group):
            r.update(group=first["id"], group_size=len(group))
            if equal:
                decision = "duplicate" if i else "keep"
            else:
                decision = "conflict" if len(group) > 1 else "exclude"
            r["decision"] = decision
            if decision in ("conflict", "duplicate"):
                r["events"].append(decision)
    return rows
