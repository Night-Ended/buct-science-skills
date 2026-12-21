"""Place verified source objects into real template slots. No source-master copy."""

from pathlib import Path
import json
import sys
from copy import deepcopy
from io import BytesIO
import hashlib
import re
import uuid

import fitz
import richtext
import native
from pptx import Presentation
from pptx.enum.shapes import PP_PLACEHOLDER as P, MSO_SHAPE_TYPE as T
from pptx.opc.constants import RELATIONSHIP_TYPE as RT
from pptx.oxml.shapes.graphfrm import CT_GraphicalObjectFrame
from pptx.parts.chart import ChartPart
from pptx.parts.embeddedpackage import EmbeddedXlsxPart
from pptx.util import Pt

from contract import parse, digest
from deck import inventory

TITLE = (P.TITLE, P.CENTER_TITLE)
TEXT = TITLE + (P.BODY, P.SUBTITLE, P.OBJECT)


def require(ok, why):
    if not ok:
        raise ValueError(why)


def one(seq):
    (item,) = seq
    return item


def select(p, row, cfg):
    rejected = []
    for option in [row, *row.get("alternates", [])]:
        m, layout_id = option["master"], option["layout"]
        require(min(m, layout_id) >= 0, "negative layout index")
        try:
            layout = p.slide_masters[m].slide_layouts[layout_id]
        except IndexError:
            rejected.append([m, layout_id, "unavailable"])
            continue
        require(layout.name == option["layout_name"], "wrong layout")
        actual = {
            o.placeholder_format.idx: o.placeholder_format.type
            for o in layout.placeholders
        }
        if len(actual) != len(layout.placeholders):
            rejected.append([m, layout_id, "duplicate placeholder index"])
            continue
        keys = {}
        for key, v in row["slots"].items():
            k = int(option.get("remap", {}).get(key, key))
            typ = actual.get(k)
            kind = v.get("kind", "text") if isinstance(v, dict) else "text"
            allowed = {
                "text": TEXT,
                "title": TITLE,
                "body": (P.BODY, P.SUBTITLE, P.OBJECT),
                "chart": (P.CHART, P.OBJECT),
                "table": (P.TABLE, P.OBJECT),
                "picture": (P.PICTURE, P.OBJECT),
            }[kind]
            if typ not in allowed or k in keys.values():
                break
            keys[key] = k
        else:
            from fixed_fields import compatible
            if compatible(layout,cfg):
                return layout, keys, rejected
        rejected.append([m, layout_id, "slot mismatch"])
    raise ValueError(f"no authorized compatible layout {rejected}")


def fit(obj, text, sizes, probe=False):
    """Conservative estimate, then review actual PDF wrapping before use."""
    f = obj.text_frame
    if not probe:
        f.text = text
    if not sizes:
        return None
    from pptx.enum.text import MSO_AUTO_SIZE
    if not probe:
        f.auto_size=MSO_AUTO_SIZE.NONE
    w = (obj.width - f.margin_left - f.margin_right) / 12700
    h = (obj.height - f.margin_top - f.margin_bottom) / 12700
    title = obj.placeholder_format.type in TITLE
    if not title:
        w -= 32
    for size in sizes:
        require(size >= (22 if title else 18), "readability floor")
        count = 0
        for line in text.splitlines():
            used = 0
            count += 1
            for token in re.findall(r"[A-Za-z0-9./%+_-]+|.", line):
                width = (
                    sum(
                        fitz.get_text_length(c, fontname="hebo", fontsize=size)
                        if c.isascii()
                        else size
                        for c in token
                    )
                    * 1.05
                )
                if width > w:
                    count = 10**6
                    break
                if used + width > w:
                    used = 0
                    count += 1
                used += width
        if count * size * 1.27 <= h:
            if probe:
                return size
            f.word_wrap = True
            for par in f.paragraphs:
                par.font.size = Pt(size)
            return size
    raise ValueError("no fit at permitted sizes; select wider layout or revise copy")


