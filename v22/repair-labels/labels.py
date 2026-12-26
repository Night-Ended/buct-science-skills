"""Render only verified flat regions. Python labels.py source.png plan.json new_dir."""
import hashlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import unicodedata

from PIL import Image, ImageChops, ImageDraw, ImageFont
from fontTools.ttLib import TTFont
from contract import parse, digest


def readback(im, lang):
    if not shutil.which("tesseract"):
        return None
    data = io.BytesIO()
    im.resize((im.width * 3, im.height * 3), Image.Resampling.LANCZOS).save(data, format="PNG")
    try:
        p = subprocess.run(["tesseract", "stdin", "stdout", "--psm", "6", "-l", lang],
                           input=data.getvalue(), capture_output=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if not p.returncode:
        return p.stdout.decode().strip() or None


def index_rows(rows):
    by_id = {r["id"]: r for r in rows}
    if not rows or len(rows) != len(by_id):
        raise ValueError("empty or duplicate target")
    return by_id


def face_id(c, folder):
    path = (folder / c["font"]).resolve(strict=True)
    face = c.get("face", 0)
    if type(face) is not int or face < 0:
        raise ValueError("font face")
    if "sha256" in c and digest(path) != c["sha256"]:
        raise ValueError("font file differs")
    return path, face


def fonts_for(r, target, folder):
    choices = [face_id(c, folder) for c in [r, *r.get("allowed_fallbacks", [])]]
    if target is not None:
        allowed = [face_id(c, folder) for c in target["fonts"]]
        if not allowed or choices[0] != allowed[0] or not set(choices) <= set(allowed):
            raise ValueError("unapproved font or primary face")
        if r.get("allow_runs", False) is not False and (r["allow_runs"] is not True or target.get("allow_runs") is not True):
            raise ValueError("no approval to mix faces")
    chars = set(r["text"]) - {"\n"}
    if any(unicodedata.combining(c) or unicodedata.category(c) in ("Mc", "Mn", "Cf") for c in chars):
        raise ValueError("review complex shaping")
    gaps, maps = [], []
    for file, face in choices:
        with TTFont(str(file), fontNumber=face, lazy=True) as f:
            cmap = f.getBestCmap() or {}
            have = {c for c in chars if cmap.get(ord(c), ".notdef") != ".notdef"}
        if have == chars:
            return [((file, face), chars)], gaps
        maps.append(((file, face), have))
        gaps.append(dict(font=file.name, face=face, missing=sorted(f"U+{ord(c):04X}" for c in chars-have)))
    if r.get("allow_runs") is not True or not chars <= set.union(*(m for _, m in maps)):
        raise ValueError("no authorized coverage " + str(gaps))
    return maps, gaps


def typeset(r, target, folder, patch):
    text = r["text"]
    if not text.strip():
        if text or r.get("delete") is not True:
            raise ValueError("implicit deletion")
        return dict(font_px=None, font_choice=None, lines=[])
    if r.get("delete", False) is not False:
        raise ValueError("conflicting deletion")
    if r.get("measure") is True:
        from ink import compose
        if not target or target.get("measure") is not True:
            raise ValueError("confirm measured layout")
        choices=[face_id(c,folder) for c in [r,*r.get("allowed_fallbacks",[])]]
        if choices!=[face_id(c,folder) for c in target["fonts"]]:
            raise ValueError("font permission differs")
        for opt in ("wrap","allow_runs","padding","old_color"):
            if r.get(opt)!=target.get(opt):
                raise ValueError("confirm "+opt)
        return compose(patch,r,choices,digest)
    layouts = [text.split("\n"), *r.get("layouts", [])]
    for lines in layouts:
        if (not isinstance(lines, list) or not lines or any(not s.strip() for s in lines)
                or (lines != layouts[0] and ("\n" in text or "".join(lines) != text))):
            raise ValueError("line breaks changed the text")
    choices, gaps = fonts_for(r, target, folder)
    if not 1 <= r["min_px"] <= r["max_px"] <= 2048:
        raise ValueError("size")
    align = r.get("align", "center")
    pad = r.get("padding", 3)
    if type(pad) is not int or pad < 2:
        raise ValueError("padding")
    for size in range(r["max_px"], r["min_px"] - 1, -1):
        fonts = [ImageFont.truetype(str(file), size, index=face) for (file, face), _ in choices]
        spacing = max(2, round(size * .22))
        for lines in layouts:
            rows = []
            for line in lines:
                runs = []
                for ch in line:
                    i = next(i for i, (_, have) in enumerate(choices) if ch in have)
                    if not runs or i != runs[-1][0]:
                        runs.append([i, ""])
                    runs[-1][1] += ch
                x, spans, bounds = 0, [], []
                for i, s in runs:
                    font = fonts[i]
                    l, t, right, b = font.getbbox(s, anchor="ls")
                    bounds.append((round(x)+l, t, round(x)+right, b))
                    spans.append((round(x), i, s))
                    x += font.getlength(s)
                left, top, right, bot = [fn(p) for fn, p in zip((min,min,max,max), zip(*bounds))]
                rows.append((left, top, right-left, bot-top, spans))
            height = sum(row[3] for row in rows) + spacing*(len(rows)-1)
            if max(row[2] for row in rows) > patch.width-2*pad or height > patch.height-2*pad:
                continue
            y = (patch.height-height)//2
            draw = ImageDraw.Draw(patch)
            placed = []
            for left, top, width, ht, spans in rows:
                margin = {"left":pad, "center":(patch.width-width)//2, "right":patch.width-width-pad}[align]
                for x, i, s in spans:
                    file, face = choices[i][0]
                    pos = (x+margin-left, y-top)
                    draw.text(pos, s, font=fonts[i], fill=r["color"], anchor="ls")
                    placed.append(dict(text=s, file=file.name, face=face, baseline=pos))
                y += ht + spacing
            return dict(font_px=size, font_choice=dict(file=placed[0]["file"], face=placed[0]["face"],
                        rejected=gaps, runs=placed), lines=lines)
    raise ValueError("reflow or move within permission")


def changed(a, b):
    bands = ImageChops.difference(a,b).split()
    diff = bands[0]
    for band in bands[1:]:
        diff = ImageChops.lighter(diff, band)
    return diff


def edit(src, config, out):
    spec = parse(config)
    edits = index_rows(spec["edits"])
    wanted = index_rows(spec["targets"]) if "targets" in spec else None
    if not wanted and ("language" in spec or "protected" in spec):
        raise ValueError("supply independent targets")
    if wanted and (edits.keys() != wanted.keys() or not spec.get("language")):
        raise ValueError("target coverage or language")
    source_hash = digest(src)
    if spec.get("source_sha256", source_hash) != source_hash:
        raise ValueError("wrong source")
    im = Image.open(src)
    if im.mode not in ("RGB", "RGBA") or getattr(im,"n_frames",1) != 1:
        raise ValueError("make a lossless single-frame working copy")
    work = im.copy()
    mask = Image.new("L", im.size)
    protected = Image.new("L", im.size)
    records = []

    def checked(box):
        l,t,x,y = box
        if not all(type(n) is int for n in box) or not (0 <= l < x <= im.width and 0 <= t < y <= im.height):
            raise ValueError("invalid box")
        return box

    for box in spec.get("protected", []):
        protected.paste(255, checked(box))
    for key, r in edits.items():
        target = wanted[key] if wanted else None
        if target and (target["language"] != spec["language"] or target["box"] != r["box"]
                       or target["text"] != r["text"] or target.get("delete",False) is not r.get("delete",False)):
            raise ValueError("language, scope or exact target mismatch")
        box = checked(r["box"])
        if mask.crop(box).getbbox() or protected.crop(box).getbbox():
            raise ValueError("overlap or protected area")
        if r.get("flat_checked") is not True:
            raise ValueError("inspect for graphics under text")
        before = im.crop(box)
        if before.mode == "RGBA" and before.getchannel("A").getextrema() != (255, 255):
            raise ValueError("transparent source in label box: use layer-aware compositing")
        if target:
            if target.get("crop_sha256") and target["crop_sha256"] != hashlib.sha256(before.tobytes()).hexdigest():
                raise ValueError("unexpected source crop")
            if any(target.get(k, r.get(k)) != r.get(k) for k in ("min_px","max_px","align","layouts","color","background")):
                raise ValueError("layout permission mismatch")
        old = Image.new(im.mode, before.size, r["background"])
        if r.get("old_color") is not None:
            from ink import flat
            flat(before,old,r["old_color"])
        bounds = changed(before, old).getbbox()
        if target and target.get("original") and not bounds:
            raise ValueError("expected original label")
        if bounds and (min(bounds[:2]) < 1 or bounds[2] >= old.width or bounds[3] >= old.height):
            raise ValueError("border is not clear; check old ink and background")
        patch = old.copy()
        details = typeset(r, target, config.parent, patch)
        ink = changed(patch, old)
        if r["text"] and (not ink.getbbox() or ink.getextrema()[1] < 20):
            raise ValueError("invisible ink")
        if details.get("line_ink"):
            for x,y,u,v in details["line_ink"]:
                if ink.crop((0,y,patch.width,v)).getbbox()!=(x,0,u,v-y):
                    raise ValueError("unexpected ink box")
        if im.mode == "RGBA" and patch.getchannel("A").getextrema()[0] != 255:
            raise ValueError("use a separately checked alpha composite")
        work.paste(patch, box)
        mask.paste(255, box)
        records.append(dict(id=key, box=box, original=target.get("original") if target else None,
                            expected=r["text"], previous_ink=bounds, ink=ink.getbbox(), **details))
    out.mkdir(exist_ok=False)
    dst = out / "figure.png"
    work.save(dst, **{k:im.info[k] for k in ("dpi","icc_profile") if k in im.info})
    check = Image.open(dst)
    if check.mode != im.mode or check.size != im.size or changed(check,work).getbbox():
        raise ValueError("lossless readback failure")
    diff = changed(im, check)
    if ImageChops.multiply(diff,ImageChops.invert(mask)).getbbox():
        raise ValueError("changed outside edit mask")
    for rec in records:
        crop = check.crop(rec["box"])
        guess = readback(crop, spec.get("lang","eng+chi_sim"))
        rec.update(ocr=guess, exact_ocr=guess == rec["expected"], status="inspect",
                   crop_sha256=hashlib.sha256(crop.tobytes()).hexdigest(),
                   changed_pixels=crop.width*crop.height-diff.crop(rec["box"]).histogram()[0])
    audit = dict(labels=records, outside_changed=0, size=list(im.size), source_sha256=source_hash,
                 figure_sha256=digest(dst), plan_sha256=digest(config), language=spec.get("language"), targets_checked=bool(wanted),
                 protected=spec.get("protected",[]), visual_review="pending")
    (out/"labels_check.json").write_text(json.dumps(audit, ensure_ascii=False, indent=2))
    return audit


if __name__ == "__main__":
    print(edit(*map(Path, sys.argv[1:])))
