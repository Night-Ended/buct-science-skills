"""Local, literal flat-label workflow. No translation or image model."""
from pathlib import Path
import json
import csv
import hashlib
import re
import shutil
import subprocess
import sys
from PIL import Image,ImageDraw,ImageFont,ImageChops
from fontTools.ttLib import TTFont
from labels import changed,edit,index_rows
from contract import parse,digest
from review import confirm

def require(ok,message):
    if not ok:raise ValueError(message)

def put(p,obj):
    with p.open("x",encoding="utf8") as g:json.dump(obj,g,ensure_ascii=False,indent=2)

def face(c,base):
    if isinstance(c,str):c={"family":c}
    if not c.get("font"):
        family=c["family"]
        f,n=subprocess.check_output(["fc-match","-f","%{file}|%{index}","--",family],text=True,timeout=6).split("|")
        require(c.get("face",int(n))==int(n),"wrong requested face")
        c=dict(c,font=f,face=int(n))
    path=(base/c["font"]).resolve(strict=True)
    idx=c.get("face",0)
    require(type(idx) is int and idx>=0,"face index")
    sha=digest(path)
    require(c.get("sha256",sha)==sha,"font hash mismatch")
    with TTFont(str(path),fontNumber=idx,lazy=True) as ft:
        require(getattr(ft.reader,"numFonts",1)>idx or idx==0,"face index outside collection")
        names={x.toUnicode().casefold() for x in ft["name"].names if x.nameID in (1,16)}
        if "family" in c:
            require(c["family"].casefold() in names,"font family substitution; require exact approved face")
    return dict(font=str(path),face=idx,sha256=sha)

def picture(src):
    im=Image.open(src)
    require(im.format=="PNG" and im.mode in ("RGB","RGBA") and im.n_frames==1 and src.read_bytes()[24]==8
            and "transparency" not in im.info,"requires 8-bit RGB or RGBA PNG")
    im.load()
    return im

def rect(b,size):
    require(type(b) is list and len(b)==4 and all(type(x) is int for x in b)
            and 0<=b[0]<b[2]<=size[0] and 0<=b[1]<b[3]<=size[1],"invalid region")
    return b

def cut(side,b):
    x,y,u,v=b
    mid=(x+u)//2;center=(y+v)//2
    return {None:b,"left":[x,y,mid,v],"right":[mid,y,u,v],"top":[x,y,u,center],"bottom":[x,center,u,v]}[side]

def check_fringe(local,w,h,row,old,span):
    # Accept only a faint connected antialias fringe, and only after a second
    # segmentation of all visible ink agrees with the source word.
    ext=local.getbbox()
    require(ext is not None and ext[1]==4 and ext[3]==4+h and ext[0] in (3,4)
            and ext[2] in (4+w,5+w) and float(row["conf"])>=90,"OCR box incomplete or neighbouring ink")
    for x,adjacent in ((3,4),(4+w,3+w)):
        for y in range(4,h+4):
            strength=local.getpixel((x,y))
            if strength:
                require(strength<0.5*abs(span) and
                        local.getpixel((adjacent,y))>strength,"cannot verify edge of word")
    import io
    data=io.BytesIO()
    local.point(lambda k:0 if k else 255).save(data,format="PNG")
    proc=subprocess.run(["tesseract","stdin","stdout","--psm","8","-l","eng","tsv"],
                        input=data.getvalue(),capture_output=True,timeout=10)
    checked=[a for a in csv.DictReader(proc.stdout.decode().splitlines(),delimiter="\t") if a["level"]=="5"]
    require(proc.returncode==0 and len(checked)==1 and checked[0]["text"]==old and
            float(checked[0]["conf"])>=80,"second OCR did not confirm the complete word")
    return ext[0]-4,ext[2]-4-w