def inherited(slide, cfg, i):
    origin = None
    for kind, label in [
        (P.FOOTER, cfg.get("footer")),
        (P.SLIDE_NUMBER, cfg.get("page_numbers")),
    ]:
        if not label:
            continue
        layout = slide.slide_layout
        flag = "ftr" if kind == P.FOOTER else "sldNum"
        for layer in (layout, layout.slide_master):
            rules = layer._element.xpath("./p:hf")
            require(len(rules) <= 1 and all(r.get(flag, "1") in ("1", "true") for r in rules),
                    f"slide {i}: template disables or conflicts on {flag}")
        from fixed_fields import decoration
        if decoration(layout,kind,label) is not None:
            if kind==P.SLIDE_NUMBER:
                origin='visible-master'
            continue
        base = one(
            ph
            for ph in slide.slide_layout.placeholders
            if ph.placeholder_format.type == kind
        )
        if kind == P.SLIDE_NUMBER:
            el = base.element
            require(not el.xpath(".//a:r|.//a:br|.//a:hlinkClick|.//a:hlinkMouseOver|.//a:t[not(parent::a:fld)]"),
                    f"slide {i}: decorated slide-number placeholder needs review")
            if not el.xpath(".//a:fld"):
                grant=cfg.get("number_grants",{}).get(str(i),{})
                require(grant.get("basis") and grant.get("layout") in (None,layout.name),
                        f"slide {i}: empty number slot, no verified permission for this slide and layout to inherit from master")
        slide.shapes.clone_placeholder(base)
        ph = slide.placeholders[base.placeholder_format.idx]
        if kind == P.FOOTER:
            ph.text = label
        else:
            origin = "layout"
            fields = base.element.xpath(".//a:fld")
            if not fields:
                # An empty number placeholder may inherit only the number field
                # of its own master. Never replace literal text or another field.
                require(label is True and not base.element.xpath(".//a:r|.//a:t|.//a:br"),
                        "review nonempty slide-number placeholder")
                layout = slide.slide_layout
                origin = "master"
                master = layout.slide_master
                parents = [x for x in master.placeholders if x.placeholder_format.type == kind]
                require(len(parents) == 1, "no unique master slide-number placeholder")
                owner = parents[0].element
                require(not owner.xpath(".//a:r|.//a:br|.//a:hlinkClick|.//a:hlinkMouseOver"),
                        "review decorated master number field")
                fields = owner.xpath(".//a:fld")
                # Keep the live number placeholder and the layout's exact bounds.
                # An inherited field with empty local geometry can vanish on export.
                bounds = base.left, base.top, base.width, base.height
                require(all(v is not None for v in bounds) and min(bounds[2:]) > 0,
                        "review missing layout number bounds")
                ph.left, ph.top, ph.width, ph.height = bounds
            require(len(fields) == 1 and fields[0].get("type") == "slidenum"
                    and len(fields[0].xpath("./a:t")) == 1,
                    "missing or conflicting slide-number field")
            field = deepcopy(fields[0])
            field.set("id", "{" + str(uuid.uuid4()).upper() + "}")
            one(field.xpath("./a:t")).text = str(i)
            ph.text_frame.paragraphs[0]._p.insert(0, field)

    return origin


def native_chart(slide, dst, src, info):
    require(src.has_chart, "expected chart")
    old = src.chart.part
    rel = one(old.rels.values())
    require(not rel.is_external and rel.reltype == RT.PACKAGE, "only embedded data")
    key = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
    require(one(old._element.xpath("./c:externalData")).get(key) == rel.rId,
            "invalid source workbook relationship")
    book = old.chart_workbook.xlsx_part
    require(book is not None and str(book.partname).endswith(".xlsx"), "missing XLSX")
    native.unpack_chart(old)
    package = slide.part.package
    clone = ChartPart.load(
        package.next_partname(ChartPart.partname_template),
        old.content_type,
        package,
        old.blob,
    )
    clone.chart_workbook.xlsx_part = EmbeddedXlsxPart.new(book.blob, package)
    ext = one(clone._element.xpath("./c:externalData"))
    require(ext.get(key) == one(clone.rels.values()).rId,
            "invalid output workbook relationship")
    info["chart_sha256"]=hashlib.sha256(clone.blob).hexdigest()
    rid = slide.part.relate_to(clone, RT.CHART)
    frame = CT_GraphicalObjectFrame.new_chart_graphicFrame(
        dst.shape_id, src.name, rid, dst.left, dst.top, dst.width, dst.height
    )
    dst._replace_placeholder_with(frame)
    return hashlib.sha256(book.blob).hexdigest()


def picture_flips(shape):
    nodes = shape.element.xpath("./p:spPr/a:xfrm")
    if not nodes:
        return {}
    node = one(nodes)
    flips = {k: node.get(k) for k in ("flipH", "flipV") if node.get(k) is not None}
    require(all(v in ("1", "0", "true", "false") for v in flips.values()), "invalid reflection")
    return flips


