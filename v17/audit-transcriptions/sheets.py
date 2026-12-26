"""按核准过的角色从原质控表与代码表读取规则，行号按逻辑记录。"""
from contract import source_name, verify_bytes
from engine import (NUMBER, RESERVED, compile_rule, decimal_rule, local_decimal, mapping, norm,
                    number, records, require)

FIELDS = {
    "units": "metric unit target factor offset lower upper bounds".split(),
    "codes": "metric kind code label".split(),
}
META = set("file name path relative_path size size_bytes bytes sha256 sha256_hex digest hash checksum".split())


def scan(kind, tab, read, root, seen):
    pos = "rule_tables." + kind
    mapping(tab, pos)
    extra = set(tab) - META - {"encoding", "delimiter", "columns"}
    require(not extra, pos, f"未知参数 {sorted(extra)}")
    path = source_name(tab, pos, root)
    require(path == tab.get("file") and path not in seen, pos, "须为单独的规则原件")
    seen.add(path)
    data = read(path)
    verify_bytes(tab, data, pos, path)
    roles = mapping(tab.get("columns"), pos)
    fields = set(FIELDS[kind])
    if kind=="codes" and "unit" in roles:
        fields.add("unit")
    require(set(roles) == fields and
            all(isinstance(x, str) and x.strip() for x in roles.values()) and
            len(set(roles.values())) == len(roles), pos, f"须一一对应 {FIELDS[kind]}")
    sep = tab.get("delimiter", ",")
    require(isinstance(sep, str) and len(sep) == 1 and sep not in '\0\r\n"', pos, "分隔符错误")
    enc = tab.get("encoding", "utf-8-sig")
    try:
        content = data.decode(enc)
    except (TypeError, LookupError, UnicodeError) as e:
        raise ValueError(f"{path}: 无法按 {enc!r} 解码") from e
    stream = records(content, sep, path)
    names = next(stream, [])
    require(len(names) == len(roles) and set(names) == set(roles.values()), path+"#1",
            "表头缺失、重名或有未解释规则列")
    indices = {key: names.index(name) for key, name in roles.items()}
    n = 1
    for n, row in enumerate(stream, 2):
        loc = f"{path}#{n}"
        require(len(row) == len(names), loc, "列数不符")
        row = {k: row[i] for k, i in indices.items()}
        require(row["metric"].strip(), loc, "无指标")
        yield loc, row
    require(n > 1, path, "空规则表")


