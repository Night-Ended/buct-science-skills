"""python deck.py FILE.pptx [new_review_dir]. Inspect source or actually export and render."""

from pathlib import Path
from pptx import Presentation
from pptx.opc.constants import RELATIONSHIP_TYPE as RT
from pptx.enum.shapes import MSO_SHAPE_TYPE as T
import sys
import subprocess
import tempfile
import json
import zipfile
import hashlib


def shapes(seq):
    for s in seq:
        item = dict(
            id=s.shape_id,
            name=s.name,
            type=str(s.shape_type),
            box=[s.left, s.top, s.width, s.height],
        )
        if s.is_placeholder:
            item.update(
                idx=s.placeholder_format.idx, role=str(s.placeholder_format.type)
            )
        if s.has_text_frame:
            item.update(
                text=s.text,
                runs=[[r.text for r in p.runs] for p in s.text_frame.paragraphs],
            )
        if s.has_table:
            item.update(table=[[c.text for c in r.cells] for r in s.table.rows])
        if s.has_chart:
            item.update(
                chart_part=str(s.chart.part.partname),
                chart=[
                    dict(name=ser.name, values=list(ser.values))
                    for ser in s.chart.series
                ],
            )
        if s.shape_type == T.GROUP:
            item["children"] = list(shapes(s.shapes))
        if s.shape_type == T.PICTURE or s.element.tag.endswith("}pic"):
            item["image_sha256"] = hashlib.sha256(s.image.blob).hexdigest()
        yield item


def inventory(path):
    with zipfile.ZipFile(path) as z:
        if z.testzip():
            raise ValueError("damaged pptx")
        links = theme_links(z)
        from xml.etree import ElementTree as ET
        import posixpath
        note_masters = []
        for rel in ET.fromstring(z.read("ppt/_rels/presentation.xml.rels")):
            if rel.get("Type","").endswith("/notesMaster"):
                part=posixpath.normpath(posixpath.join("ppt",rel.get("Target"))).lstrip("/")
                if ET.fromstring(z.read(part)).tag.rsplit("}",1)[-1]=="notesMaster":
                    note_masters.append(part)
        themes = {
            f: hashlib.sha256(z.read(f)).hexdigest()
            for f in z.namelist()
            if f.startswith("ppt/theme/") and f.endswith(".xml")
        }
    p = Presentation(str(path))
    masters = [
        [
            dict(
                name=layout.name,
                part=str(layout.part.partname),
                slots=list(shapes(layout.placeholders)),
            )
            for layout in m.slide_layouts
        ]
        for m in p.slide_masters
    ]
    slides = [
        dict(
            number=i + 1,
            slide_id=s.slide_id,
            master=str(s.slide_layout.slide_master.part.partname),
            theme=str(
                s.slide_layout.slide_master.part.part_related_by(RT.THEME).partname
            ),
            layout=str(s.slide_layout.part.partname),
            shapes=list(shapes(s.shapes)),
            notes=s.notes_slide.notes_text_frame.text
            if s.has_notes_slide and s.notes_slide.notes_text_frame
            else "",
        )
        for i, s in enumerate(p.slides)
    ]
    return dict(
        size_emu=[p.slide_width, p.slide_height],
        masters=masters,
        themes=themes, theme_links=links, note_masters=note_masters,
        slides=slides,
    )


def note_addition(template, base, report):
    """A first speaker note may create a notes master with a private theme."""
    extra = set(report["themes"]) - set(base["themes"])
    if not extra:
        return []
    if len(extra)!=1 or any(x in report["themes"] and report["themes"][x]!=h
                           for x,h in base["themes"].items()):
        raise ValueError("inspect added or replaced themes")
    with zipfile.ZipFile(template) as old:
        if any(n.startswith("ppt/notesMasters/") for n in old.namelist()):
            raise ValueError("unexpected extra theme with an existing notes master")
    target, = extra
    refs = report.get("theme_links", {})
    incoming = refs.get(target, [])
    if len(incoming)!=1 or not incoming[0].startswith("ppt/notesMasters/") or not incoming[0].endswith(".xml"):
        raise ValueError("new theme is not exclusive to a notes master")
    if report.get("note_masters")!=incoming:
        raise ValueError("unlinked notes master")
    if any(x["theme"].lstrip("/") == target for x in report["slides"]):
        raise ValueError("slide uses an extra theme")
    return [target]


def theme_links(z):
    from xml.etree import ElementTree as ET
    import posixpath
    links = {}
    for f in z.namelist():
        if "/_rels/" not in f or not f.endswith(".rels"):
            continue
        path,name = f.rsplit("/_rels/",1)
        owner = path+"/"+name[:-5]
        for r in ET.fromstring(z.read(f)):
            if r.get("Type","").endswith("/theme"):
                if r.get("TargetMode")=="External":
                    raise ValueError("external theme")
                dest=posixpath.normpath(posixpath.join(path,r.get("Target"))).lstrip("/")
                links.setdefault(dest,[]).append(owner)
    return {x:sorted(v) for x,v in links.items()}


def check_template(template, report):
    """Verify geometry, layout slots, and theme bytes after saving a new deck."""
    base = inventory(template)
    added = note_addition(template,base,report)
    for item,h in base["themes"].items():
        if report["themes"].get(item)!=h or report["theme_links"].get(item)!=base["theme_links"].get(item):
            raise ValueError("changed template theme or owner: "+item)
    for key in ("size_emu", "masters"):
        if base[key] != report[key]:
            raise ValueError("inspect changed template " + key)
    return dict(notes_themes_added=added, renderer=report["renderer"], fonts=[s["fonts"] for s in report["slides"]],
                size_emu=report["size_emu"], themes=report["themes"],
                layout_parts=[s["layout"] for s in report["slides"]])


