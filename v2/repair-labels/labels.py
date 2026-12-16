"""python labels.py image.png edits.json new_dir. Flat regions only, explicit review required."""

import json
import sys
import shutil
import subprocess
import io
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont, ImageChops


def readback(im, lang):
    if not shutil.which("tesseract"):
        return None
    data = io.BytesIO()
    im.save(data, format="PNG")
    try:
        r = subprocess.run(
            ["tesseract", "stdin", "stdout", "--psm", "6", "-l", lang],
            input=data.getvalue(),
            capture_output=True,
            timeout=10,
        )
    except subprocess.TimeoutExpired:
        return None
    if not r.returncode:
        return r.stdout.decode().strip() or None


def select_font(folder, edit, txt):
    from fontTools.ttLib import TTFont

    candidates = [{"font": edit["font"], "face": edit.get("face", 0)}] + edit.get(
        "allowed_fallbacks", []
    )
    missing = []
    for c in candidates:
        file = folder / c["font"]
        face = c.get("face", 0)
        with TTFont(str(file), fontNumber=face, lazy=True) as font:
            cmap = font.getBestCmap() or {}
            gaps = sorted(
                {
                    ord(ch)
                    for ch in txt
                    if ch not in "\n\r" and cmap.get(ord(ch), ".notdef") == ".notdef"
                }
            )
        if not gaps:
            return file, face, missing
        missing.append(
            {"font": file.name, "face": face, "missing": [f"U+{n:04X}" for n in gaps]}
        )
    raise ValueError("no authorized face covers full label: " + str(missing))


def edit(src, config, out):
    spec = json.loads(config.read_text())
    im = Image.open(src)
    if im.mode not in ("RGB", "RGBA"):
        raise ValueError("make a lossless working copy")
    work = im.copy()
    mask = Image.new("L", im.size)
    records = []
    if not spec["edits"]:
        raise ValueError("empty request")
    for r in spec["edits"]:
        left, t, x, y = box = r["box"]
        w = x - left
        h = y - t
        if (
            not (0 <= left < x <= im.width and 0 <= t < y <= im.height)
            or mask.crop(box).getbbox()
        ):
            raise ValueError("outside or overlapping box")
        if r.get("flat_checked") is not True:
            raise ValueError("inspect for graphics under text")
        patch = Image.new(im.mode, (w, h), r["background"])
        d = ImageDraw.Draw(patch)
        txt = r["text"]
        if not txt.strip() and r.get("delete") is not True:
            raise ValueError("implicit deletion")
        sz = None
        used = None
        if txt.strip():
            file, face, missing = select_font(config.parent, r, txt)
            used = dict(file=file.name, face=face, rejected=missing)
            for sz in range(r["max_px"], r["min_px"] - 1, -1):
                f = ImageFont.truetype(str(file), sz, index=face)
                a, b, c, e = d.multiline_textbbox(
                    (0, 0), txt, font=f, align="center", spacing=2
                )
                if c - a <= w - 4 and e - b <= h - 4:
                    break
            else:
                raise ValueError("reflow or move label within permission")
            d.multiline_text(
                ((w - c + a) // 2 - a, (h - e + b) // 2 - b),
                txt,
                font=f,
                fill=r["color"],
                align="center",
                spacing=2,
            )
        work.paste(patch, box)
        mask.paste(255, box)
        records.append(
            dict(id=r["id"], box=box, expected=txt, font_px=sz, font_choice=used)
        )
    dst = out / "figure.png"
    out.mkdir(exist_ok=False)
    work.save(dst, **{k: im.info[k] for k in ("dpi", "icc_profile") if k in im.info})
    check = Image.open(dst)
    diff = ImageChops.difference(im, check)
    if any(
        ImageChops.multiply(band, ImageChops.invert(mask)).getbbox()
        for band in diff.split()
    ):
        raise ValueError("changed outside edit mask")
    for rec in records:
        crop = check.crop(rec["box"])
        guess = readback(
            crop.resize((crop.width * 3, crop.height * 3), Image.Resampling.LANCZOS),
            spec.get("lang", "eng+chi_sim"),
        )
        rec.update(ocr=guess, exact_ocr=guess == rec["expected"], status="inspect")
    audit = dict(labels=records, outside_changed=0, size=list(im.size))
    (out / "labels_check.json").write_text(
        json.dumps(audit, ensure_ascii=False, indent=2)
    )
    return audit


if __name__ == "__main__":
    print(edit(*map(Path, sys.argv[1:])))