def load_sheets(plan, read, root, precedence=None):
    """返回与内联字典同构的规则及规范键到原件行号的索引。"""
    require("metrics" not in plan, "rule_tables", "不可同时声明两套规则来源")
    book = mapping(plan["rule_tables"], "rule_tables")
    require(set(book) in ({"units"}, {"units", "codes"}), "rule_tables", "需 units，另可有 codes")
    seen = {t["file"] for t in plan["tables"]}
    metrics, refs = {}, {}
    for loc, row in scan("units", book["units"], read, root, seen):
        m, u, t = row["metric"], norm(row["unit"]), norm(row["target"])
        require(u and t, loc, "表格规则要求明示来源与目标单位")
        scale = {"target": t, "bounds": row["bounds"]}
        for key in ("lower", "upper"):
            scale[key] = decimal_rule(row[key], loc) if row[key] != "" else None
        r = metrics.setdefault(m, dict(**scale, units={}, text_codes={}, number_codes={}))
        require(all(r[k] == v for k, v in scale.items()), loc, "同指标目标或质控不一致")
        require(u not in r["units"], loc, "重复单位")
        pair = [row["factor"], row["offset"]]
        compile_rule(dict(**scale, units={u: pair}), loc)
        r["units"][u] = pair
        refs.setdefault(m, dict(unit={}, text_codes={}, number_codes={}))["unit"][u] = loc

    if "codes" not in book:
        return metrics, refs
    codes_spec=mapping(book["codes"],"rule_tables.codes")
    scoped = "unit" in mapping(codes_spec.get("columns"),"rule_tables.codes.columns")
    if scoped:
        for r in metrics.values():
            del r["text_codes"],r["number_codes"]
            r["units"]={u:dict(factor=a,offset=b,text_codes={},number_codes={})
                        for u,(a,b) in r["units"].items()}
    for loc, row in scan("codes", book["codes"], read, root, seen):
        m, key, raw, label = (row[k] for k in FIELDS["codes"])
        require(m in metrics, loc, f"代码所属指标 {m!r} 无单位规则")
        require(key in ("text", "number"), loc, "码类须为 text 或 number")
        require(label and label.strip() == label and label not in RESERVED, loc, "类别为空、含边空格或与状态冲突")
        token = norm(raw) if key == "text" else decimal_rule(raw, loc)
        role = key + "_codes"
        dest=metrics[m]
        if scoped:
            unit=norm(row["unit"])
            require(unit in dest["units"],loc,f"{m!r} 的代码找不到原单位 {unit!r}")
            dest=dest["units"][unit]
            token=(unit,token)
        require(token not in refs[m][role], loc, f"规范化后重复代码，核对 {refs[m][role].get(token)}")
        dest[role][raw] = label
        refs[m][role][token] = loc
    # 两份原表中书写相近的码可能按不同记法生效。跨类型冲突须人工核准。
    for m, index in refs.items():
        if not index["number_codes"]:
            continue
        modes = {t.get("decimal", ".") for t in plan["tables"]
                 if isinstance(t["columns"].get("metric"), str)
                 or t["columns"].get("metric") == {"constant": m}}
        for token, src in index["text_codes"].items():
            if scoped:
                unit,token=token
            for mode in modes:
                literal = local_decimal(token, mode)
                if literal is not None and NUMBER.fullmatch(literal):
                    val=number(literal,src)
                    other = index["number_codes"].get((unit,val) if scoped else val)
                    require(not other or precedence is not None, src, f"与数字码 {other} 重合，核准工单后登记 code_precedence 或转写明确的内联规则")
    return metrics, refs


def check_precedence(task, quote):
    """仅作冲突筛查。命中的原句不代表整份工单授权，仍须核准全文。"""
    import re

    rule = re.compile(r"码表|缺测码|缺失码|文本码|文字码|数值码|数字码|代码表|优先[级权]|匹配顺序|优先顺序|"
                      r"条款|该条|上述规定|本规定|前述规则|清洗规则|编码规则|本工单|本文件|该项规定|"
                      r"missing\s+codes?|precedence|priority|this\s+rule", re.I)
    void = re.compile(r"失效|无效|作废|废止|撤回|撤销|取消|暂停|暂缓|不生效|不再|禁用|"
                      r"不适用|停止执行|另行核准|已替代|已取代|revoked|superseded|invalidated|withdrawn", re.I)
    numeric = r"(?:按)?(?:数字|数值|number|numeric)(?:码|代码|相等|等价)?"
    text = r"(?:按)?(?:文本|字符|文字|字面|text)(?:相等|码|匹配)?"
    inverse = re.compile(numeric+r"\s*(?:先于|在先|为先|先匹配|优先|first|takes\s+precedence)|"
                         r"先\s*"+numeric+r".{0,35}"+text+r"|"+text+r".{0,12}后于.{0,10}"+numeric,re.I)
    for line_no, line in enumerate(task.splitlines(),1):
        for clause in re.split("[。；;！？!?]",line):
            s = re.sub(r"(?:尚未|未被|并未|未|没有)(?:撤销|撤回|失效|作废|废止|取消)", "", clause)
            # 检查同一短语内的撤销对象，避免把无关附件作废传播到后面的说明。
            parts = re.split("[，,]", s)
            revoked = any(rule.search(x) and void.search(x) for x in parts)
            for first, second in zip(parts, parts[1:]):
                if rule.search(first) and re.match(r"\s*(?:本次|已|现|即日|均|一律|自即日起|现已)*"
                                                   r"(?:失效|作废|废止|撤销|暂停|暂缓|取消|不再|停止执行)",second):
                    revoked = True
            if inverse.search(s) or revoked:
                raise ValueError(f"task.md:{line_no}: 可能存在相反优先级或失效规定，请核实正文与附件后再转写")
    require(len(quote.strip()) >= 4, "code_precedence", "请摘录完整的优先级条款")
