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


def theme_routes(package):
    """Record actual theme consumers, including slide and notes masters."""
    import posixpath
    from urllib.parse import unquote
    from defusedxml.ElementTree import fromstring
    routes={}
    for rel in package.namelist():
        if not rel.endswith('.rels') or '/_rels/' not in rel:continue
        folder,f=rel.split('/_rels/',1)
        owner=posixpath.join(folder,f[:-5])
        for link in fromstring(package.read(rel)):
            target=posixpath.normpath(posixpath.join(folder,unquote(link.get('Target','')))).lstrip('/')
            if link.get('Type')==RT.THEME or target.startswith('ppt/theme/'):
                if target not in package.namelist() or link.get('TargetMode')=='External':
                    raise ValueError('inspect missing theme part')
                routes.setdefault(target,[]).append([owner,link.get('Type')])
    return {k:sorted(v) for k,v in routes.items()}


def template_parts(z):
    """Preserve source master and layout XML, including background references."""
    from lxml import etree
    parts = {}
    for n in z.namelist():
        if not n.startswith(('ppt/slideMasters/', 'ppt/slideLayouts/')) or not n.endswith(('.xml', '.rels')):
            continue
        if n in parts:
            raise ValueError("duplicate template part: " + n)
        parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
        item = etree.fromstring(z.read(n), parser=parser)
        if item.getroottree().docinfo.doctype:
            raise ValueError("inspect unexpected doctype in " + n)
        data = etree.tostring(item, method='c14n', with_comments=False)
        parts[n] = hashlib.sha256(data).hexdigest()
    if not parts:
        raise ValueError('no template parts to inspect')
    return parts


class _Inventory(dict):
    """A local readback retains its origin for a second independent check."""
    pass


def inventory(path):
    with zipfile.ZipFile(path) as z:
        if z.testzip():
            raise ValueError("damaged pptx")
        refs=theme_routes(z)
        exact=template_parts(z)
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
    snapshot = _Inventory(
        size_emu=[p.slide_width, p.slide_height],
        masters=masters,
        template_parts=exact,
        themes=themes,
        theme_routes=refs,
        slides=slides,
    )
    snapshot.source = Path(path).resolve()
    return snapshot


def verify_template(template, report):
    """Verify geometry, layout slots, and theme bytes after saving a new deck."""
    if isinstance(template, _Inventory):
        base = inventory(template.source)
        if base != template:
            raise ValueError("template inventory changed since inspection")
    else:
        base = inventory(template)
    if isinstance(report, _Inventory) and report != inventory(report.source):
        raise ValueError("output inventory changed since inspection")
    current=report.get('template_parts', {})
    if current != base['template_parts']:
        diff = [n for n in sorted(set(current)|set(base['template_parts']))
                if current.get(n)!=base['template_parts'].get(n)]
        raise ValueError('review changed master/layout XML before release: '+', '.join(diff))
    for name,sha in base['themes'].items():
        if report['themes'].get(name)!=sha or report['theme_routes'].get(name)!=base['theme_routes'].get(name):
            raise ValueError('inspect changed template theme or binding')
    extra=set(report['themes'])-set(base['themes'])
    prior_notes=any(owner.startswith('ppt/notesMasters/') for group in base['theme_routes'].values() for owner,_ in group)
    if extra:
        if len(extra)!=1 or prior_notes:
            raise ValueError('unexpected extra themes')
        targets=report['theme_routes'].get(next(iter(extra)),[])
        import re
        if len(targets)!=1 or targets[0][1]!=RT.THEME or not re.fullmatch(r'ppt/notesMasters/notesMaster[0-9]+\.xml',targets[0][0]):
            raise ValueError('added theme must be exclusive to the new notes master')
    for key in ("size_emu", "masters"):
        if base[key] != report[key]:
            raise ValueError("inspect changed template " + key)
    return {'themes':report['themes'],'bindings':report['theme_routes'],'notes_additions':sorted(extra)}


def check_template(template, report):
    verify_template(template,report)
    return dict(renderer=report["renderer"], fonts=[s["fonts"] for s in report["slides"]],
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
    # Render reports add PDF fields and are not raw inventories.
    audit = dict(inventory(path))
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
