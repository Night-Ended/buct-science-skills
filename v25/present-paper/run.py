"""单来源普通页的可选离线装配器。python run.py spec.json outdir"""
import collections.abc
import io
import json
import os
import re
import sys
import tempfile
from copy import deepcopy
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

import fitz
from lxml import etree as ET
from pptx import Presentation
from pptx.enum.shapes import PP_PLACEHOLDER as PH
from pptx.oxml.ns import qn


def require(ok, why):
    if not ok:
        raise ValueError(why)


def integer(data, key, lower=1):
    n = data.get(key)
    require(type(n) is int and n >= lower, f"{key} 必须是 ≥ {lower} 的整数")
    return n


def string(data, key):
    s = data.get(key)
    require(isinstance(s, str) and s.strip() and not re.search(
        r"[\x00-\x08\x0b-\x1f]", s), f"{key} 应为非空文字，换行请用 LF")
    return s


def read_json(path):
    def unique(pairs):
        obj = dict(pairs)
        require(len(pairs) == len(obj), "JSON 键重复")
        return obj
    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)


# 保留大小写、标点和数字。行末折行可接续；行内空白只允许等价替换。
SIGN = r"[+\-−＋－]"
SUPER = r"[⁺⁻]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+"
CARET = rf"\^\s*\(?{SIGN}?\d+\)?"
POWER = rf"(?:{SUPER}|{CARET}|{SIGN}\d+)"
DECIMAL = r"(?:\d+(?:[.,．，\u2009\u202f]\d+)*|[.．]\d+)"
SCI = rf"(?:[eE]{SIGN}?\d+|\s*[×⋅·*xX]\s*10(?:\s*{POWER})?|{SUPER}|{CARET})"
# 紧邻字母视作量值的一部分（如 40k）。空格后只接明确单位，避免吞掉后续普通词。
LATIN = r"[A-Za-zμµΩÅ]"
SPACED = (r"(?:[fpnuμµmcdhkKMGT]?(?:Hz|Pa|mol|kat|rad|m|g|s|L|l|V|A|W|J|F|N|K|B|Ω|eV|bps|bit)"
          r"|k|M|G|T|thousand|million|billion|trillion|dB|ppm|ppb|rpm|min|ms|h|mmHg|kDa|Da|Å|px|dpi|fps|bpm|mmol|fold)"
          rf"(?!{LATIN})")
OTHER = (r"(?:[%％‰‱℃℉×]|[-‑]fold|°[CF]?|万亿|亿|万|千克|毫克|微克|纳克|克|千米|厘米|毫米|微米|纳米|"
         r"米|毫秒|微秒|秒|分钟|小时|毫升|微升|升|摄氏度|焦耳|赫兹|倍)")
UNIT = (rf"(?:{LATIN}+|\s*(?:{SPACED}|{OTHER}))(?:{POWER})?"
        rf"(?:[/·⋅]{LATIN}+(?:{POWER})?)*")
NUMBER = re.compile(rf"(?:{SIGN}\s*)?{DECIMAL}(?:{SCI})?(?:{UNIT})?")


def literal(text, quote):
    def compact(s):
        idx = [i for i, ch in enumerate(s) if not ch.isspace()]
        return "".join(s[i] for i in idx), idx

    source, pos = compact(text)
    key, offsets = compact(quote)
    if not key:
        return False
    # 记录数字内部所有不可截断的边界，包括符号、指数、倍率和常见单位。
    bad = set()
    for m in NUMBER.finditer(text):
        bad.update(range(m.start() + 1, m.end()))
    # Do not detach a three-digit group separated by a space.
    for m in re.finditer(r"(?<!\d)\d{1,3}(?:[ \u00a0\u2009\u202f]\d{3})+(?!\d)", text):
        bad.update(range(m.start() + 1, m.end()))
    k = source.find(key)
    while k >= 0:
        end = k + len(key)
        if pos[k] not in bad and pos[end-1] + 1 not in bad:
            for j in range(1, len(key)):
                gap = text[pos[k+j-1]+1:pos[k+j]]
                given = quote[offsets[j-1]+1:offsets[j]]
                digits = key[j-1].isdecimal() and key[j].isdecimal()
                if bool(gap) != bool(given) and (digits or "\n" not in gap + given):
                    break
            else:
                return True
        k = source.find(key, k + 1)
    return False


def slides(prs):
    # 读取现有关系，不通过 slides 属性重编号有删页历史的文件。
    return [prs.part.related_part(el.get(qn("r:id"))).slide
            for el in prs._element.findall("./" + qn("p:sldIdLst") + "/" + qn("p:sldId"))]