def check_destination(folder):
    for name in ("proof", "evidence", "result.json", "presentation.pptx", "presentation.pdf"):
        p = folder / name
        if p.exists() or p.is_symlink():
            raise FileExistsError("use a fresh output directory: " + name)


def review(path, out):
    import fitz

    path = Path(path).resolve()
    out = Path(out).resolve()
    audit = inventory(path)
    out.mkdir(exist_ok=False)
    with tempfile.TemporaryDirectory() as td:
        subprocess.run(
            [
                "soffice",
                "-env:UserInstallation=" + Path(td).as_uri(),
                "--headless",
                "--convert-to",
                "pdf",
                "--outdir",
                str(out),
                str(path),
            ],
            check=True,
            timeout=100,
            capture_output=True,
        )
    pdf_path = out / (path.stem + ".pdf")
    audit.update(
        source_sha256=checksum(path),
        pdf_sha256=checksum(pdf_path),
        renderer=subprocess.check_output(["soffice", "--version"], text=True).strip(),
    )
    with fitz.open(pdf_path) as pdf:
        if len(pdf) != len(audit["slides"]):
            raise ValueError("slide and PDF counts differ, check hidden pages")
        for page, s in zip(pdf, audit["slides"]):
            page.get_pixmap(matrix=fitz.Matrix(1.3, 1.3), alpha=False).save(
                out / ("page-%03d.png" % s["number"])
            )
            r = page.rect
            spans = [
                sp
                for b in page.get_text("dict", flags=0)["blocks"]
                for line in b.get("lines", [])
                for sp in line["spans"]
                if sp["text"].strip()
            ]
            s.update(
                fonts=sorted({sp["font"] for sp in spans}),
                min_pt=min((round(sp["size"], 1) for sp in spans), default=None),
                raster_sha256=pixel_hash(page),
                pdf_size=[r.width, r.height],
                pdf_text=page.get_text(),
                edge_words=[
                    w[:5]
                    for w in page.get_text("words")
                    if min(w[0], w[1], r.width - w[2], r.height - w[3]) < 4
                ],
            )
            s["review"] = []
            for obj in s["shapes"]:
                x, y, w, h = obj["box"]
                if None in [x, y, w, h]:
                    continue
                W, H = audit["size_emu"]
                if min(x, y, W - x - w, H - y - h) < -12700:
                    s["review"].append([obj["id"], "outside slide"])
                if any(
                    "".join(t.split()) not in "".join(s["pdf_text"].split())
                    for t in obj.get("text", "").splitlines()
                ):
                    s["review"].append([obj["id"], "check rendered text"])
            check_boxes(s, page)
    (out / "review.json").write_text(json.dumps(audit, ensure_ascii=False, indent=2))
    return audit


def checksum(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def pixel_hash(page):
    import fitz

    pix = page.get_pixmap(matrix=fitz.Matrix(1.3, 1.3), alpha=False)
    key = f"{pix.width}x{pix.height}:".encode()
    return hashlib.sha256(key + pix.samples).hexdigest()


def check_boxes(slide, page):
    import fitz

    boxes = []

    def compact(s):
        return "".join(s.split())

    for o in slide["shapes"]:
        if None in o["box"] or not any(
            o.get(k) for k in ("text", "table", "chart", "image_sha256")
        ):
            continue
        x, y, w, h = (n / 12700 for n in o["box"])
        rect = fitz.Rect(x, y, x + w, y + h)
        for k, other in boxes:
            intersection = rect & other
            if intersection.width * intersection.height > 0.025 * min(
                w * h, other.width * other.height
            ):
                slide["review"].append([k, o["id"], "inspect overlap"])
        boxes.append((o["id"], rect))
        txt = compact(page.get_text(clip=rect + (-3, -3, 3, 3)))
        lines = o.get("text", "").splitlines() + [
            c for row in o.get("table", []) for c in row
        ]
        for line in lines:
            if compact(line) not in txt:
                slide["review"].append(
                    [o["id"], "text outside box or interleaved", line[:60]]
                )


def pair(source, pdf_path):
    """Compare the supplied export to a fresh rendering, page by page."""
    import fitz

    with tempfile.TemporaryDirectory() as tmp:
        audit = review(source, Path(tmp) / "fresh")
        with fitz.open(pdf_path) as pdf:
            if not pdf.is_pdf or len(pdf) != len(audit["slides"]):
                raise ValueError("wrong export or slide count")
            for page, row in zip(pdf, audit["slides"]):
                if (
                    pixel_hash(page) != row["raster_sha256"]
                    or page.get_text() != row["pdf_text"]
                ):
                    raise ValueError(
                        f"export disagrees on page {page.number + 1}: pixels={pixel_hash(page) == row['raster_sha256']}, text={page.get_text() == row['pdf_text']}"
                    )
    return dict(
        source=checksum(source),
        export=checksum(pdf_path),
        pages=[r["raster_sha256"] for r in audit["slides"]],
    )


if __name__ == "__main__":
    if sys.argv[1] == "pair":
        print(json.dumps(pair(*sys.argv[2:])))
    elif len(sys.argv) == 2:
        print(json.dumps(inventory(sys.argv[1]), ensure_ascii=False))
    else:
        for s in review(*sys.argv[1:])["slides"]:
            print(s["number"], s["review"], len(s["edge_words"]))
