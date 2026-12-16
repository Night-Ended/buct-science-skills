"""python series.py plan.json new_dir. Trusted local SVGs; no external links."""

import io
import base64
import hashlib
import json
import re
import sys
import subprocess
import shutil
from pathlib import Path
from lxml import etree as E
from PIL import Image


def tree(p):
    t = E.parse(str(p), E.XMLParser(resolve_entities=False, no_network=True))
    if t.docinfo.doctype or t.xpath(
        '//*[local-name()="script" or local-name()="foreignObject"]'
    ):
        raise ValueError("use static SVG")
    return t


def topology(t):
    return [
        (
            e.tag,
            e.get("id"),
            e.text,
            sorted(
                (k, v)
                for k, v in e.attrib.items()
                if k not in props and not k.endswith("}href") and k != "href"
            ),
        )
        for e in t.iter()
        if isinstance(e.tag, str)
    ]


props = {
    "fill",
    "stroke",
    "stroke-width",
    "font-family",
    "font-weight",
    "font-size",
    "stroke-linecap",
    "stroke-linejoin",
}


def text_bounds(tree):
    from PIL import ImageFont
    import math

    root = tree.getroot()
    warnings = []
    if root.get("viewBox"):
        left, _, width, _ = map(float, root.get("viewBox").replace(",", " ").split())
    else:
        left = 0
        try:
            width = float(root.get("width", "").removesuffix("px"))
        except ValueError:
            return ["inspect non-pixel canvas"]
    for obj in tree.xpath('//*[local-name()="text"]'):
        label = "".join(obj.itertext())
        chain = [obj, *obj.iterancestors()]
        if (
            len(obj)
            or any(
                any(
                    x.get(k)
                    for k in (
                        "transform",
                        "style",
                        "class",
                        "dx",
                        "rotate",
                        "textLength",
                    )
                )
                for x in chain
            )
            or not shutil.which("fc-match")
        ):
            warnings.append("inspect styled or transformed label: " + label)
            continue
        try:
            x = float(obj.get("x", "0").removesuffix("px"))
            size = float(obj.get("font-size", "16").removesuffix("px"))
            if not math.isfinite(x) or not 0 < size < 2048:
                raise ValueError()
            family = obj.get("font-family", "sans-serif")
            file = subprocess.check_output(
                ["fc-match", "-f", "%{file}", "--", family], text=True, timeout=5
            )
            font = ImageFont.truetype(file, round(size))
            factor = {"start": 0, "middle": 0.5, "end": 1}[
                obj.get("text-anchor", "start")
            ]
            start = x - factor * font.getlength(label)
            lo, _, hi, _ = font.getbbox(label)
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            warnings.append("inspect unresolved text: " + label)
            continue
        if start + lo < left - 1 or start + hi > left + width + 1:
            warnings.append("possible horizontal clipping: " + label)
    return warnings


def render(p, q):
    if shutil.which("rsvg-convert"):
        subprocess.run(["rsvg-convert", "-o", str(q), str(p)], check=True)
    elif shutil.which("inkscape"):
        subprocess.run(["inkscape", str(p), "--export-filename=" + str(q)], check=True)
    else:
        import cairosvg

        cairosvg.svg2png(url=str(p), write_to=str(q))
    with Image.open(q) as im:
        im.load()
        if not im.convert("RGBA").getbbox():
            raise ValueError("blank preview")
        return im.size


def apply(plan, out):
    cfg = json.loads(plan.read_text())
    out.mkdir(exist_ok=False)
    lib = cfg["roles"]
    record = []
    assets = {}

    def allowed(value):
        path = (plan.parent / value).resolve()
        if plan.parent.resolve() not in path.parents or not path.is_file():
            raise ValueError("stage all approved inputs beside the plan")
        return path

    for page in cfg["figures"]:
        name = page["name"]
        if not re.fullmatch(r"[\w-]+", name) or (out / (name + ".svg")).exists():
            raise ValueError("unique name")
        t = tree(allowed(page["input"]))
        before = topology(t)
        hits = []
        for key, role in page["map"].items():
            (obj,) = t.xpath("//*[@id=$k]", k=key)
            spec = lib[role]
            item = dict(id=key, role=role)
            for k, v in spec.get("attrs", {}).items():
                if (
                    k not in props
                    or "url(" in str(v)
                    or re.search(
                        r"(?:^|;)\s*" + re.escape(k) + r"\s*:", obj.get("style", "")
                    )
                ):
                    raise ValueError("resolve unsupported or inline style first: " + k)
                obj.set(k, str(v))
            if "png" in spec:
                assert E.QName(obj).localname == "image"
                data = allowed(spec["png"]).read_bytes()
                with Image.open(io.BytesIO(data)) as pic:
                    if pic.format != "PNG":
                        raise ValueError("PNG asset expected")
                    pic.verify()
                assets[role] = data
                item["sha256"] = hashlib.sha256(data).hexdigest()
                obj.attrib.pop("href", None)
                obj.set(
                    "{http://www.w3.org/1999/xlink}href",
                    "data:image/png;base64," + base64.b64encode(data).decode(),
                )
            hits.append(item)
        for e in t.iter():
            for k, v in e.attrib.items():
                if (k.endswith("}href") or k == "href") and not v.startswith(
                    ("#", "data:image/png;base64,", "data:image/jpeg;base64,")
                ):
                    raise ValueError("embed all local images before rendering")
        svg = out / (name + ".svg")
        t.write(str(svg), encoding="utf-8", xml_declaration=True)
        if topology(tree(svg)) != before:
            raise ValueError("structure changed")
        record.append(
            dict(
                figure=name,
                objects=hits,
                pixels=render(svg, out / (name + ".png")),
                review=text_bounds(t),
            )
        )
    (out / "mapping.json").write_text(json.dumps(record, ensure_ascii=False, indent=2))
    active = {hit["role"] for entry in record for hit in entry["objects"]}
    lib = {k: v for k, v in lib.items() if k in active}
    for key, r in lib.items():
        if "png" in r:
            data = assets[key]
            r["png"] = hashlib.sha256(data).hexdigest() + ".png"
            target = out / r["png"]
            if target.exists() and target.read_bytes() != data:
                raise ValueError("asset name collision")
            target.write_bytes(data)
    (out / "style.json").write_text(
        json.dumps(dict(roles=lib), ensure_ascii=False, indent=2)
    )
    return record


if __name__ == "__main__":
    print(apply(*map(Path, sys.argv[1:])))
