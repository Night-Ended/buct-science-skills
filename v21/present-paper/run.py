"""Build the verified, single-content-layout subset. No network or renderer."""
import collections.abc
import json
import re
import sys
from decimal import Decimal
from io import BytesIO
from pathlib import Path

from pptx import Presentation
from pptx.enum.shapes import PP_PLACEHOLDER as PH


def compact(s):
    return "".join(s.split())


# Numbers are indivisible tokens. All other non-space characters stay searchable.
TOKEN = re.compile(
    r"(?:[+＋−－±-]\s*)?(?:\d+(?:[.,．]\d+)*|[.．]\d+)"
    r"(?:[eE]\s*[+＋−－-]?\s*\d+)?|\S"
)


def edges(text):
    # '1' marks a legal cut between compacted characters.
    # 1 23 -> 1101, 123 -> 1001. Signs and decimals stay inside one token.
    return "1" + "".join("0" * (len(compact(m[0])) - 1) + "1"
                         for m in TOKEN.finditer(text))


def locate(text, quote):
    """First intact hit and its multiplicity, or first rejected numeric cut."""
    flat, needle = compact(text), compact(quote)
    if not needle or needle not in flat:
        return None, ""
    offsets = [i for i, char in enumerate(text) if not char.isspace()]
    actual, wanted = edges(text), edges(quote)
    match, rejected = None, ""
    pos = flat.find(needle)
    while pos >= 0:
        stop = pos + len(needle)
        a, b = offsets[pos], offsets[stop - 1] + 1
        # Inspect adjacency on the original page, not on compressed text:
        # an attached multiplier or unit can change the magnitude.
        left, right = text[max(0, a-1):a], text[b:b+1]
        def attached(c):
            return c in {"%", "‰", "％", "°", "µ", "μ", "×", "_"} or (
                c.isascii() and c.isalpha())
        truncated = ((needle[-1].isdigit() and attached(right))
                     or (needle[0].isdigit() and attached(left)))
        # Check spaced scientific notation and multi-letter unit suffixes.
        if needle[-1].isdigit() and re.match(
                r"[⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻^]|\s*[×·]\s*10\s*(?:\^|[⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻])", text[b:]):
            truncated = True
        if (re.search(r"\d[A-Za-zμµ°Ω]+$", needle)
                and re.match(r"[A-Za-z0-9μµΩ⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻^]|[/·][A-Za-zμµΩ]", text[b:])):
            truncated = True
        if actual[pos:stop + 1] == wanted and not truncated:
            if match is None:
                match = dict(start=a, end=b, line=text.count("\n", 0, a) + 1,
                             end_line=text.count("\n", 0, b) + 1, count=0)
            match["count"] += 1
        elif not rejected:
            line = text.count("\n", 0, offsets[pos]) + 1
            rejected = f"；提取文本第 {line} 行字符偏移 {offsets[pos]} 处数值边界不符"
        pos = flat.find(needle, pos + 1)
    return match, rejected if match is None else ""


def read_pages(path, requested=None):
    """One-based physical pages. Read only cited pages when building."""
    def select(n):
        pages = range(1, n + 1) if requested is None else sorted(set(requested))
        for p in pages:
            if not 1 <= p <= n:
                raise ValueError(f"PDF 物理页 {p} 不存在，共 {n} 页")
        return pages

    try:
        import pymupdf as pdf
    except ImportError:
        try:
            import fitz as pdf
        except ImportError:
            from pypdf import PdfReader
            with path.open("rb") as f:
                doc = PdfReader(f)
                return {p: doc.pages[p - 1].extract_text() or ""
                        for p in select(len(doc.pages))}
    with pdf.open(str(path)) as doc:
        return {p: doc[p - 1].get_text("text") for p in select(len(doc))}


def check(ok, message):
    if not ok:
        raise ValueError(message)


def duration(x):
    check(type(x) in (int, float) and 0 < x < float("inf"), "时间须为正的有限秒数")
    return Decimal(str(x))


