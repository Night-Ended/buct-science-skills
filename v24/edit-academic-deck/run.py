"""Patch selected DrawingML text runs in a copy of a PPTX. Python 3.11 + lxml."""
import json
import posixpath
import re
import sys
from copy import copy
from difflib import SequenceMatcher
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import unquote
from zipfile import ZipFile

from lxml import etree as ET

P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"

# Inspect the joined string so a sign, decimal or exponent in a neighbouring
# formatting run is still part of the same value.
SIGN = r"[-+−±∓‐‑‒–﹣－＋]"
NUMBER = re.compile(
    rf"(?:{SIGN}\s*)?(?:\d+(?:[.,，．_\u2009\u202f\u00a0]\d+)*|[.．]\d+)"
    rf"(?:[eE]{SIGN}?\d+|\s*[×·]\s*10\s*(?:\^?\s*{SIGN}?\d+|[⁺⁻]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+))?"
)


def check_quote(text, start, stop, nodes=()):
    # Flattening runs hides typographic exponents. A partial edit must not
    # separate the raised or lowered text from its numeric base.
    i = 0
    for n in nodes:
        j = i + len(n.text or "")
        pr = n.getparent().find(A + "rPr")
        if pr is not None and int(pr.get("baseline", "0")) and i:
            left = text[:i].rstrip()
            if left and (left[-1].isdigit() or left[-1] in ")]"):
                require(not any(len(left) <= k < j for k in (start, stop)),
                        "上下标与数值须一并核对")
        i = j
    for number in NUMBER.finditer(text):
        require(not any(number.start() < edge < number.end() for edge in (start, stop)),
                "截断科学数值，请连同符号、小数和指数完整引用")
    # A value followed by ordinary prose may be quoted briefly, but a unit
    # prefix like '2.0 m' inside '2.0 mm' is not a complete label.
    quote = text[start:stop]
    if any(ch.isdecimal() for ch in quote) and re.match(r"[A-Za-zμµΩ°℃℉%‰]", quote[-1]):
        require(not re.match(r"[A-Za-z0-9μµΩ⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻^]|[/·][A-Za-zμµΩ]", text[stop:]),
                "可能截断单位，请扩长原文")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def parse(z, name):
    root = ET.fromstring(z.read(name), ET.XMLParser(resolve_entities=False, no_network=True))
    require(not root.getroottree().docinfo.doctype, "不支持带 DTD 的 XML")
    return root


def slide_paths(z):
    require(len(set(z.namelist())) == len(z.infolist()), "包内有重复部件")
    rels = parse(z, "ppt/_rels/presentation.xml.rels")
    paths = {}
    for rel in rels:
        if rel.get("Type", "").endswith("/slide") and rel.get("TargetMode", "Internal") == "Internal":
            path = posixpath.normpath(posixpath.join("ppt", unquote(rel.get("Target")))).lstrip("/")
            paths[rel.get("Id")] = path
    pages = parse(z, "ppt/presentation.xml").findall(f"{P}sldIdLst/{P}sldId")
    order = [paths[s.get(R + "id")] for s in pages]
    require(order and len(order) == len(set(order)), "页序为空或多页共用同一部件")
    return order


def objects(root):
    for obj in root.find(f"{P}cSld/{P}spTree"):
        meta = obj.find(f"*/{P}cNvPr")
        if meta is None:
            continue
        props = obj.find(f"{P}nvSpPr/{P}cNvSpPr")
        eligible = (obj.tag == P + "sp" and props is not None
                    and not any(node.get("noTextEdit") in ("1", "true")
                                for node in props.iter(A + "spLocks"))
                    and props.get("txBox") in ("1", "true")
                    and obj.find(f"{P}nvSpPr/{P}nvPr/{P}ph") is None
                    and obj.find(P + "txBody") is not None)
        yield int(meta.get("id")), obj, eligible, meta.get("name")


def blocks(obj):
    # A paragraph, manual break, field or unknown node is a hard boundary.
    for para in obj.findall(f"{P}txBody/{A}p"):
        nodes = []
        for item in para:
            t = item.find(A + "t") if item.tag == A + "r" else None
            if t is not None:
                nodes.append(t)
            elif nodes:
                yield nodes
                nodes = []
        if nodes:
            yield nodes


def joined(nodes):
    return "".join(t.text or "" for t in nodes)


