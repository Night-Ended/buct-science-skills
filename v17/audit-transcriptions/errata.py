"""按已审阅的独立签发页逐句绑定。只接受能在源页重读的窄格式，不猜错码。"""
import re
from collections import Counter
from engine import NUMBER, local_decimal, norm, number, require

NOTICE = r"(?:勘误|订正|更正)(?:单|通知)?"
SERIAL = r"\s*(?:第\s*)?[A-Za-z0-9][A-Za-z0-9_/-]*\s*号?"
HEADER = re.compile(fr"(?:(?:已)?签发\s*{NOTICE}{SERIAL}|{NOTICE}{SERIAL}\s*已签发)")
ABSENT = re.compile(fr"(?:本|该)?(?:页|表|批|次)?(?:没有|无)(?:已签发)?{NOTICE}")
ORDER = re.compile(fr"(?:执行|应用|采纳|依照|按|依据|根据|采用).{{0,40}}{NOTICE}|{NOTICE}.{{0,12}}(?:执行|生效|为准)")
BAN = re.compile(r"禁止|严禁|不|勿|暂缓|作废|失效|废止|取消|撤[回销]|拒绝|未|待签|草稿|忽略|仅供参考")
NARROW = re.compile(r"部分|仅|只|除外|但|若|如果|限于|第.{1,9}[条项格]|[0-9]|另行|任意|无效")
NO_EDIT = re.compile(fr"(?:如|若)?(?:无|没有)(?:已签发)?{NOTICE}时?按(?:原值|原文|刊载值)(?:清洗|处理|核对)")
FIELDS = {"file","record","value_column","metric","source_key","source_ref","raw","raw_unit"}


def sentences(text):
    return [x.strip() for x in re.split(r"[。；;\r\n]+", text) if x.strip()]


def notice(plan, task, names, hashes, read):
    """独立于字典的工单授权和附件核对。没有明文授权，映射本身不构成授权。"""
    lines = [x.strip() for x in re.split("[，,。；;\r\n]", task)]
    orders = [x for x in lines if re.search(NOTICE, x) and not NO_EDIT.fullmatch(x)]
    wants = any(ORDER.search(x) and not BAN.search(x) for x in orders)
    docs, absent = {}, []
    for name in names:
        if name == "task.md" or not name.lower().endswith((".md", ".txt")):
            continue
        try:
            parts = sentences(read(name).decode("utf-8-sig"))
        except UnicodeError:
            require(not (wants or "errata" in plan), name, "签发附件须为 UTF-8 文本，请核对编码")
            continue
        if not parts:
            continue
        if ABSENT.fullmatch(parts[0]) and all(re.fullmatch(r"按(?:原文|原值|刊载值)(?:核对|处理|清洗)", x)
                                               for x in parts[1:]):
            absent.append(name)
            continue
        marked = False
        for i, s in enumerate(parts, 1):
            if re.search(NOTICE, s) and BAN.search(s) or (
                    (wants or "errata" in plan) and re.search(r"作废|撤[销回]|失效|废止", s)):
                raise ValueError(f"{name} 第{i}句: 签发状态有否定或撤销，核对有效版本")
            if ("签发" in s and re.search(NOTICE, s)) or re.search(
                    r"更正为|订正为|修正为|(?:^|[，,\s])确值\s*[:：]?\s*\S", s):
                marked = True
        if marked:
            docs[name] = parts
    if "errata" not in plan:
        require(not docs, "errata", f"发现未登记的勘误附件 {list(docs)}，请核准签发及逐格定位")
        require(not wants or absent, "task.md", "要求执行勘误，缺签发依据或明确无勘误的复核页")
        return None
    spec = plan["errata"]
    require(isinstance(spec, dict) and set(spec) == {"file","issue","sha256","reviewed","entries"}
            and spec["reviewed"] is True, "errata", "须提供核准、独立来源及摘要、签发编号和逐句定位")
    name = spec["file"]
    veto = any(BAN.search(x) and re.search(r"改动|改值|改数|修改读数|改变读数|更改数据|修改数据", x)
               for x in lines)
    require(wants and len(orders) == 1 and not veto and not NARROW.search(orders[0]), "task.md",
            "缺明确的整单勘误授权，或另有禁令、指定版本、局部授权等限制，请逐项核准")
    require(isinstance(name, str) and list(docs) == [name] and not absent, "errata.file",
            f"须唯一独立的已签发附件，核对清单及冲突 {name!r} / {list(docs)} / {absent}")
    require(hashes[name] == spec["sha256"] and list(hashes.values()).count(hashes[name]) == 1,
            name, "勘误页摘要不符或与其他来源相同")
    parts = docs[name]
    require(parts[0] == spec["issue"] and HEADER.fullmatch(parts[0]), name, "签发标题或单号不符")
    # 只允许纯留档附言，无数字、无生效条件，不能略过任何值句。
    meta = re.compile(r"原(?:文|格|值)保留(?:并(?:记录|注明|登记)(?:单号|勘误号|来源))?")
    if meta.fullmatch(parts[-1]):
        parts.pop()
    for i, item in enumerate(parts[1:], 1):
        require(not meta.fullmatch(item), f"{name} 勘误第{i}句", "留档附言之后仍有正文，检查追加勘误与冲突")
    entries = spec["entries"]
    require(isinstance(entries, list) and entries and len(entries) == len(parts)-1, name,
            f"签发正文共 {len(parts)-1} 句，须逐句对应，核对漏项、附言或撤销")
    return spec, parts[1:]