def picture(slide, dst, src):
    require(
        (src.shape_type == T.PICTURE or src.element.tag.endswith("}pic"))
        and not any(
            [src.crop_top, src.crop_left, src.crop_bottom, src.crop_right, src.rotation]
        ),
        "review crop/rotation",
    )
    require(not src.element.xpath("./p:blipFill/a:blip/*[not(self::a:extLst)]|./p:blipFill/a:tile|./p:spPr/a:prstGeom[@prst!='rect']|./p:spPr/a:custGeom"),
            "review image effect, tile or mask")
    flips = picture_flips(src)
    w, h = src.image.size
    scale = min(dst.width / w, dst.height / h)
    W, H = int(w * scale), int(h * scale)
    pic = slide.shapes.add_picture(
        BytesIO(src.image.blob),
        dst.left + (dst.width - W) // 2,
        dst.top + (dst.height - H) // 2,
        W,
        H,
    )
    for k, v in flips.items():
        one(pic.element.xpath("./p:spPr/a:xfrm")).set(k, v)
    dst._replace_placeholder_with(pic.element)
    return hashlib.sha256(src.image.blob).hexdigest()


def compose(template, plan, out):
    if out.exists():
        raise FileExistsError(out)
    p = Presentation(str(template))
    base = inventory(template)
    cfg = parse(plan)
    require(cfg["pages"], "empty plan")
    source = Path(plan).parent / cfg["source"] if cfg.get("source") else None
    old = Presentation(str(source)) if source else None
    if old:
        require(
            [r["source_page"] for r in cfg["pages"]]
            == list(range(1, len(old.slides) + 1)),
            "map every source page once in sequence",
        )
    if len(p.slides):
        require(cfg.get("replace_samples") is True, "template contains slides")
        require(
            not p._element.xpath(".//p:custShowLst|.//*[local-name()='sectionLst']"),
            "inspect sections or shows first",
        )
        for elem in list(p.slides._sldIdLst):
            p.part.drop_rel(elem.rId)
            p.slides._sldIdLst.remove(elem)
    records = []
    for i, row in enumerate(cfg["pages"], 1):
        layout, keys, reasons = select(p, row, cfg)
        slide = p.slides.add_slide(layout)
        try:
            origin = inherited(slide, cfg, i)
        except (ValueError,KeyError,TypeError) as exc:
            raise ValueError(f"slide {i} layout {layout.name!r}: {exc}") from exc
        master = layout.slide_master
        record = dict(
            page=i,
            numbering=origin,
            master=str(master.part.partname),
            layout=str(layout.part.partname),
            theme=str(master.part.part_related_by(RT.THEME).partname),
            slots=[],
            skipped=reasons,
        )
        objects, notes = {}, ""
        if old:
            original = old.slides[i - 1]
            require(
                not original._element.xpath(
                    ".//p:timing|.//p:transition|.//a:hlinkClick|.//a:hlinkHover"
                ),
                "review animation or link first",
            )
            richtext.inspect_slide(original)
            objects = {
                s.shape_id: s
                for s in original.shapes
                if not (s.has_text_frame and not s.text)
            }
            if original.has_notes_slide and original.notes_slide.notes_text_frame:
                notes = original.notes_slide.notes_text_frame.text
                if notes:
                    record["note_runs"] = richtext.read(original.notes_slide.notes_text_frame)
        for key, v in row["slots"].items():
            dst = slide.placeholders[keys[key]]
            require(
                all(n is not None and n > 0 for n in [dst.width, dst.height]),
                "invalid slot area",
            )
            spec = v if isinstance(v, dict) else {"text": v}
            kind = spec.get("kind", "text")
            src = objects.pop(spec["from"]) if "from" in spec else None
            info = dict(idx=keys[key], kind=kind, source=spec.get("from"))
            if kind == "chart":
                info["workbook"] = native_chart(slide, dst, src, info)
                info["series"] = [list(s.values) for s in src.chart.series]
                info["bindings"] = native.unpack_chart(src.chart.part)
            elif kind == "table":
                info["table"] = native.table(slide, dst, src, spec.get("pt"))
            elif kind == "picture":
                info["image"] = picture(slide, dst, src)
                info["flips"] = picture_flips(src)
            else:
                if src is not None:
                    require(src.has_text_frame, "expected a text shape")
                    info["runs"] = richtext.read(src.text_frame)
                text = src.text if src is not None else spec["text"]
                require(text.strip(), "empty slot")
                info["text"] = text
                steps = (
                    "title_steps"
                    if dst.placeholder_format.type in TITLE
                    else "body_steps"
                )
                sizes=cfg.get(steps)
                if spec.get("pt"):
                    require(spec["pt"] in (sizes or []),"unauthorized type size")
                    sizes=[spec["pt"]]
                info["pt"] = fit(dst, text, sizes)
                if "runs" in info:
                    richtext.put(dst.text_frame, text, info["runs"])
                if 'extra_inset_pt' in spec:
                    extra=spec['extra_inset_pt']
                    require(kind=='body' and type(extra) is int and 0<extra<=cfg.get('body_inset_limit_pt',0),'inset outside scope')
                    frame=dst.text_frame
                    before=frame.margin_right
                    require(before+Pt(extra)+frame.margin_left<dst.width,'no usable body width')
                    frame.margin_right=before+Pt(extra)
                    info['inset']={'before_emu':before,'after_emu':frame.margin_right,'reason':'printed quantity split across lines'}
            record["slots"].append(info)
        require(not objects, f"unmapped source objects on {i}: {list(objects)}")
        if old:
            require(row.get("notes", notes) == notes, "source notes mismatch")
        record["notes"] = row.get("notes", notes)
        if record["notes"]:
            frame = slide.notes_slide.notes_text_frame
            frame.text = record["notes"]
            if "note_runs" in record:
                richtext.put(frame, record["notes"], record["note_runs"])
        records.append(record)
    buf = BytesIO()
    p.save(buf)
    real = Presentation(BytesIO(buf.getvalue()))
    require(len(real.slides) == len(records), "page count")
    for slide, r in zip(real.slides, records):
        from fixed_fields import decoration
        if cfg.get("footer") and decoration(slide.slide_layout,P.FOOTER,cfg["footer"]) is None:
            ph = one(
                x for x in slide.placeholders if x.placeholder_format.type == P.FOOTER
            )
            require(ph.text == cfg["footer"], "lost footer")
        if r["numbering"]=="visible-master":
            require(decoration(slide.slide_layout,P.SLIDE_NUMBER) is not None and
                    not slide.element.xpath('.//a:fld[@type="slidenum"]'),"master number readback")
        elif cfg.get("page_numbers"):
            ph = one(
                x
                for x in slide.placeholders
                if x.placeholder_format.type == P.SLIDE_NUMBER
            )
            require(
                one(ph.element.xpath('.//a:fld[@type="slidenum"]/a:t')).text
                == str(r["page"]),
                "slide number field",
            )
        if "note_runs" in r:
            require(richtext.read(slide.notes_slide.notes_text_frame) == r["note_runs"], "notes run readback")
        for o in r["slots"]:
            ph = slide.placeholders[o["idx"]]
            if "text" in o:
                require(ph.text == o["text"], "text readback")
                if "runs" in o:
                    require(richtext.read(ph.text_frame) == o["runs"], "scientific run readback")
            if "image" in o:
                require(picture_flips(ph) == o["flips"], "image orientation")
                require(
                    hashlib.sha256(ph.image.blob).hexdigest() == o["image"],
                    "image readback",
                )
            if "table" in o:
                require(native.cells(ph)==o["table"],"table readback")
            if "workbook" in o:
                require(hashlib.sha256(ph.chart.part.blob).hexdigest()==o["chart_sha256"],"chart XML changed on reopen")
                require(native.unpack_chart(ph.chart.part)==o["bindings"],"chart reference readback")
                if ph.chart.value_axis.has_title:
                    o["value_axis_title"]=ph.chart.value_axis.axis_title.text_frame.text
                blob = ph.chart.part.chart_workbook.xlsx_part.blob
                require(
                    hashlib.sha256(blob).hexdigest() == o["workbook"]
                    and [list(s.values) for s in ph.chart.series] == o["series"],
                    "chart readback",
                )
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td) / "readback.pptx"
        tmp.write_bytes(buf.getvalue())
        inv = inventory(tmp)
    require(
        inv["size_emu"] == base["size_emu"]
        and all(inv["themes"].get(k) == v for k, v in base["themes"].items()),
        "template theme or size changed",
    )
    for row, actual in zip(records, inv["slides"]):
        require(
            all(row[k] == actual[k] for k in ["theme", "master", "layout", "notes"]),
            "chain or notes",
        )
    with out.open("xb") as f:
        f.write(buf.getvalue())
    audit = dict(
        template=digest(template),
        source=digest(source) if source else None,
        output=digest(out),
        pages=records,
    )
    print(json.dumps(audit, ensure_ascii=False))
    return audit


if __name__ == "__main__":
    compose(*map(Path, sys.argv[1:]))
