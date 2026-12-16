"""python slots.py template.pptx plan.json new.pptx. Text slot composer."""

import sys
import json
from pathlib import Path
from pptx import Presentation
from pptx.enum.shapes import PP_PLACEHOLDER as P
from deck import inventory


def compose(template, plan, out):
    if out.exists():
        raise FileExistsError(out)
    p = Presentation(str(template))
    base = inventory(template)
    cfg = json.loads(plan.read_text())
    if not cfg["pages"]:
        raise ValueError("empty plan")
    if len(p.slides):
        if cfg.get("replace_samples") is not True:
            raise ValueError("template contains slides")
        for elem in list(p.slides._sldIdLst):
            p.part.drop_rel(elem.rId)
            p.slides._sldIdLst.remove(elem)
    paths = []
    for row in cfg["pages"]:
        mi, li = row["master"], row["layout"]
        if min(mi, li) < 0:
            raise ValueError("index")
        layout = p.slide_masters[mi].slide_layouts[li]
        if layout.name != row["layout_name"]:
            raise ValueError("wrong layout")
        slide = p.slides.add_slide(layout)
        paths.append(str(layout.part.partname))
        for key, txt in row["slots"].items():
            obj = slide.placeholders[int(key)]
            if (
                obj.placeholder_format.type
                not in (P.TITLE, P.CENTER_TITLE, P.SUBTITLE, P.BODY, P.OBJECT)
                or not txt.strip()
            ):
                raise ValueError("use a semantic text slot")
            obj.text_frame.text = txt
        if row.get("notes"):
            slide.notes_slide.notes_text_frame.text = row["notes"]
    p.save(str(out))
    real = inventory(out)
    if base["size_emu"] != real["size_emu"] or any(
        real["themes"].get(k) != v for k, v in base["themes"].items()
    ):
        raise ValueError("template changed")
    assert paths == [s["layout"] for s in real["slides"]]
    for row, s in zip(cfg["pages"], real["slides"]):
        found = {
            str(o["idx"]): o["text"] for o in s["shapes"] if "idx" in o and "text" in o
        }
        assert all(found[k] == v for k, v in row["slots"].items())
    print(
        "verified text slots, dimensions, theme parts and layout links for",
        len(paths),
        "pages",
    )


if __name__ == "__main__":
    compose(*map(Path, sys.argv[1:]))
