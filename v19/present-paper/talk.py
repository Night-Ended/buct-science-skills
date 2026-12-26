"""Build text-led evidence slides from a reviewed plan. Reopen and verify all visible rows."""

import json
from io import BytesIO
import fitz
import re
import hashlib
import sys
from pathlib import Path

from pptx import Presentation
from pptx.enum.shapes import PP_PLACEHOLDER as PH
from pptx.util import Pt
from pptx.oxml.xmlchemy import OxmlElement

from contract import parse, digest
from deck import review
import notes
from paper import extract, require, norm, exhibit


def add_figure(pdf, blocks, slide, spec):
    """Clip a source panel with its printed caption. No invented redraw."""
    row = blocks[spec["caption"]]
    label = norm(spec["label"])
    require(
        re.fullmatch(
            r"(?i)(?:supplementary )?(?:fig(?:ure)?\.?|图)\s*S?\d+[a-z]?", label
        )
        and re.match(re.escape(label) + r"(?![A-Za-z0-9]|\.\d)", norm(row["text"])),
        "figure label does not match",
    )
    require(spec["page"] == row["page"], "caption page")
    slot = slide.placeholders[spec["slot"]]
    require(
        slot.placeholder_format.type in (PH.PICTURE, PH.OBJECT) and not slot.text,
        "image slot",
    )
    with fitz.open(pdf) as doc:
        page = doc[row["page"] - 1]
        clip = fitz.Rect(spec["clip"])
        require(
            page.rect.contains(clip)
            and clip.contains(fitz.Rect(row["bbox"]))
            and 0
            < clip.width * clip.height
            < page.rect.width * page.rect.height * 0.95,
            "figure crop",
        )
        graphics = [fitz.Rect(o["bbox"]) for o in page.get_image_info()]
        graphics.extend(o["rect"] for o in page.get_drawings())
        selected = [box for box in graphics if clip.intersects(box)]
        require(
            selected and all((clip + (-1, -1, 1, 1)).contains(box) for box in selected),
            "empty crop or cut graphic; inspect panel",
        )
        pix = page.get_pixmap(clip=clip, matrix=fitz.Matrix(2, 2), alpha=False)
    scale = min(slot.width / pix.width, slot.height / pix.height)
    w, h = int(pix.width * scale), int(pix.height * scale)
    blob = pix.tobytes("png")
    picture = slide.shapes.add_picture(
        BytesIO(blob),
        slot.left + (slot.width - w) // 2,
        slot.top + (slot.height - h) // 2,
        w,
        h,
    )
    slot._replace_placeholder_with(picture.element)
    return dict(**spec, image_sha256=hashlib.sha256(blob).hexdigest())


def build(pdf, template, plan, dest):
    dest.mkdir(exist_ok=False)
    cfg = parse(plan)
    require(not any("table" in s for s in cfg["slides"]), "for native table plans use compact.py or prepare a reviewed custom table")
    blocks = extract(pdf, dest / "blocks.json", plan)
    book = Presentation(str(template))
    if len(book.slides):
        require(cfg.get("replace_samples") is True, "template has sample slides")
        for ref in list(book.slides._sldIdLst):
            book.part.drop_rel(ref.rId)
            book.slides._sldIdLst.remove(ref)
    proof = []
    for s in cfg["slides"]:
        layout = book.slide_masters[s["master"]].slide_layouts[s["layout"]]
        require(layout.name == s["layout_name"], "layout name")
        slide = book.slides.add_slide(layout)
        title, body = [slide.placeholders[k] for k in s["slots"]]
        require(
            title.placeholder_format.type in (PH.TITLE, PH.CENTER_TITLE)
            and body.placeholder_format.type in (PH.OBJECT, PH.BODY, PH.SUBTITLE),
            "slot roles",
        )
        require(s["notes"].strip() and s["title"].strip(), "title and oral explanation")
        title.text = s["title"]
        if "title_pt" in s:
            require(s["title_pt"] >= 22, "small title")
            for p in title.text_frame.paragraphs:
                p.font.size = Pt(s["title_pt"])
        refs, visible = [], []
        for i, c in enumerate(s["claims"]):
            b = blocks[c["block"]]
            ref = "p. " + str(b["page"])
            if "exhibit" in c:
                pages = exhibit(c, blocks)
                ref = c["exhibit"]["label"] + " / " + ref
                if len(pages) > 1:
                    ref = c["exhibit"]["label"] + f" / pp. {pages[0]}-{pages[-1]}"
            refs.append(dict(**c, source=ref, bbox=b["bbox"]))
            line = (
                c["claim"]
                if s.get("group_sources") and "exhibit" in c
                else c["claim"] + "  (" + ref.replace(" ", "\u00a0") + ")"
            )
            visible.append(line)
            p = body.text_frame.add_paragraph() if i else body.text_frame.paragraphs[0]
            p.text = line
            if "body_pt" in s:
                require(s["body_pt"] >= 18, "small body")
                p.font.size = Pt(s["body_pt"])
        figure = (
            add_figure(pdf, blocks, slide, s["figure"]) if s.get("figure") else None
        )
        if s.get("group_sources"):
            sources = list(dict.fromkeys(r["source"] for r in refs if "exhibit" in r))
            if figure:
                sources.append(figure["label"] + " / p. " + str(figure["page"]))
            if sources:
                p = body.text_frame.add_paragraph()
                p.text = "  ·  ".join(label.replace(" ", "\u00a0") for label in sources)
                p.font.size = Pt(18)
                p.space_before = Pt(18)
                props = p._p.get_or_add_pPr()
                props.set("marL", "0")
                props.set("indent", "0")
                props.insert_element_before(
                    OxmlElement("a:buNone"), "a:tabLst", "a:defRPr", "a:extLst"
                )
                visible.append(p.text)
        slide.notes_slide.notes_text_frame.text = s["notes"]
        proof.append(
            dict(
                page=s["page"],
                title=s["title"],
                seconds=s["seconds"],
                notes=s["notes"],
                note_audit=notes.verify(s,blocks),
                visible=visible,
                claims=refs,
                figure=figure,
                nonclaim_reason=s.get("nonclaim_reason"),
            )
        )
    file = dest / "presentation.pptx"
    book.save(str(file))
    audit = review(file, dest / "proof")
    require(len(audit["slides"]) == len(proof), "count")

    def compact(s):
        return "".join(norm(s).split())

    for row, real in zip(proof, audit["slides"]):
        require(row["notes"] == real["notes"], "notes changed")
        for line in [row["title"], *row["visible"]]:
            require(
                compact(line) in compact(real["pdf_text"]), "render mismatch " + line
            )
        if row["figure"]:
            require(
                row["figure"]["image_sha256"]
                in [o.get("image_sha256") for o in real["shapes"]],
                "figure disappeared",
            )
        row["review"] = real["review"]
    scans = parse(dest / "blocks.json")["pages_without_text"]
    pending = [r["page"] for r in proof if r["note_audit"]["status"]!="mapped"]
    for row in proof:
        row["note_labels"] = notes.labels(pdf,row["note_audit"]) if row["page"] not in pending else []
    result = dict(
        status="partial" if pending else "mapped",
        missing_note_pages=pending,
        paper=digest(pdf),
        template=digest(template),
        plan=digest(plan),
        source=digest(file),
        pdf=audit["pdf_sha256"],
        content_map=proof,
        unread_pages=scans,
        manual_review=["title", "notes", "scope", "graphics", "OCR"],
    )
    (dest / "map.json").write_text(json.dumps(result, ensure_ascii=False, indent=2))
    return result


if __name__ == "__main__":
    build(*map(Path, sys.argv[1:]))