DIGITS = str.maketrans("零〇一二三四五六七八九", "00123456789")
SYMBOL = re.compile(r"(?:中|原)?(?:字母|字符|数字)\s*([A-Za-z零〇一二三四五六七八九])\s*"
                    r"(?:是|应作|实为|应读作)\s*(?:数字|字母|字符)?([零〇一二三四五六七八九A-Za-z])")


def agreement(reason, old, new, where):
    """排印理由只做交叉检查，不从理由合成新读数。"""
    if not reason:
        return
    error = "排印说明与原串或签发确值矛盾，核对原件，不能推定改值"
    symbol = SYMBOL.fullmatch(reason)
    if symbol:
        src, dst = (x.translate(DIGITS) for x in symbol.groups())
        require(old.count(src) == 1, where, error)
        test = old.replace(src, dst)
        require(NUMBER.fullmatch(test) and number(test, where) == number(new, where), where, error)
    elif "小数点" in reason:
        require(NUMBER.fullmatch(old), where, error)
        a, b = number(old, where), number(new, where)
        def significant(n):
            t = n.as_tuple()
            return t.sign, "".join(map(str,t.digits)).rstrip("0")
        require(a != b and significant(a) == significant(b), where, error)
    elif "负号" in reason or "正号" in reason:
        require(NUMBER.fullmatch(old) and number(old, where).copy_abs() ==
                number(new, where).copy_abs(), where, error)
    else:
        require(re.fullmatch(r"(?:(?:漏印|漏写|误印|误写|多印)(?:数字|符号)|"
                             r"(?:符号|字符|数字)(?:错位|遗漏|误排|误印|误植)|排印错误|转录错误)", reason),
                where, "无法核准附带说明，须人工消歧")