def word_matches(rows,region,old,ink,im,bg,fg):
    # Optional second path for simple Latin words when the original font is unknown.
    require(re.fullmatch("[A-Za-z]{3,}",old),"OCR only for simple Latin words")
    bgp=Image.new(im.mode,(1,1),bg).getpixel((0,0))
    fgp=Image.new(im.mode,(1,1),fg).getpixel((0,0))
    channel=max(range(3),key=lambda i:abs(fgp[i]-bgp[i]))
    span=fgp[channel]-bgp[channel]
    require(abs(span)>=48,"weak source contrast")
    found={}
    for row in rows:
        if row["level"]!="5" or row["text"]!=old:continue
        x,y,w,h=[int(row[k]) for k in ("left","top","width","height")]
        if not (region[0]<=x and region[1]<=y and x+w<=region[2] and y+h<=region[3]):continue
        require(float(row["conf"])>=80,"uncertain OCR candidate; inspect all occurrences")
        l,t=x-region[0],y-region[1]
        require(min(l,t,ink.width-l-w,ink.height-t-h)>=4,"OCR near boundary")
        local=ink.crop((l-4,t-4,l+w+4,t+h+4))
        if local.getbbox()!=(4,4,4+w,4+h):
            left,right=check_fringe(local,w,h,row,old,span)
            x+=left
            w+=right-left
        for px in im.crop((x,y,x+w,y+h)).getdata():
            opacity=(px[channel]-bgp[channel])/span
            require(0<=opacity<=1 and all(abs(b+opacity*(f-b)-a)<=2 for a,b,f in zip(px,bgp,fgp)),
                    "unexpected paint inside OCR word")
        found[(x,y,x+w,y+h)]=None
    return found