def replace(obj, old, new):
    hit = None
    for nodes in blocks(obj):
        s = joined(nodes)
        i = s.find(old)
        if i != -1:
            require(hit is None and s.find(old, i + 1) == -1, "原文不唯一")
            hit = nodes, s, i
    require(hit is not None, "未找到完整原文，检查段落、换行、域和空格")
    nodes, before, start = hit
    stop = start + len(old)
    check_quote(before, start, stop, nodes)
    # Keep each unchanged character with its original run. Distribute a
    # replacement across touched styles, anchoring insertions to a neighbour.
    owner = [k for k, n in enumerate(nodes) for _ in (n.text or "")]
    out = [[] for _ in nodes]
    for i in range(start):
        out[owner[i]].append(before[i])
    for tag, a, b, c, d in SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        for j in range(c, d):
            loc = a + (j - c) * (b - a) // (d - c) if b > a else max(0, a - 1)
            out[owner[start + loc]].append(new[j])
    for i in range(stop, len(before)):
        out[owner[i]].append(before[i])
    for node, pieces in zip(nodes, out):
        value = "".join(pieces)
        if value != (node.text or ""):
            node.text = value
    require(joined(nodes) == before[:start] + new + before[stop:], "改后文本核验失败")


def prepare(z, spec):
    order = slide_paths(z)
    valid_page = lambda x: type(x) is int and 1 <= x <= len(order)
    locked, edits = spec.get("locked", []), spec["edits"]
    require(isinstance(locked, list) and all(map(valid_page, locked)), "locked 页码非法")
    require(isinstance(edits, list) and edits, "需要非空 edits 数组")
    changed = {}
    for index, edit in enumerate(edits, 1):
        try:
            page, sid = edit["slide"], edit["id"]
            require(valid_page(page) and page not in locked, "页码非法或页面冻结")
            require(type(sid) is int and sid > 0, "id 非法")
            source = edit.get("source")
            require(isinstance(source, str) and source.strip(), "缺少来源")
            old, new = edit["old"], edit["new"]
            why = edit.get("reason")
            require(isinstance(why, str) and why.strip() and old != new, "缺少变更原因或内容未变")
            require(isinstance(old, str) and old and isinstance(new, str)
                    and not any(ord(ch) < 32 for ch in old + new), "仅支持单段纯文本")
            path = order[page - 1]
            if path not in changed:
                changed[path] = parse(z, path)
            found = [(o, ok) for k, o, ok, _ in objects(changed[path]) if k == sid]
            require(len(found) == 1 and found[0][1], "对象缺失、重复或并非普通文本框")
            replace(found[0][0], old, new)
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"第 {index} 项失败，{exc}") from exc
    return {p: ET.tostring(root.getroottree(), encoding="UTF-8", xml_declaration=True)
            for p, root in changed.items()}


def patch(specfile, destination):
    specfile = Path(specfile).absolute()
    base = specfile.parent
    spec = json.loads(specfile.read_text(encoding="utf-8-sig"))
    target = base / destination
    require(not target.is_symlink() and (not target.exists() or
            (target.is_dir() and not any(target.iterdir()))), "输出须为新目录或已有空目录")
    with ZipFile(base / spec["deck"]) as z:
        changes = prepare(z, spec)
        target.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=target.parent) as stage:
            deck = Path(stage) / "deck.pptx"
            audit = Path(stage) / "changes.json"
            with ZipFile(deck, "w") as out:
                out.comment = z.comment
                for item in z.infolist():
                    name = item.filename
                    out.writestr(copy(item), changes[name] if name in changes else z.read(item))
            audit.write_text(json.dumps(spec["edits"], ensure_ascii=False, indent=2,
                                        allow_nan=False) + "\n", encoding="utf-8")
            require(json.loads(audit.read_text(encoding="utf-8")) == spec["edits"], "变更记录不符")
            with ZipFile(deck) as check:
                require(z.namelist() == check.namelist(), "部件清单不符")
                for name in z.namelist():
                    expected = changes[name] if name in changes else z.read(name)
                    require(check.read(name) == expected, f"部件复读失败 {name}")
                    if name in changes:
                        parse(check, name)
            Path(stage).rename(target)  # POSIX permits replacing an empty directory.


def main(argv):
    try:
        if len(argv) >= 2 and argv[0] == "--list":
            with ZipFile(argv[1]) as z:
                order = slide_paths(z)
                pages = list(map(int, argv[2:])) or range(1, len(order) + 1)
                for page in pages:
                    require(1 <= page <= len(order), "页码非法")
                    for sid, obj, ok, name in objects(parse(z, order[page - 1])):
                        print(json.dumps(dict(slide=page, id=sid, name=name, editable=ok,
                                              blocks=[joined(b) for b in blocks(obj)]), ensure_ascii=False))
        else:
            require(len(argv) == 2, "用法 python run.py spec.json outdir 或 python run.py --list 文件 [页码 ...]")
            patch(*argv)
        return 0
    except Exception as exc:
        print(f"未交付，{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
