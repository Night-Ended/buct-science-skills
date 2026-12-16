"""Static SVG helpers for role, direction and visible-ink checks."""
from copy import deepcopy
from pathlib import Path
import math
import re
import tempfile

from lxml import etree as E
from PIL import Image

SVG = "{http://www.w3.org/2000/svg}"


def lookup(t, key):
    items = t.xpath("//*[@id=$x]", x=key)
    if len(items) != 1:
        raise ValueError("missing or duplicate ID: "+key)
    return items[0]


def static(t):
    ids = set()
    for e in t.iter():
        if not isinstance(e.tag, str):
            continue
        if E.QName(e).localname in {"style","script","foreignObject","animate","set","animateTransform"}:
            raise ValueError("expand styles and use static artwork")
        if "id" in e.attrib:
            if e.get("id") in ids:
                raise ValueError("duplicate SVG ID")
            ids.add(e.get("id"))
        for k,v in e.attrib.items():
            key = E.QName(k).localname.lower()
            if key.startswith("on") or key == "base" or "@import" in v.lower():
                raise ValueError("use local static properties")
            if key == "href" and not v.startswith(("#","data:image/png;base64,","data:image/jpeg;base64,")):
                raise ValueError("external reference")
            if re.search(r"url\s*\(",v,re.I) and not re.fullmatch(r"url\(#[\w.-]+\)",v):
                raise ValueError("resolve nonlocal paint first")
    for e in t.iter():
        for k,v in e.attrib.items():
            if v.startswith("url(#") and v[5:-1] not in ids:
                raise ValueError("missing paint or marker")
            if E.QName(k).localname=="href" and v.startswith("#") and v[1:] not in ids:
                raise ValueError("broken reference")


def insert_vector(obj, icon):
    """Keep image slot geometry. Scope asset IDs to the slot."""
    static(icon)
    art = icon.getroot()
    if art.tag != SVG+"svg" or obj.tag != SVG+"image" or len(obj):
        raise ValueError("expected a static SVG and empty image slot")
    if not art.get("viewBox"):
        width,height = [float(art.get(k,"").removesuffix("px")) for k in ("width","height")]
        art.set("viewBox",f"0 0 {width} {height}")
    if any(art.get(k) for k in ("x","y","transform")):
        raise ValueError("normalize asset viewport first")
    prefix = obj.get("id")+"__"
    for child in art.iter():
        if not isinstance(child.tag,str):
            continue
        for k,v in list(child.attrib.items()):
            if k == "id":
                child.set(k,prefix+v)
            elif E.QName(k).localname=="href" and v.startswith("#"):
                child.set(k,"#"+prefix+v[1:])
            elif v.startswith("url(#"):
                child.set(k,"url(#"+prefix+v[5:])
    if any(float(obj.get(k,"0").removesuffix("px")) <= 0 for k in ("width","height")):
        raise ValueError("image slot dimensions")
    art.attrib.pop("id",None)
    for k,v in obj.attrib.items():
        if E.QName(k).localname != "href":
            if k in art.attrib and k not in ("width","height","preserveAspectRatio") and v!=art.get(k):
                raise ValueError("conflicting slot and icon styles")
            art.set(k,v)
    art.tail = obj.tail
    obj.getparent().replace(obj,art)


def xy(e, keys):
    p = tuple(float(e.get(k,"0").removesuffix("px")) for k in keys)
    if not all(map(math.isfinite,p)):
        raise ValueError("coordinates")
    return p


