"""python deck.py FILE.pptx [new_review_dir]. Inspect source or actually export and render."""

from pathlib import Path
from pptx import Presentation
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
                chart=[
                    dict(name=ser.name, values=list(ser.values))
                    for ser in s.chart.series
                ]
            )
        if s.shape_type == T.GROUP:
            item["children"] = list(shapes(s.shapes))
        if s.shape_type == T.PICTURE:
            item["image_sha256"] = hashlib.sha256(s.image.blob).hexdigest()
        yield item


def inventory(path):
    with zipfile.ZipFile(path) as z:
        if z.testzip():
            raise ValueError("damaged pptx")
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
        themes=themes,
        slides=slides,
    )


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
    with fitz.open(out / (path.stem + ".pdf")) as pdf:
        if len(pdf) != len(audit["slides"]):
            raise ValueError("slide and PDF counts differ, check hidden pages")
        for page, s in zip(pdf, audit["slides"]):
            page.get_pixmap(matrix=fitz.Matrix(1.3, 1.3), alpha=False).save(
                out / ("page-%03d.png" % s["number"])
            )
            r = page.rect
            s.update(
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
                if obj.get("text") and "".join(obj["text"].split()) not in "".join(
                    s["pdf_text"].split()
                ):
                    s["review"].append([obj["id"], "check rendered text"])
    (out / "review.json").write_text(json.dumps(audit, ensure_ascii=False, indent=2))
    return audit


if __name__ == "__main__":
    if len(sys.argv) == 2:
        print(json.dumps(inventory(sys.argv[1]), ensure_ascii=False))
    else:
        for s in review(*sys.argv[1:])["slides"]:
            print(s["number"], s["review"], len(s["edge_words"]))
