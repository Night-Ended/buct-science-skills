"""Static SVG helpers for role, direction and visible-ink checks."""
from copy import deepcopy
from pathlib import Path
import math
import re
import tempfile

from lxml import etree as E
from PIL import Image, ImageChops

SVG = "{http://www.w3.org/2000/svg}"


def lookup(t, key):
    items = t.xpath("//*[@id=$x]", x=key)
    if len(items) != 1:
        raise ValueError("missing or duplicate ID: "+key)
    return items[0]


def expand_simple_css(t, page, roles):
    """Only isolated paint rules on leaves. No cascade or remote values."""
    for sheet in list(t.iter(SVG+"style")):
        if (len(sheet) or set(sheet.attrib)-{"type"} or sheet.get("type","text/css")!="text/css"
            or sheet.getparent().tag not in (SVG+"svg",SVG+"defs") or (sheet.tail or "").strip()):
            raise ValueError("manual review: style sheet")
        rule = re.fullmatch(r"\s*\.([A-Za-z_][\w-]*)\s*\{\s*(fill|stroke)\s*:\s*(#[a-fA-F0-9]{6})\s*;?\s*\}\s*", sheet.text or "")
        if not rule:
            raise ValueError("manual review: expand complex CSS first")
        name,prop,value = rule.groups()
        hits = [x for x in t.iter() if name in x.get("class","").split()]
        if not hits:
            raise ValueError("manual review: unmatched CSS")
        for x in hits:
            role=page["map"].get(x.get("id"))
            if (x.tag not in {SVG+k for k in ("text","rect","circle","path","line")}
                or len(x) or x.get("class")!=name or "style" in x.attrib or prop in x.attrib
                or (role is not None and prop in roles[role].get("attrs",{}))):
                raise ValueError("manual review: CSS conflict or inheritance")
            x.set(prop,value)
        sheet.getparent().remove(sheet)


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
            if re.search(r"url\s*\(",v,re.I) and not re.fullmatch(r"url\(#[\w.:-]+\)",v):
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


def closest(point, nodes):
    distances = sorted((math.dist(point, pos), key) for key, pos in nodes.items())
    if len(distances) < 2 or distances[1][0] - distances[0][0] <= 1e-5:
        raise ValueError("ambiguous arrow endpoint, review manually")
    return distances[0][1]


def validate(t, page):
    if page.get("expected") != page["map"] or not page["map"]:
        raise ValueError("role assignments differ from inventory")
    for key, term in page.get("terms",{}).items():
        if "".join(lookup(t,key).itertext()) != term:
            raise ValueError("term drift: "+key)
    nodes = page.get("nodes",{})
    edges = page.get("edges",[])
    legend = page.get("legend_circles",{})
    if not nodes and not edges and not legend:
        if any(x.get("marker-end") for x in t.iter(SVG+"line")):
            raise ValueError("manual review: declare nodes and arrows")
        return []
    def on_page(obj):
        return not any(x.tag in (SVG+"defs", SVG+"marker") or
                       (x.tag==SVG+"svg" and x.getparent() is not None) for x in obj.iterancestors())
    if set(legend) & (nodes.keys() | page["map"].keys()):
        raise ValueError("legend overlaps node or editable role")
    if {e.get("id") for e in t.iter(SVG+"circle") if on_page(e)} != nodes.keys() | legend.keys():
        raise ValueError("node inventory: declare legend_circles separately or review")
    for key,pos in legend.items():
        dot = lookup(t,key)
        if (dot.tag!=SVG+"circle" or list(xy(dot,("cx","cy","r")))!=pos or pos[2]<=0
            or any(x.get("transform") for x in [dot,*dot.iterancestors()])):
            raise ValueError("legend geometry: manual review")
    if any(a not in nodes or b not in nodes for _,a,b in edges):
        raise ValueError("arrow endpoint is not a workflow node")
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
        if not re.fullmatch(r"url\(#[\w.:-]+\)",marker) or e.get("marker-start"):
            raise ValueError("expected a single end marker")
        tip = lookup(t,marker[5:-1])
        if tip.tag != SVG+"marker" or tip.get("orient") not in ("auto","auto-start-reverse") or not len(tip):
            raise ValueError("inspect marker orientation")
        if e.get("stroke")=="none" or e.get("stroke-width")=="0" or any(
            x.get("display")=="none" or x.get("visibility")=="hidden" or x.get("opacity")=="0"
            for x in [tip,e,*e.iterancestors()]):
            raise ValueError("hidden edge")
        start,end = xy(e,("x1","y1")),xy(e,("x2","y2"))
        if a==b or closest(start,nodes)!=a or closest(end,nodes)!=b:
            raise ValueError("wrong arrow direction or node assignment")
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
    # Resolve only an untransformed page-size rectangle in the measurement copy.
    for el in expanded.iter():
        if not isinstance(el.tag,str) or any(p.tag in (SVG+"defs",SVG+"marker") for p in el.iterancestors()):
            continue
        if not any("%" in el.get(k,"") for k in ("width","height","x","y","cx","cy","r","x1","x2","y1","y2")):
            continue
        if (el.tag!=SVG+"rect" or el.getparent()!=expanded or el.get("transform") or el.get("style")
            or "%" in el.get("x","")+el.get("y","")
            or el.get("width")!="100%" or el.get("height")!="100%" or xy(el,("x","y"))!=(0,0)):
            raise ValueError("manual review: percentage layout")
        el.set("width",str(int(w)))
        el.set("height",str(int(h)))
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