def validate(t, page):
    if page.get("expected") != page["map"] or not page["map"]:
        raise ValueError("role assignments differ from inventory")
    for key, term in page.get("terms",{}).items():
        if "".join(lookup(t,key).itertext()) != term:
            raise ValueError("term drift: "+key)
    nodes = page.get("nodes",{})
    edges = page.get("edges",[])
    if not nodes and not edges:
        return []
    def on_page(obj):
        return not any(x.tag in (SVG+"defs", SVG+"marker") or
                       (x.tag==SVG+"svg" and x.getparent() is not None) for x in obj.iterancestors())
    if {e.get("id") for e in t.iter(SVG+"circle") if on_page(e)} != nodes.keys():
        raise ValueError("node inventory")
    lines = [e.get("id") for e in t.iter(SVG+"line") if e.get("marker-end") and on_page(e)]
    if len(lines)!=len(edges) or set(lines)!={r[0] for r in edges}:
        raise ValueError("arrow inventory")
    for key,pos in nodes.items():
        e = lookup(t,key)
        if list(xy(e,("cx","cy"))) != pos or any(x.get("transform") for x in [e,*e.iterancestors()]):
            raise ValueError("position drift or transformed node")
    evidence = []
    for key,a,b in edges:
        e = lookup(t,key)
        if e.tag != SVG+"line" or any(x.get("transform") for x in [e,*e.iterancestors()]):
            raise ValueError("inspect non-linear or transformed edge")
        marker = e.get("marker-end","")
        if not re.fullmatch(r"url\(#[\w.-]+\)",marker) or e.get("marker-start"):
            raise ValueError("expected a single end marker")
        tip = lookup(t,marker[5:-1])
        if tip.tag != SVG+"marker" or tip.get("orient") not in ("auto","auto-start-reverse") or not len(tip):
            raise ValueError("inspect marker orientation")
        if e.get("stroke")=="none" or e.get("stroke-width")=="0" or any(
            x.get("display")=="none" or x.get("visibility")=="hidden" or x.get("opacity")=="0"
            for x in [tip,e,*e.iterancestors()]):
            raise ValueError("hidden edge")
        start,end = xy(e,("x1","y1")),xy(e,("x2","y2"))
        if (a==b or math.dist(start,nodes[a]) >= math.dist(start,nodes[b]) or
                math.dist(end,nodes[b]) >= math.dist(end,nodes[a])):
            raise ValueError("wrong arrow direction")
        evidence.append(dict(edge=key,source=a,target=b,start=start,end=end,marker=marker))
    return evidence


def ink(t, render, obj=None, padding=64):
    """Expand viewport at unchanged scale to expose edge clipping."""
    root = t.getroot()
    w,h = xy(root, ("width","height"))
    view = list(map(float,root.get("viewBox",f"0 0 {w} {h}").replace(","," ").split()))
    if view != [0,0,w,h] or min(w,h)<=0 or not w.is_integer() or not h.is_integer():
        raise ValueError("use 1:1 integer viewport for ink checks")
    expanded = deepcopy(root)
    if obj is not None:
        if obj.getparent()!=root or len(obj) or any(obj.get(k) for k in ("style","class","transform","textLength","rotate")):
            raise ValueError("fit only a top-level unstyled text element")
        for e in list(expanded):
            if e.tag != SVG+"defs" and e.get("id")!=obj.get("id"):
                expanded.remove(e)
    width,height = int(w+2*padding),int(h+2*padding)
    expanded.set("width",str(width))
    expanded.set("height",str(height))
    expanded.set("viewBox",f"{-padding} {-padding} {width} {height}")
    with tempfile.TemporaryDirectory() as temp:
        src=Path(temp)/"ink.svg"
        src.write_bytes(E.tostring(expanded))
        dest=src.with_suffix(".png")
        if render(src,dest)!=(width,height):
            raise ValueError("unexpected renderer scale")
        with Image.open(dest) as image:
            box=image.convert("RGBA").getchannel("A").getbbox()
    return [n-padding for n in box]


def fit(t, obj, spec, limit, render):
    if obj.tag != SVG+"text" or not obj.text:
        raise ValueError("simple label required")
    x,y,r,b=limit
    width,height=xy(t.getroot(),("width","height"))
    if not (0<=x<r<=width and 0<=y<b<=height):
        raise ValueError("invalid allowed area")
    high=int(obj.get("font-size","0").removesuffix("px"))
    low=spec["min_px"]
    if not 1<=low<=high<=512:
        raise ValueError("size range")
    for size in range(high,low-1,-1):
        obj.set("font-size",str(size))
        a,c,d,e=ink(t,render,obj)
        if a>=x+2 and c>=y+2 and d<=r-2 and e<=b-2:
            return dict(px=size,ink=[a,c,d,e],allowed=limit)
    raise ValueError("clipping at minimum authorized size")