def extract(sentence, row, labels, rule, where):
    """整句对齐，不把页码中的数字当原值，也不让键或值做子串匹配。"""
    raw, unit, ref = row["raw"], row["raw_unit"], row["ref"]
    key = row["key_raw"]
    require(all(x and not re.search(r"\s", x) for x in [*key, *labels, ref, raw, unit]), where,
            "逐格原键、页格、原串、单位及键列名须非空且无空白")
    require(rule and norm(unit) in rule["units"] and "reading" not in row, where,
            "指标或单位未核准，或与说明脚注叠加")
    from engine import for_unit
    rule = for_unit(rule,unit)
    prefix = r"(?:仅)?"+re.escape(ref)
    for label, value in zip(labels, key):
        prefix += r"\s+"+re.escape(label)+r"\s+"+re.escape(value)
    prefix += r"\s+(?:的|原值|原文|原载|原读数)\s+"+re.escape(raw)+r"\s+"
    # 逐格改数权来自独立签发原文，不把替换指令、任意说明或其他条件当作排印理由。
    pattern = (prefix + r"(?:([一-鿿A-Za-z ]{1,40})[，,]\s*)?"
               r"(?:确值|应为|更正为|订正为|改为|修正为|正确值为)\s*(\S+)\s+"+re.escape(unit))
    m = re.fullmatch(pattern, sentence)
    require(m and not BAN.search(sentence),
        where, "签发句与页格、键列及原始键、原文、确值或单位不符，或含未消歧条件")
    before, after = norm(raw), norm(m[2])
    mode = row.get("decimal", ".")
    a, b = local_decimal(before, mode), local_decimal(after, mode)
    require(a and b and NUMBER.fullmatch(b) and
            (NUMBER.fullmatch(a) or (re.search("[0-9]", a) and
             NUMBER.fullmatch(re.sub("[OoIl]", "0", a)))), where,
            "只支持单点排印勘误，禁止将限定、缺失或范围提升为点")
    require(before not in rule["text"] and after not in rule["text"]
            and (not NUMBER.fullmatch(a) or number(a, where) not in rule["numeric"])
            and number(b, where) not in rule["numeric"], where, "与缺测码冲突，禁止填值")
    if m[1] and ("小数点" in m[1] or "负号" in m[1] or "正号" in m[1]):
        require(re.fullmatch(r"(?:漏置|漏印|错置|误印|漏写|误写|多印)(?:小数点|负号|正号)|"
                             r"(?:小数点|负号|正号)(?:错位|遗漏|误排|误印|误植)", m[1]),
                where, "排印说明含未核准条件")
    agreement(m[1], a, b, where)
    return m[2]


def apply(cells, plan, task, names, hashes, read, rules):
    evidence = notice(plan, task, names, hashes, read)
    if not evidence:
        return cells
    spec, clauses = evidence
    rows = list(cells)
    anchor = lambda r: (tuple(r["key_raw"]), r["ref"])
    counts = Counter(map(anchor, rows))
    require(all(r["file"] != spec["file"] and hashes[r["file"]] != spec["sha256"] for r in rows),
            spec["file"], "勘误页不得与来源数据同件")
    by_cell = {(r["file"], r["record"], r["value_column"]): r for r in rows}
    for i, (e, sentence) in enumerate(zip(spec["entries"], clauses), 1):
        pos = f"{spec['file']} 勘误第{i}句"
        require(isinstance(e, dict) and set(e) == FIELDS and type(e["record"]) is int and
                all(isinstance(e[k], str) for k in FIELDS - {"record", "source_key"}), pos,
                "定位字段不全或含未许可的替换值")
        where = f"{pos} / {e['file']}#{e['record']}.{e['value_column']}"
        r = by_cell.get((e["file"], e["record"], e["value_column"]))
        require(r is not None and all(e[k] == r[k] for k in ("metric", "raw", "raw_unit"))
                and e["source_key"] == r["key_raw"] and e["source_ref"] == r["ref"], where,
                "与原表逐项原始键、页格、指标、原串或单位不符")
        require(counts[anchor(r)] == 1 and "correction" not in r, where,
                "跨来源原键和页格不能唯一定位，或签发条目重复、冲突")
        cols = plan["tables"][r["mapping_index"]]["columns"]
        reading = extract(sentence, r, cols["key"], rules.get(r["metric"]), where)
        r.update(reading=reading, correction=dict(source=spec["file"], sha256=spec["sha256"],
                 issue=spec["issue"], clause=i, quote=sentence, target=e, reading=reading))
    return rows
