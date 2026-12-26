"""Compile one explicitly ordered, unbranched SVG series. Do not guess a missing role."""
from copy import deepcopy
import math,re
from lxml import etree as ET
from PIL import ImageChops
from evidence import SVG,static,xy,closest
from prepare import check
from series import render
from uniform import raster,confirm_face


def fresh(svg, stem):
    taken={e.get("id") for e in svg.iter()}
    i=1
    while stem+str(i) in taken:i+=1
    return stem+str(i)


def plain(doc):
    static(doc)
    root=doc.getroot()
    check(root.tag==SVG+"svg" and not root.get("transform"),"need an untransformed page")
    old=deepcopy(doc)
    for g in list(root.findall(SVG+'g')):
        check(set(g.attrib)<={"transform"} and not (g.text or "").strip(),"inspect named or styled group")
        m=re.fullmatch(r"translate\(\s*([+-]?\d+)(?:[\s,]+([+-]?\d+))?\s*\)",g.get("transform","translate(0)"))
        check(m is not None,"only plain integer translations")
        dx,dy=int(m[1]),int(m[2] or 0)
        for e in list(g):
            kind=ET.QName(e).localname
            props={"text":["x","y"],"circle":["cx","cy"],"rect":["x","y"],"image":["x","y"],"line":["x1","y1","x2","y2"]}
            check(kind in props and not e.get("transform") and not (e.tail or "").strip(),"inspect grouped content")
            for i,a in enumerate(props[kind]):
                n=e.get(a,"0")
                check(re.fullmatch(r"[+-]?\d+",n),"non-integer grouped coordinate")
                e.set(a,str(int(n)+(dy if i%2 else dx)))
            root.insert(root.index(g),e)
        root.remove(g)
    for e in root:
        if e.tag in [SVG+tag for tag in ("circle","rect","line","text","image")] and not e.get("id"):
            e.set("id",fresh(root,ET.QName(e).localname))
    static(doc)
    def preview(x):
        a=deepcopy(x)
        # Omit only empty, sourceless image placeholders on both sides.
        for e in list(a.iter(SVG+"image")):
            check(not any(ET.QName(k).localname=="href" for k in e.attrib) and not len(e),"confirm nonempty image separately")
            e.getparent().remove(e)
        return raster(a,render)
    before=preview(old);after=preview(doc)
    check(before.size==after.size and all(b.getbbox() is None for b in ImageChops.difference(before,after).split()),
          "normalization changed rendered pixels")
    return after


def chain(svg,legends):
    points={e.get('id'):xy(e,('cx','cy')) for e in svg.findall(SVG+'circle') if e.get('id') not in legends}
    edges=[(closest(xy(e,('x1','y1')),points),closest(xy(e,('x2','y2')),points))
           for e in svg.findall(SVG+'line') if e.get("marker-end")]
    check(len(points)>1 and len(edges)==len(points)-1,"need one directed chain")
    start=points.keys()-{b for a,b in edges}
    check(len(start)==1 and len(dict(edges))==len(edges),"ambiguous start or branch")
    order=list(start);links=dict(edges)
    while order[-1] in links:
        node=links[order[-1]]
        check(node not in order,"cycle")
        order.append(node)
    check(set(order)==points.keys(),"missing stage")
    return order


def below(titles,coords,key):
    x,y=coords[key]
    limit=min((u for v,u in coords.values() if x==v and u>y),default=math.inf)
    return [e for e in titles.values() if e.get('text-anchor')=='middle'
            and xy(e,('x',))[0]==x and y<xy(e,('y',))[0]<limit]


def compile_route(svg,preview,info,library,insert):
    words=info["sequence"]
    order=chain(svg,info['legends'])
    check(type(words)is list and len(words)==len(order) and all(type(w)is str and w.strip() for w in words),
          "give one approved source term per stage")
    if 'centers' in info:
        centers=[list(xy(svg.find(SVG+'circle[@id="'+k+'"]'),('cx','cy'))) for k in order]
        check(centers==info['centers'],"node order or center mismatch")
    check(not insert or library,"insert requires approved icon table")
    rows=[]
    for node,word in zip(order,words):
        parts=[node,word]
        if library:
            check(word in library,"no authorized asset for "+word)
            stage=next(e for e in svg.findall(SVG+'circle') if e.get('id')==node)
            cx,cy,r=xy(stage,('cx','cy','r'))
            size=library[word][1]
            if insert:
                x,y=cx-size/2,cy-size/2
                check(x.is_integer() and y.is_integer() and size==int(size) and size*math.sqrt(2)<r*2,
                      "check authorized icon size or coordinates")
                area=(int(x),int(y),int(x+size),int(y+size))
                color=preview.crop(area).getcolors(1)
                check(color and color[0][1][3]==255,"node center is not clear")
                mark=ET.Element(SVG+'image',id=fresh(svg,'icon'),x=str(int(x)),y=str(int(y)),
                                width=str(int(size)),height=str(int(size)))
                stage.addnext(mark)
            else:
                checks=[]
                for e in svg:
                    if e.tag not in (SVG+'image',SVG+'rect'):continue
                    if e.get('width')==e.get('height')=='100%':continue
                    x,y,w,h=xy(e,('x','y','width','height'))
                    if (x+w/2,y+h/2)==(cx,cy) and (w,h)!=xy(svg,('width','height')):
                        checks.append(e)
                check(len(checks)==1,"confirm a unique empty slot, or explicitly authorize insertion")
                mark=checks[0]
            parts.append(mark.get("id"))
        rows.append(parts)
    return rows


def caption_face(role,words):
    return confirm_face(role["attrs"],{c for word in words for c in word})


def confirm_prior(slot,x,y,w,h,size,center,policy):
    art=slot.get("contain")
    if art is None:
        check((w,h)==(size,size) and [x+w/2,y+h/2]==list(center) and slot['role'] not in policy,
              "prior slot differs")
    else:
        l,t,a,b=art["slot"]
        check([a,b]==[size,size] and [l+a/2,t+b/2]==list(center) and
              art["inset"]==policy.get(slot["role"]) and
              all(abs(p-q)<1e-5 for p,q in zip((x,y,w,h),art["viewport"],strict=True)) and
              math.dist((x+w/2,y+h/2),center)<1e-5,"prior viewport differs")