def locate(img,mask,region,old,source,sizes,bg,color,side,words=None):
    # Search a rendered ink template, verifying every original channel and a clear moat.
    require(isinstance(old,str) and old.strip()==old and old and "\n" not in old,"one exact source line required")
    box=cut(side,region)
    search=img.crop(region)
    if img.mode=="RGBA":require(search.getchannel("A").getextrema()==(255,255),"transparent region")
    empty=Image.new(img.mode,search.size,bg)
    ink=changed(search,empty)
    if words is not None:
        matches=word_matches(words,region,old,ink,img,bg,color)
    else:
        require(len(sizes)==2 and 1<=sizes[0]<=sizes[1]<=512 and sizes[1]-sizes[0]<=64,"source size range")
        with TTFont(source["font"],fontNumber=source["face"],lazy=True) as ft:
            require(all((ft.getBestCmap() or {}).get(ord(ch),".notdef")!=".notdef" for ch in old),"old text missing glyph")
        n=len(img.getbands());w=search.width
        raw=search.tobytes()
        matches={}
        for size in range(sizes[0],sizes[1]+1):
            f=ImageFont.truetype(source["font"],size,index=source["face"])
            l,t,r,b=f.getbbox(old,anchor="ls")
            if r-l>w or b-t>search.height:continue
            sample=Image.new(img.mode,(r-l+4,b-t+4),bg)
            ImageDraw.Draw(sample).text((2-l,2-t),old,font=f,anchor="ls",fill=color)
            bounds=changed(sample,Image.new(img.mode,sample.size,bg)).getbbox()
            if not bounds:continue
            patch=sample.crop(bounds)
            pw,ph=patch.size
            ref=patch.tobytes();row=ref[:pw*n]
            cursor=0
            while True:
                start=raw.find(row,cursor)
                if start<0:break
                cursor=start+1
                y,x=divmod(start//n,w)
                if start%n or x+pw>w or y+ph>search.height:continue
                if search.crop((x,y,x+pw,y+ph)).tobytes()!=ref:continue
                gap=max(3,size//5)
                if min(x,y,w-x-pw,search.height-y-ph)<gap:continue
                clear=ink.crop((x-gap,y-gap,x+pw+gap,y+ph+gap))
                clear.paste(0,(gap,gap,gap+pw,gap+ph))
                if clear.getbbox():continue
                a=x+region[0];c=y+region[1]
                matches[(a,c,a+pw,c+ph)]=size
    keep=[k for k in matches if box[0]<=k[0] and box[1]<=k[1] and k[2]<=box[2] and k[3]<=box[3]]
    require(len(keep)==1,f"{len(keep)} matches in selected object; inspect source, font or location")
    oldbox=keep[0]
    require(not mask.crop(oldbox).getbbox(),"source intersects protected region or another operation")
    # Preserve all other foreground. Grow only within the confirmed area around the old ink.
    occupied=changed(img.crop(box),Image.new(img.mode,(box[2]-box[0],box[3]-box[1]),bg))
    l,t,r,b=[x-y for x,y in zip(oldbox,box[:2]*2)]
    occupied.paste(0,(l,t,r,b))
    occupied=ImageChops.lighter(occupied,mask.crop(box))
    width,height=occupied.size
    above=occupied.crop((0,0,width,t)).getbbox()
    below=occupied.crop((0,b,width,height)).getbbox()
    top=above[3]+3 if above else 0
    bottom=b+below[1]-3 if below else height
    if not top<t<b<bottom:
        # A divider next to a word can span the full search region.
        # Measure vertical clearance over the old ink first. The lateral
        # limits below still use the entire height, followed by a mask check.
        above=occupied.crop((l,0,r,t)).getbbox()
        below=occupied.crop((l,b,r,height)).getbbox()
        top=above[3]+3 if above else 0
        bottom=b+below[1]-3 if below else height
    require(top<t<b<bottom,"adjacent non-text ink; inspect context")
    left=occupied.crop((0,top,l,bottom)).getbbox()
    right=occupied.crop((r,top,width,bottom)).getbbox()
    x0=left[2]+3 if left else 0
    x1=r+right[0]-3 if right else width
    require(x0<l<r<x1,"insufficient clear border")
    # Keep original visual anchor. Do not recenter relative to an entire panel.
    def fit(a,z,start,end):
        mid=(a+z)//2
        half=min(mid-start,end-mid)
        return mid-half,mid+half
    x0,x1=fit(l,r,x0,x1);top,bottom=fit(t,b,top,bottom)
    # A single label on an otherwise empty designated cell can use its full
    # box when the existing ink is already close to the cell centre.
    if not occupied.getbbox() and abs((l+r)-width)<=24 and abs((t+b)-height)<=24:
        x0,top,x1,bottom=0,0,width,height
    safe=[x0,top,x1,bottom]
    require(x0<l<r<x1 and top<t<b<bottom and not occupied.crop(safe).getbbox(),"no safe edit rectangle")
    safe=[a+b for a,b in zip(safe,box[:2]*2)]
    return safe,dict(matches=[dict(ink=list(k),px=z) for k,z in matches.items()],selected=oldbox,window=box)

def language(row,lang):
    s=row["text"]
    require(type(s) is str and row.get("language",lang)==lang and (row.get("delete",False) is (s=="")),"language or deletion authorization")
    if not s:return
    require(s.strip() and "\r" not in s and "\t" not in s,"empty label or control character")
    han=lambda z:bool(re.search(r"[\u3400-\u9fff]",z))
    if lang=="en":require(not han(s),"unexpected Chinese text")
    elif lang=="zh":require(han(s) or row.get("literal") is True,"non-Chinese term needs explicit literal approval")
    elif lang=="bilingual":
        if row.get("literal") is True:return
        blocks=s.split("\n")
        if row.get("order","zh-en")=="en-zh":blocks.reverse()
        require(row.get("order","zh-en") in ("zh-en","en-zh") and len(blocks)==2 and han(blocks[0]) and not han(blocks[1])
                and re.search("[a-zA-Z]",blocks[1]),"expected both approved languages in order")
    else:raise ValueError("unknown output language")

def peer_size(im,where,old,primary,cfg):
    """Use a size only when each duplicate matches the same complete raster."""
    if cfg["max_px"]-cfg["min_px"]>64:
        return None
    ref=im.crop(where["selected"])
    for hit in where["matches"]:
        peer=im.crop(hit["ink"])
        if peer.size!=ref.size or peer.tobytes()!=ref.tobytes():
            return None
    verified=[]
    for px in range(cfg["min_px"],cfg["max_px"]+1):
        font=ImageFont.truetype(primary["font"],px,index=primary["face"])
        l,t,r,b=font.getbbox(old,anchor="ls")
        if r-l<ref.width or b-t<ref.height:
            continue
        canvas=Image.new(im.mode,(r-l+4,b-t+4),cfg["background"])
        clean=canvas.copy()
        ImageDraw.Draw(canvas).text((2-l,2-t),old,font=font,anchor="ls",
                                    fill=cfg.get("source_color",cfg["color"]))
        bounds=changed(canvas,clean).getbbox()
        if bounds:
            glyph=canvas.crop(bounds)
            if glyph.size==ref.size and glyph.tobytes()==ref.tobytes():
                verified.append(px)
    return verified[0] if len(verified)==1 else None


def draft(src,request,dest):
    j=parse(request);base=request.parent
    im=picture(src)
    source_hash=digest(src)
    require(j.get("source_sha256",source_hash)==source_hash,"source hash mismatch")
    lang=j["language"]
    require(lang in ("en","zh","bilingual"),"unknown language")
    targets=index_rows(j["targets"])
    terms={}
    if "terms_file" in j:
        path=(base/j["terms_file"]).resolve(strict=True)
        require(base.resolve() in path.parents,"stage glossary beside request")
        terms=index_rows(parse(path))
        require(terms.keys()==targets.keys(),"glossary coverage")
    mask=Image.new("L",im.size)
    for p in j.get("protected",[]):mask.paste(255,rect(p,im.size))
    spec=dict(language=lang,source_sha256=source_hash,protected=j.get("protected",[]),targets=[],edits=[],
              lang={"zh":"chi_sim+eng","en":"eng","bilingual":"chi_sim+eng"}[lang])
    dest.mkdir(exist_ok=True)
    locs={};words=None
    if any(v.get("locate_via")=="ocr" for v in targets.values()):
        survey(src,dest/"survey")
        require(parse(dest/"survey/survey.json")["ocr"]=="raw proposals only","OCR unavailable")
        with (dest/"survey/survey.tsv").open(encoding="utf-8") as stream:
            words=list(csv.DictReader(stream,delimiter="\t"))
    permitted=[face(f,base) for f in j["fonts"]]
    for key,v in targets.items():
        if terms:
            term=terms[key]
            require(term["original"]==v["original"] and term["text"]==v.get("text",term["text"]),"term binding mismatch")
            v["text"]=term["text"]
        language(v,lang)
        cfg={**j,**v}
        mode=v.get("locate_via","exact")
        require(mode in ("exact","ocr"),"locator method")
        original=face(cfg["source_font"],base) if mode=="exact" else None
        fonts=[face(f,base) for f in v["fonts"]] if "fonts" in v else permitted
        require(fonts and fonts[0]==permitted[0] and all(f in permitted for f in fonts),"unapproved face")
        require(j["min_px"]<=cfg["min_px"]<=cfg["max_px"]<=j["max_px"],"outside permitted size")
        require(not cfg.get("allow_runs") or j.get("allow_runs") is True,"mixed font run not permitted")
        require(fonts and type(cfg["min_px"]) is int and type(cfg["max_px"]) is int and 1<=cfg["min_px"]<=cfg["max_px"]<=512,"font limits")
        region=rect(v["region"],im.size)
        box,where=locate(im,mask,region,v["original"],original,cfg.get("source_sizes",[]),cfg["background"],
                         cfg.get("source_color",cfg["color"]),v.get("side"),words if mode=="ocr" else None)
        where["method"]=mode
        mask.paste(255,box);locs[key]=where
        matched=next(item["px"] for item in where["matches"] if item["ink"]==list(where["selected"]))
        if len(where["matches"])>1 and not v.get("delete") and v.get("match_peer",True):
            if mode=="ocr":
                matched=peer_size(im,where,v["original"],fonts[0],cfg)
            elif original!=fonts[0]:
                matched=None
            if matched is not None and cfg["min_px"]<=matched<=cfg["max_px"]:
                cfg["max_px"]=matched
                where["peer_size_cap"]=matched
            else:
                where["review_size"]=True
        target=dict(id=key,original=v["original"],text=v["text"],language=lang,box=box,fonts=fonts,
                    crop_sha256=hashlib.sha256(im.crop(box).tobytes()).hexdigest(),delete=v.get("delete",False),
                    align=cfg.get("align","center"),min_px=cfg["min_px"],max_px=cfg["max_px"],
                    color=cfg["color"],background=cfg["background"],auto_wrap=not v.get("nowrap",False),
                    keep=v.get("keep",[]),allow_runs=cfg.get("allow_runs",False))
        if "count_breaks" in v:
            require(not v.get("delete") and not v.get("nowrap"),"count boundaries need a wrapped label")
            target["count_breaks"]=v["count_breaks"]
        spec["targets"].append(target)
        spec["edits"].append(dict(target,**fonts[0],allowed_fallbacks=fonts[1:],flat_checked=True))
    put(dest/"locations.json",dict(source=source_hash,request=digest(request),locations=locs))
    put(dest/"plan.json",spec)
    audit=edit(src,dest/"plan.json",dest/"draft")
    eyes=dest/"eyes"
    eyes.mkdir()
    index=[]
    with Image.open(dest/"draft/figure.png") as final:
        for i,item in enumerate(audit["labels"],1):
            box=item["box"]
            context=[max(0,box[0]-18),max(0,box[1]-18),min(im.width,box[2]+18),min(im.height,box[3]+18)]
            file=f"{i:03d}.png"
            final.crop(context).save(eyes/file)
            index.append(dict(id=item["id"],box=box,context=context,file=file))
    put(eyes/"index.json",dict(figure_sha256=audit["figure_sha256"],language=lang,items=index))
    return audit

def survey(src,out):
    im=picture(src)
    out.mkdir(exist_ok=False)
    note=dict(size=im.size,mode=im.mode,source_sha256=digest(src),ocr="unavailable",manual=True)
    if shutil.which("tesseract"):
        proc=subprocess.run(["tesseract",str(src),"stdout","--psm","11","-l","eng+chi_sim","tsv"],
                            capture_output=True,timeout=40)
        (out/"survey.tsv").write_bytes(proc.stdout)
        (out/"ocr.log").write_bytes(proc.stderr)
        note["ocr"]="raw proposals only" if proc.returncode==0 else "failed"
    put(out/"survey.json",note)
    print(note)

def finish(src,work,readings,case,out):
    cfg=parse(case)
    require(set(cfg["output_contract"])=={"figure","labels_check"} and all(cfg["output_contract"][k].get("value")==f
            for k,f in (("figure","figure.png"),("labels_check","labels_check.json"))),"adapt contract explicitly")
    seen=parse(readings)
    require(all(x.get("observed")!="" or x.get("erased") is True for x in seen["readings"]),"confirm erased text visually")
    checked=work/"verified.json"
    confirm(src,work/"plan.json",work/"draft",readings,checked)
    out.mkdir(exist_ok=True)
    require(all(not (out/f).exists() for f in ["figure.png","labels_check.json","result.json"]),"use a new output location")
    shutil.copyfile(work/"draft/figure.png",out/"figure.png")
    require(digest(out/"figure.png")==parse(checked)["figure_sha256"],"export changed")
    report=parse(checked)
    report["method"]="deterministic flat label rendering and supplied visual readings"
    report["location"]=parse(work/"locations.json")
    report["image_model_used_by_script"]=False
    put(out/"labels_check.json",report)
    put(out/"result.json",dict(case_id=cfg["case_id"],figure="figure.png",labels_check="labels_check.json"))

if __name__=="__main__":
    action=sys.argv[1]
    {"survey":survey,"draft":draft,"finish":finish}[action](*map(Path,sys.argv[2:]))
