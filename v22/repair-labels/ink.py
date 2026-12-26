"""Measured flat-label composition. No guesses about missing characters or translations."""
import re
import unicodedata as ud
from PIL import Image, ImageDraw, ImageFont, features
from fontTools.ttLib import TTFont


def flat(before, floor, ink):
    """Reject pixels incompatible with a single antialiased ink over a solid ground."""
    if before.mode == "RGBA" and before.getchannel("A").getextrema() != (255,255):
        raise ValueError("transparency needs separate compositing")
    fg = Image.new(before.mode, (1,1), ink).getpixel((0,0))
    bg = floor.getpixel((0,0))
    d = [u-v for u,v in zip(fg,bg)]
    j = max(range(len(d)), key=lambda i:abs(d[i]))
    if not d[j]:
        raise ValueError("source ink equals background")
    for p in set(before.getdata()):
        a = (p[j]-bg[j])/d[j]
        if a < -.01 or a > 1.01 or any(abs(u-b-a*t)>2 for u,b,t in zip(p,bg,d)):
            raise ValueError("multiple inks or nonuniform background; separate the graphics")


def alternatives(r):
    s = r["text"]
    if len(s)>1024 or not all(t.strip() for t in s.split("\n")):
        raise ValueError("check line content")
    if any(ud.category(c).startswith("C") for c in s if c!="\n"):
        raise ValueError("unsupported control or invisible formatting")
    yield s.split("\n")
    if r.get("layouts"):
        for lines in r["layouts"]:
            if "\n" in s or not isinstance(lines,list) or "".join(lines)!=s or not all(x.strip() for x in lines):
                raise ValueError("unauthorized text change")
            yield lines
    elif r.get("wrap") is True and "\n" not in s:
        # Only ordinary word gaps outside grouping. Never infer a Chinese technical term.
        for m in re.finditer(" +",s):
            a,b=s[:m.end()],s[m.end():]
            l=a.rstrip()
            if not l or not b or any(l.count(x)!=l.count(y) for x,y in ["()","[]","{}","（）","【】"]):
                continue
            if not (l[-1].isalpha() or l[-1] in ",;，；。):：）") or not b[0].isalpha():
                continue
            if re.search(r"(?:[+\-−=×±/·]|\d)\s*[A-Za-zμµ°]{0,4}$",l):
                continue
            if l.split()[-1].lower() in {"a","an","by","the","of","at","in","on","and","to","with"}:
                continue
            yield [a,b]


def compose(patch, r, choices, identify):
    chars = set(r["text"])-{"\n"}
    maps = []
    for f,i in choices:
        with TTFont(str(f),fontNumber=i,lazy=True) as tt:
            cmap = tt.getBestCmap() or {}
            maps.append({c for c in chars if cmap.get(ord(c),".notdef")!=".notdef"})
    gaps = [dict(file=f.name,face=i,missing=sorted(f"U+{ord(c):04X}" for c in chars-have))
            for (f,i),have in zip(choices,maps)]
    if not chars <= set.union(*maps):
        raise ValueError("missing glyph in permitted fonts "+str(gaps))
    mixed = r.get("allow_runs") is True
    whole = next((i for i,have in enumerate(maps) if have>=chars),None)
    if not mixed and whole is None:
        raise ValueError("one face cannot cover all glyphs; mixing not authorized")
    def spans(t):
        pieces=[]
        for j,c in enumerate(t):
            if ud.category(c).startswith("M"):
                if (c not in "\u0304\u0305" or j==0 or not re.fullmatch("[a-zA-Zα-ωΑ-Ω]", t[j-1])
                        or not features.check("raqm") or c not in maps[pieces[-1][0]]):
                    raise ValueError("confirm shaping and original notation separately")
                pieces[-1][1]+=c
                continue
            i=next(i for i,have in enumerate(maps) if c in have) if mixed else whole
            if not pieces or pieces[-1][0]!=i:
                pieces.append([i,""])
            pieces[-1][1]+=c
        return pieces
    layouts=list(alternatives(r))
    lo,hi=r["min_px"],r["max_px"]
    pad=r.get("padding",3)
    if not all(type(n)is int for n in (lo,hi,pad)) or not 1<=lo<=hi<=2048 or pad<2:
        raise ValueError("size or padding")
    if hi-lo>150 or len(layouts)>80:
        raise ValueError("limit font search or specify line breaks")
    width,height=patch.width-2*pad,patch.height-2*pad
    def measure(t):
        at=0; parts=[];boxes=[]
        for i,w in spans(t):
            ft=fonts[i]
            a,b,e,f=ft.getbbox(w,anchor="ls")
            if e-a>width+2*size or f-b>height+2*size or (e-a)*(f-b)>5000000:
                return None
            buf,(l,u)=ft.getmask2(w,mode="L",anchor="ls")
            box=Image.frombytes("L",buf.size,bytes(buf)).getbbox()
            if box:
                x,y,r1,s=box
                boxes.append((round(at)+l+x,u+y,round(at)+l+r1,u+s))
            parts.append((round(at),i,w));at+=ft.getlength(w)
        if not boxes:
            raise ValueError("no visible characters")
        x,y,r1,s=[fn(col)for fn,col in zip((min,min,max,max),zip(*boxes))]
        return x,y,r1-x,s-y,parts
    for size in range(hi,lo-1,-1):
        fonts=[ImageFont.truetype(str(f),size,index=i)for f,i in choices]
        gap=max(2,round(size*.22));fits=[]
        for lines in layouts:
            rows=[measure(t)for t in lines]
            if None in rows:continue
            ht=sum(q[3]for q in rows)+gap*(len(rows)-1)
            if ht<=height and max(q[2]for q in rows)<=width:
                fits.append((len(lines),max(q[2]for q in rows),lines,ht,rows))
                if len(lines)==1:break
        if not fits:continue
        _,_,lines,ht,rows=min(fits,key=lambda item:item[:2])
        y=(patch.height-ht)//2
        paint=ImageDraw.Draw(patch);placed=[];rects=[]
        for row,(left,top,w,h,parts) in enumerate(rows):
            margin={"left":pad,"right":patch.width-pad-w,"center":(patch.width-w)//2}[r.get("align","center")]
            for a,i,t in parts:
                pos=(margin-left+a,y-top)
                f,face=choices[i]
                paint.text(pos,t,font=fonts[i],anchor="ls",fill=r["color"])
                placed.append(dict(text=t,line=row,file=f.name,face=face,sha256=identify(f),baseline=pos))
            rects.append([margin,y,margin+w,y+h]);y+=h+gap
        return dict(font_px=size,font_choice=dict(file=placed[0]["file"],face=placed[0]["face"],runs=placed,rejected=gaps),
                    lines=lines,line_ink=rects)
    raise ValueError("no authorized layout fits; preserve the original and review bounds")