def fields(slide):
    def one(kinds):
        candidates = [p for p in slide.placeholders if p.placeholder_format.type in kinds]
        require(len(candidates) == 1 and candidates[0].has_text_frame,
                "须唯一标题框和唯一正文/内容文本占位符，其他版式请定点编辑")
        return candidates[0].text_frame
    return one((PH.TITLE, PH.CENTER_TITLE)), one((PH.BODY, PH.OBJECT))


def unlocked(frame):
    require(frame is not None, "无原生文本框")
    # 仅检查待改文本框和它的版式、母版来源，不解除任何锁或触碰其他对象。
    node = frame._txBody.getparent()
    shape = getattr(frame, "_parent", None)
    for _ in range(3):
        for el in node.iter():
            for attr, value in el.attrib.items():
                if ET.QName(attr).localname == "noTextEdit":
                    require(value.strip().lower() in ("0", "false"), "目标存在 noTextEdit 文本锁")
        shape = getattr(shape, "_base_placeholder", None)
        if shape is None:
            break
        node = shape._element


def rewrite(frame, content):
    unlocked(frame)
    # 保留逐段格式、首字符样式和母版继承。混排、字段和超链接不在整栏替换范围。
    tags = {qn(t) for t in ("a:fld", "a:hlinkClick", "a:hlinkMouseOver")}
    require(not any(e.tag in tags for e in frame._txBody.iter()), "含字段或链接，不宜整栏替换")
    styles = [(p._p.find(qn("a:pPr")), p._p.find("./" + qn("a:r") + "/" + qn("a:rPr")),
               p._p.find(qn("a:endParaRPr"))) for p in frame.paragraphs]
    frame.text = content
    for i, para in enumerate(frame.paragraphs):
        pp, rp, ep = styles[min(i, len(styles)-1)]
        if pp is not None:
            para._p.insert(0, deepcopy(pp))
        if rp is not None:
            for run in para.runs:
                run._r.insert(0, deepcopy(rp))
        if ep is not None:
            para._p.append(deepcopy(ep))


def note(row):
    return f"{row['note']}\n{row['seconds']} 秒 第{row['page']}页 引文：{row['quote']}"


def validate(spec, prs, pdf):
    rows = spec.get("slides")
    require(isinstance(rows, list) and rows, "slides 必须是非空数组")
    old = slides(prs)
    layouts = prs.slide_layouts
    last = elapsed = 0
    plan = []
    pages = {}
    for i, row in enumerate(rows, 1):
        try:
            require(isinstance(row, dict), "需要页对象")
            for key in ("title", "quote", "note"):
                string(row, key)
            body = row.get("body")
            require(isinstance(body, list) and body, "body 须为非空字符串数组")
            for line in body:
                string({"body": line}, "body")
            elapsed += integer(row, "seconds")
            layout = integer(row, "layout", 0)
            require(layout < len(layouts), "版式越界")
            if old:
                n = integer(row, "target")
                require(last < n <= len(old), "target 越界、倒序或重复")
                last = n
                s = old[n-1]
                require(s.slide_layout.part is layouts[layout].part, "原版式不符")
                title, body_frame = fields(s)
                unlocked(title)
                unlocked(body_frame)
                if s.has_notes_slide:
                    unlocked(s.notes_slide.notes_text_frame)
                require(string(row, "prior") == title.text, "原完整标题不符")
            else:
                require("target" not in row and "prior" not in row, "空模板无原页")
                n = i
            p = integer(row, "page")
            require(p <= len(pdf), "PDF 物理页越界")
            if p not in pages:
                pages[p] = pdf[p-1].get_text("text")
            require(literal(pages[p], row["quote"]), "原引未命中或截断数值，请复看原页")
            plan.append({"slide": n, "note": row["note"], "body": row["body"],
                         **({"prior": row["prior"]} if old else {}),
                         **{k: row[k] for k in
                                        ("title", "layout", "page", "quote", "seconds")}})
        except ValueError as exc:
            raise ValueError(f"slides 第 {i} 行，{exc}") from exc
    require(integer(spec, "total") == elapsed, "各行秒数和与 total 不同")
    # A subset update has a local clock. Reconcile it with the full talk
    # when the work order supplies a total and timings for the kept slides.
    if "whole_seconds" in spec or "kept" in spec:
        whole = integer(spec, "whole_seconds")
        kept = spec.get("kept")
        require(isinstance(kept, dict), "kept 应按未改页的原页码给出秒数")
        other = {str(i) for i in range(1, len(old)+1)} - {str(x["slide"]) for x in plan}
        require(set(kept) == other, "kept 须且仅含保留页的时长")
        require(sum(integer(kept, page) for page in other) + elapsed == whole,
                "保留页与改写页之和不等于全程秒数")
    return plan