def validate(spec, paper):
    rows = spec["slides"]
    check(isinstance(rows, list) and rows, "slides 须为非空数组")
    for i, row in enumerate(rows, 1):
        check(type(row["page"]) is int and row["page"] > 0,
              f"幻灯片 {i} 的 page 须为从 1 开始的整数")
        check(type(row["layout"]) is int and row["layout"] >= 0,
              f"幻灯片 {i} 的 layout 须为从 0 开始的整数")
        check(isinstance(row["body"], list) and row["body"], f"幻灯片 {i} 缺正文数组")
        for s in [row["title"], row["quote"], row["note"], *row["body"]]:
            check(isinstance(s, str) and compact(s), f"幻灯片 {i} 有空白或非文本字段")
    used = sum(duration(row["seconds"]) for row in rows)
    check(used == duration(spec["total"]), f"逐页合计 {used} 秒，与 total 不符")
    pages = read_pages(paper, [r["page"] for r in rows])
    verified = []
    for i, row in enumerate(rows, 1):
        p = row["page"]
        hit, reason = locate(pages[p], row["quote"])
        check(hit, f"幻灯片 {i} 在 PDF 物理页 {p} 未命中完整短引{reason}，请复查原页")
        verified.append(dict(row, match=hit))
    return verified


def placeholder(slide, types, label, i):
    found = [s for s in slide.placeholders
             if s.has_text_frame and s.placeholder_format.type in types]
    check(len(found) == 1, f"幻灯片 {i} 有 {len(found)} 个{label}候选，请按版式手工定位")
    return found[0]


def frames(slide, i):
    title = placeholder(slide, (PH.TITLE, PH.CENTER_TITLE), "标题", i)
    body = placeholder(slide, (PH.BODY, PH.OBJECT), "正文", i)
    note = slide.notes_slide.notes_text_frame
    check(note is not None, f"幻灯片 {i} 无可写备注框")
    return title, body, note


def texts(row):
    note = (f'{row["note"]}\n\n{row["seconds"]} 秒 | {row["paper"]} '
            f'PDF p.{row["page"]}\n“{row["quote"]}”')
    return row["title"], "\n".join(row["body"]), note


def build(spec_path, out):
    spec_path, out = Path(spec_path), Path(out)
    check(not out.is_symlink(), "输出不能是链接")
    check(not out.exists() or (out.is_dir() and not any(out.iterdir())),
          "请提供新目录或已有空目录，旧件不覆盖")
    spec = json.loads(spec_path.read_text(encoding="utf-8-sig"))
    paper = spec_path.parent / spec["paper"]
    rows = validate(spec, paper)
    deck = Presentation(str(spec_path.parent / spec["template"]))
    check(not len(deck.slides), "模板含样页，请在副本中依工单复用或处理样页")
    mapping = []
    for i, row in enumerate(rows, 1):
        k = row["layout"]
        check(k < len(deck.slide_layouts), f"幻灯片 {i} 的版式 {k} 不存在")
        slide = deck.slides.add_slide(deck.slide_layouts[k])
        item = dict(row, slide=i, paper=paper.name)
        for shape, value in zip(frames(slide, i), texts(item)):
            shape.text = value
        mapping.append(item)

    buf = BytesIO()
    deck.save(buf)
    buf.seek(0)
    saved = Presentation(buf)
    check(len(saved.slides) == len(rows), "回读页数异常")
    for i, (slide, item) in enumerate(zip(saved.slides, mapping), 1):
        check(slide.slide_layout == saved.slide_layouts[item["layout"]],
              f"幻灯片 {i} 回读版式异常")
        check(tuple(s.text for s in frames(slide, i)) == texts(item),
              f"幻灯片 {i} 回读文字或备注异常，请检查控制字符")
    manifest = json.dumps(mapping, ensure_ascii=False, indent=2).encode("utf-8")
    out.mkdir(parents=True, exist_ok=True)
    with (out / "map.json").open("xb") as f:
        f.write(manifest)
    with (out / "deck.pptx").open("xb") as f:
        f.write(buf.getvalue())
    print(f'已回读 PPTX，共 {len(rows)} 页，{spec["total"]} 秒。尚需对照原文审意并渲染。')


def review_export(map_path, exported_pdf):
    """Flag missing strings after real export. Always inspect visuals separately."""
    rows = json.loads(Path(map_path).read_text(encoding="utf-8"))
    pages = read_pages(Path(exported_pdf))
    check(len(pages) == len(rows), f"导出 {len(pages)} 页，预期 {len(rows)} 页")
    issues = []
    for i, row in enumerate(rows, 1):
        visible = pages[i]
        for line in [row["title"], *row["body"]]:
            if not locate(visible, line)[0]:
                issues.append((i, line))
    return issues


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("用法 python run.py spec.json outdir")
    try:
        build(*sys.argv[1:])
    except Exception as exc:
        sys.exit(f"未完成：{type(exc).__name__} {exc}")
