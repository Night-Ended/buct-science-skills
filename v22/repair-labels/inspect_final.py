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


def inspect(source, plan, png, readings, dest):
    cfg, observed = parse(plan), parse(readings)
    before, after = Image.open(source), Image.open(png)
    require(after.format == "PNG" and before.size == after.size
            and after.n_frames == before.n_frames == 1, "expected a single original-size PNG")
    before, after = before.convert("RGBA"), after.convert("RGBA")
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

    diff = changed(before, after)
    used = Image.new("L", after.size, 0)
    for region in cfg.get("protected", []):
        used.paste(255, rectangle(region))
    rows = []
    for k, target in targets.items():
        box = rectangle(target["box"])
        require(not used.crop(box).getbbox(), "overlap or protected area")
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
    with dest.open("x", encoding="utf-8") as fp:
        json.dump(evidence, fp, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    if len(sys.argv) != 6:
        raise SystemExit("inspect_final.py original.png plan.json figure.png readings.json checked.json")
    inspect(*map(Path, sys.argv[1:]))
