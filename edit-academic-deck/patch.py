"""python patch.py original.pptx changes.json new.pptx"""

import json
import sys
from pathlib import Path
from pptx import Presentation
from deck import inventory


def edit(src, changes, out):
    if out.exists():
        raise FileExistsError(out)
    expected = inventory(src)
    p = Presentation(str(src))
    seen = set()
    for r in json.loads(changes.read_text()):
        i = r["page"] - 1
        k = r["shape"]
        a, b = r["paragraph"], r["run"]
        key = (i, k, a, b)
        if min(i, a, b) < 0 or key in seen:
            raise ValueError("invalid or duplicate target")
        seen.add(key)
        slide = p.slides[i]
        (shape,) = [s for s in slide.shapes if s.shape_id == k]
        (target,) = [s for s in expected["slides"][i]["shapes"] if s["id"] == k]
        run = shape.text_frame.paragraphs[a].runs[b]
        if (
            run.text != r["before"]
            or not r["before"]
            or any(c in r["after"] for c in "\r\n\v")
        ):
            raise ValueError("recheck run")
        run.text = r["after"]
        target["runs"][a][b] = r["after"]
        target["text"] = shape.text
    p.save(str(out))
    if inventory(out) != expected:
        raise ValueError("unexpected difference; inspect before publishing")
    print("verified inventory after", len(seen), "targeted changes")


if __name__ == "__main__":
    edit(*map(Path, sys.argv[1:]))