def visible_heads(t, png, render):
    """Simple forward triangles only. Compare final pixels with each end marker removed."""
    def white(p):
        with Image.open(p) as im:
            rgba=im.convert("RGBA")
            bg=Image.new("RGB",im.size,"white")
            bg.paste(rgba,mask=rgba.getchannel("A"))
            return bg
    for e in t.iter():
        if not isinstance(e.tag,str):
            continue
        if (e.get("marker-start") or e.get("marker-mid") or e.get("marker")
            or (e.get("marker-end") and e.tag!=SVG+"line")
            or re.search(r"(?:^|;)\s*marker(?:-start|-mid|-end)?\s*:",e.get("style",""),re.I)):
            raise ValueError("manual review: unsupported marker placement")
    for line in t.iter(SVG+"line"):
        ref=line.get("marker-end")
        if not ref or any(p.tag in (SVG+"defs",SVG+"marker") for p in line.iterancestors()):
            continue
        if (not re.fullmatch(r"url\(#[\w.:-]+\)",ref) or not line.get("id") or line.get("marker-start")
            or any(x.get("transform") for x in [line,*line.iterancestors()])):
            raise ValueError("manual review: unsupported arrow")
        tip=lookup(t,ref[5:-1])
        if (tip.tag!=SVG+"marker" or tip.get("orient") not in ("auto","auto-start-reverse")
            or len(tip)!=1 or tip[0].tag not in (SVG+"path",SVG+"polygon") or tip[0].get("transform") or tip.get("transform")):
            raise ValueError("manual review: complex marker")
        num=r"([-+]?(?:\d+(?:\.\d*)?|\.\d+))"
        pair=num+r"[\s,]+"+num
        if tip[0].tag==SVG+"polygon":
            m=re.fullmatch(r"\s*"+pair+r"[\s,]+"+pair+r"[\s,]+"+pair+r"\s*",tip[0].get("points",""))
        else:
            sep=r"(?:\s*L\s*|[\s,]+)"
            m=re.fullmatch(r"\s*M\s*"+pair+sep+pair+sep+pair+r"\s*[Zz]\s*",tip[0].get("d",""))
        if not m:
            raise ValueError("manual review: marker path")
        coords=list(map(float,m.groups()))
        pts=sorted(zip(coords[::2],coords[1::2]))
        (x0,y0),(x1,y1),(x2,y2)=pts
        if not (x0==x1<x2 and y0<y2<y1):
            raise ValueError("manual review: marker not a forward triangle")
        root=t.getroot()
        w,h=xy(root,("width","height"))
        full=white(png)
        view=list(map(float,root.get("viewBox",f"0 0 {w} {h}").replace(","," ").split()))
        if view!=[0,0,w,h] or full.size!=(w,h):
            raise ValueError("manual review: marker needs 1:1 canvas")
        start,end=xy(line,("x1","y1")),xy(line,("x2","y2"))
        length=math.dist(start,end)
        if length<=0:
            raise ValueError("zero length arrow")
        dx,dy=((a-b)/length for a,b in zip(end,start))
        copy=deepcopy(root)
        lookup(copy,line.get("id")).attrib.pop("marker-end")
        with tempfile.TemporaryDirectory() as tmp:
            src=Path(tmp)/"without-tip.svg"
            src.write_bytes(E.tostring(copy))
            dest=src.with_suffix(".png")
            render(src,dest)
            shaft=white(dest)
            diff=ImageChops.difference(full,shaft)
            plain=Path(tmp)/"without-line.svg"
            obj=lookup(copy,line.get("id"))
            obj.getparent().remove(obj)
            plain.write_bytes(E.tostring(copy))
            render(plain,plain.with_suffix(".png"))
            shaft_diff=ImageChops.difference(shaft,white(plain.with_suffix(".png")))
            for fraction in (0.25,0.5,0.75):
                sx=int(start[0]+dx*length*fraction)
                sy=int(start[1]+dy*length*fraction)
                if not (0<=sx<w and 0<=sy<h) or max(
                    hi for lo,hi in shaft_diff.crop((sx-1,sy-1,sx+2,sy+2)).getextrema()
                )<32:
                    raise ValueError("manual review: invisible or obscured arrow shaft "+line.get("id"))
        box=diff.getbbox()
        sides=[0,0]
        margin=float(line.get("stroke-width","1").removesuffix("px"))/2+0.4
        if box:
            for x in range(box[0],box[2]):
                for y in range(box[1],box[3]):
                    u,v=x+0.5-end[0],y+0.5-end[1]
                    across=v*dx-u*dy
                    if (-length/2 <= u*dx+v*dy <= 1 and abs(across)>margin
                        and max(diff.getpixel((x,y)))>=32):
                        sides[int(across>0)]+=1
        if min(sides)<2:
            raise ValueError("manual review: invisible, obscured or ambiguous arrowhead "+line.get("id"))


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