def saved(prs):
    buf = io.BytesIO()
    prs.save(buf)
    buf.seek(0)
    return buf


def augment(original, base, edited, attr):
    # 只追加备注等新增的关系和类型，保留其他应用写入的扩展。
    parser = ET.XMLParser(resolve_entities=False, no_network=True)
    root, before, after = (ET.fromstring(x, parser) for x in (original, base, edited))
    def key(e):
        return e.get(attr) or e.get("Extension")
    present = {key(e): e for e in root}
    known = {key(e) for e in before}
    for e in after:
        k = key(e)
        if k in known:
            continue
        if k in present:
            require(e.attrib == present[k].attrib, "已有关系或类型冲突")
        else:
            root.append(deepcopy(e))
    return ET.tostring(root, encoding="UTF-8", xml_declaration=True, standalone=True)


def emit(src, before, after, path, allowed):
    with ZipFile(src) as orig, ZipFile(before) as pre, ZipFile(after) as post, \
            ZipFile(path, "x", compression=ZIP_DEFLATED) as out:
        old = set(orig.namelist())
        require(len(old) == len(orig.namelist()), "模板 ZIP 有重复路径")
        prior, final = set(pre.namelist()), set(post.namelist())
        require(prior <= final and not (final - prior) & old, "包部件删除或同名冲突")
        for name in orig.namelist():
            data = orig.read(name)
            if name in prior and pre.read(name) != post.read(name):
                if name.endswith(".rels") or name == "[Content_Types].xml":
                    attr = "Id" if name.endswith(".rels") else "PartName"
                    data = augment(data, pre.read(name), post.read(name), attr)
                else:
                    require(name in allowed, f"出现计划外修改 {name}")
                    data = post.read(name)
            out.writestr(name, data)
        for name in sorted(final - prior):
            out.writestr(name, post.read(name))


def check(deck, rows, plan, count):
    prs = Presentation(str(deck))
    all_pages = slides(prs)
    require(len(all_pages) == count, "复开页数不符")
    for r, entry in zip(rows, plan, strict=True):
        s = all_pages[entry["slide"]-1]
        title, body = fields(s)
        require(s.slide_layout.part is prs.slide_layouts[r["layout"]].part and
                title.text == r["title"] and body.text == "\n".join(r["body"]) and
                s.has_notes_slide and s.notes_slide.notes_text_frame.text == note(r),
                f"复开第 {entry['slide']} 页内容、版式或备注不符")


def run(spec_file, output):
    path, dest = Path(spec_file).absolute(), Path(output).absolute()
    require(not dest.is_symlink() and (not dest.exists() or
            (dest.is_dir() and not any(dest.iterdir()))), "目标需为新目录或空目录")
    spec = read_json(path)
    require(isinstance(spec, dict), "顶层应为对象")
    source = (path.parent / string(spec, "template")).read_bytes()
    prs = Presentation(io.BytesIO(source))
    before = saved(prs)
    with fitz.open(str(path.parent / string(spec, "paper"))) as pdf:
        require(pdf.is_pdf and not pdf.needs_pass, "须可读取的 PDF")
        plan = validate(spec, prs, pdf)
    old = slides(prs)
    allowed = {str(prs.part.partname).lstrip("/")}
    for row, item in zip(spec["slides"], plan, strict=True):
        slide = (old[item["slide"]-1] if old else
                 prs.slides.add_slide(prs.slide_layouts[item["layout"]]))
        title, body = fields(slide)
        rewrite(title, row["title"])
        rewrite(body, "\n".join(row["body"]))
        rewrite(slide.notes_slide.notes_text_frame, note(row))
        allowed.update(str(x.partname).lstrip("/") for x in (slide.part, slide.notes_slide.part))
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as stage:
        ready = Path(stage) / "ready"
        ready.mkdir()
        deck, mapping = ready / "deck.pptx", ready / "map.json"
        emit(io.BytesIO(source), before, saved(prs), deck, allowed)
        mapping.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        require(read_json(mapping) == plan, "索引复读不符")
        check(deck, spec["slides"], plan, len(old) or len(plan))
        os.rename(ready, dest)  # 在同一文件系统中整目录交付，非空目录不会被替换。


if __name__ == "__main__":
    try:
        require(len(sys.argv) == 3, "python run.py spec.json outdir")
        run(sys.argv[1], sys.argv[2])
    except Exception as exc:
        sys.exit(f"未交付：{type(exc).__name__} {exc}")
