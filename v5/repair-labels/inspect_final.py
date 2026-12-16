"""Independent PNG check for native text or local image-editing workflows."""
from pathlib import Path
import hashlib
import json
import sys

from PIL import Image
from contract import digest, parse
from labels import changed, index_rows


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def png_layout(path, image):
    # Pillow may expose a 16-bit RGB file as RGB8. Check the stored IHDR first.
    with Path(path).open("rb") as stream:
        header = stream.read(26)
    require(image.format == "PNG" and len(header) == 26 and header[12:16] == b"IHDR",
            "expected PNG with IHDR")
    layout = tuple(header[24:26])
    modes = {(8, 0): ("L",), (8, 2): ("RGB",), (8, 4): ("LA",), (8, 6): ("RGBA",),
             (16, 0): ("I", "I;16", "I;16L", "I;16B")}
    require(image.mode in modes.get(layout, ()) and "transparency" not in image.info,
            "unsupported PNG depth, channels or transparency key")
    return layout


def gray_bytes(image):
    # Pack each decoded integer's four bytes into separate lanes. No scaling,
    # clipping or color conversion. changed() compares all four lanes per pixel.
    return Image.frombytes("RGBA", image.size, image.convert("I").tobytes())


def inspect(source, plan, png, readings, dest):
    cfg, observed = parse(plan), parse(readings)
    before, after = Image.open(source), Image.open(png)
    require(after.format == "PNG" and before.size == after.size
            and after.n_frames == before.n_frames == 1, "expected a single original-size PNG")
    layout = png_layout(source, before)
    require(layout == png_layout(png, after), "mixed PNG bit depths or channel layouts")
    source_hash, final_hash = digest(source), digest(png)
    require(cfg.get("source_sha256") == source_hash, "unexpected source")
    require(observed["figure_sha256"] == final_hash, "stale reading")
    require(cfg["language"] and observed["language"] == cfg["language"], "language version")
    require(observed["non_targets_intact"] is True, "incomplete scope review")
    targets = index_rows(cfg["targets"])
    readings_by_id = index_rows(observed["readings"])
    require(targets.keys() == readings_by_id.keys(), "incomplete target list")

    def rectangle(box):
        l,t,r,b = box
        require(all(type(x) is int for x in box)
                and 0 <= l < r <= after.width and 0 <= t < b <= after.height, "bad box")
        return box

    if layout == (16, 0):
        diff = changed(gray_bytes(before), gray_bytes(after))
    else:
        after = after.convert("RGBA")
        diff = changed(before.convert("RGBA"), after)
    used = Image.new("L", after.size, 0)
    for region in cfg.get("protected", []):
        used.paste(255, rectangle(region))
    rows = []
    for k, target in targets.items():
        box = rectangle(target["box"])
        require(not used.crop(box).getbbox(), "overlap or protected area")
        if "crop_sha256" in target:
            original = hashlib.sha256(before.crop(box).tobytes()).hexdigest()
            require(target["crop_sha256"] == original, "unexpected source crop")
        used.paste(255, box)
        seen = readings_by_id[k]
        require(target["language"] == cfg["language"] and seen.get("clear") is True,
                "language mismatch or uncertain text")
        text = target["text"]
        require(isinstance(text, str) and seen["observed"] == text, "wrong reading")
        delete = target.get("delete", False)
        require((text == "" and delete is True and seen.get("erased") is True)
                or (text.strip() and delete is False), "check deletion")
        pixels = diff.crop(box)
        count = pixels.width*pixels.height-pixels.histogram()[0]
        if delete or text != target.get("original"):
            require(count > 0, "missing change")
        diff.paste(0, box)
        rows.append(dict(id=k, box=box, original=target.get("original"), expected=text,
                         observed=seen["observed"], deleted=delete, changed_pixels=count,
                         crop_sha256=hashlib.sha256(after.crop(box).tobytes()).hexdigest()))
    require(not diff.getbbox(), "change outside approved regions")
    evidence = dict(source_sha256=source_hash, figure_sha256=final_hash,
                    plan_sha256=digest(plan), readings_sha256=digest(readings),
                    size=list(after.size), language=cfg["language"],
                    outside_changed=0, labels=rows, visual_review="recorded",
                    scope="Pixel boundaries and supplied readings only. Verify tool use and fonts separately.")
    if layout == (16, 0):
        evidence.update(bit_depth=16, crop_mode=after.mode)
    with dest.open("x", encoding="utf-8") as fp:
        json.dump(evidence, fp, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    if len(sys.argv) != 6:
        raise SystemExit("inspect_final.py original.png plan.json figure.png readings.json checked.json")
    inspect(*map(Path, sys.argv[1:]))
