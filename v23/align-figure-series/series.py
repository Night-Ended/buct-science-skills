"""python series.py plan.json new_dir. Trusted local SVGs; no external links."""

import io
import base64
import hashlib
import json
from contract import parse, digest
from evidence import expand_simple_css, visible_heads, lookup, static, validate, insert_vector, fit, ink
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
    cfg = parse(plan)
    out.mkdir(exist_ok=False)
    lib, record, assets = cfg["roles"], [], {}
    strict = cfg.get("strict",False)
    if type(strict) is not bool or not cfg["figures"]:
        raise ValueError("strict flag or figures")

    def allowed(value):
        path = (plan.parent / value).resolve()
        if plan.parent.resolve() not in path.parents or not path.is_file():
            raise ValueError("stage all approved inputs beside the plan")
        return path

    solved = {}
    if "uniform" in cfg:
        from uniform import solve,arrange,verify
        solved = solve(cfg,allowed,tree,render)
    for page in cfg["figures"]:
        name = page["name"]
        if not re.fullmatch(r"[\w-]+",name) or (out/(name+".svg")).exists():
            raise ValueError("unique name")
        src = allowed(page["input"])
        if page.get("source_sha256") and digest(src)!=page["source_sha256"]:
            raise ValueError("source file differs")
        t = tree(src)
        expand_simple_css(t,page,lib)
        static(t)
        before = topology(t)
        edges = validate(t,page) if strict else None
        hits, vectors = [], []
        for key,role in page["map"].items():
            obj = lookup(t,key)
            spec = lib[role]
            if set(spec)-{"attrs","svg","png","sha256","fit"} or ("svg" in spec and "png" in spec):
                raise ValueError("role fields or conflicting assets")
            if strict and E.QName(obj).localname=="image" and not ("svg" in spec or "png" in spec):
                raise ValueError("unbound slot")
            item = dict(id=key,role=role)
            for k,v in spec.get("attrs",{}).items():
                if (k not in props or "url(" in str(v).lower() or
                    re.search(r"(?:^|;)\s*"+re.escape(k)+r"\s*:",obj.get("style",""))):
                    raise ValueError("resolve unsupported or inline style first: "+k)
                obj.set(k,str(v))
            for kind in ("png","svg"):
                if kind not in spec:
                    continue
                if E.QName(obj).localname!="image":
                    raise ValueError("expected image slot")
                file = allowed(spec[kind])
                data = file.read_bytes()
                sha = hashlib.sha256(data).hexdigest()
                if (strict or "sha256" in spec) and spec.get("sha256")!=sha:
                    raise ValueError("missing or mismatched approved asset hash")
                assets[role] = (kind, data, sha)
                item.update(sha256=sha,kind=kind)
                if kind=="png":
                    with Image.open(io.BytesIO(data)) as pic:
                        if pic.format!="PNG":
                            raise ValueError("PNG asset expected")
                        pic.verify()
                    obj.attrib.pop("href",None)
                    obj.set("{http://www.w3.org/1999/xlink}href","data:image/png;base64,"+base64.b64encode(data).decode())
                else:
                    vectors.append((obj,tree(file)))
            if key in page.get('origin',{}).get('contain',{}):
                item['contain']=page['origin']['contain'][key]
            hits.append(item)
        if topology(t)!=before:
            raise ValueError("structure changed")
        for obj,icon in vectors:
            insert_vector(obj,icon)
        static(t)
        for item in hits:
            spec = lib[item["role"]]
            obj = lookup(t,item["id"])
            if (name,item["id"]) in solved:
                layout = solved[name,item["id"]]
                arrange(obj,layout["lines"],layout["px"])
                item["uniform"] = layout
            if "fit" in spec:
                item["fit"] = fit(t,obj,spec["fit"],page["limits"][item["id"]],render)
            item["applied"]={k:obj.get(k) for k in spec.get("attrs",{})}
        svg, png = out/(name+".svg"), out/(name+".png")
        t.write(str(svg),encoding="utf-8",xml_declaration=True)
        final = tree(svg)
        if topology(final)!=topology(t):
            raise ValueError("serialization changed structure")
        pix=render(svg,png)
        visible_heads(final,png,render)
        if solved:
            verify(final,png,hits,render)
        if page.get('origin',{}).get('contain'):
            from contain import inspect
            inspect(final,png,hits,render)
        review=text_bounds(final)
        box=None
        if strict:
            if validate(final,page)!=edges:
                raise ValueError("edge drift")
            box=ink(final,render)
            with Image.open(png) as image:
                visible=image.convert("RGBA")
                for check in page.get("samples",[]):
                    actual=visible.getpixel(tuple(check["xy"]))
                    if list(actual)!=check["rgba"]:
                        raise ValueError("pixel mismatch: "+str(check["xy"]))
                    check["measured"]=list(actual)
            if min(box[:2])<0 or box[2]>pix[0] or box[3]>pix[1]:
                raise ValueError("visible content beyond page")
        if 'origin' in page:
            for item in hits:
                if item['id'] in page['origin']['slot_nodes']:
                    item['node']=page['origin']['slot_nodes'][item['id']]
        record.append(dict(figure=name,objects=hits,pixels=pix,review=review,edges=edges,
                           nodes=page.get("nodes"),**({"legend_circles":page["legend_circles"]} if page.get("legend_circles") else {}),samples=page.get("samples"),ink=box,input_sha256=digest(src),
                           svg_sha256=digest(svg),png_sha256=digest(png)))
        if 'origin' in page:
            meta=page['origin']
            record[-1].update(original_sha256=meta['original_sha256'],original_file=meta['original_file'],
                              staged_sha256=digest(src),term_changes=meta['term_changes'],
                              inferred_edges=meta['inferred_edges'],requested_flow=meta['requested_flow'],
                              flow_by=meta.get('flow_by','circle'))
    active = {hit["role"] for entry in record for hit in entry["objects"]}
    for role in cfg.get("retain",[]):
        spec = lib[role]
        if role in active:
            continue
        active.add(role)
        if "attrs" in spec:
            continue
        kind = "svg" if "svg" in spec else "png"
        data = allowed(spec[kind]).read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        if sha != spec["sha256"]:
            raise ValueError("prior asset differs")
        assets[role] = (kind,data,sha)
    lib = {k:v for k,v in lib.items() if k in active}
    for role,(kind,data,sha) in assets.items():
        asset=sha+"."+kind
        lib[role].update({kind:asset,"sha256":sha})
        target=out/asset
        if target.exists() and target.read_bytes()!=data:
            raise ValueError("asset name collision")
        target.write_bytes(data)
    (out/"mapping.json").write_text(json.dumps(record,ensure_ascii=False,indent=2))
    style = dict(roles=lib)
    if cfg.get('contain'):
        for key, gap in cfg['contain'].items():
            if key not in lib or 'svg' not in lib[key] or type(gap) is not int or gap<0:
                raise ValueError('check SVG fitting policy and library')
            for page in record:
                for item in page['objects']:
                    if item['role']==key and item.get('contain',{}).get('inset')!=gap:
                        raise ValueError('verify applied SVG inset before export')
        style['contain'] = cfg['contain']
    (out/"style.json").write_text(json.dumps(style,ensure_ascii=False,indent=2))
    return record


if __name__ == "__main__":
    print(apply(*map(Path, sys.argv[1:])))
