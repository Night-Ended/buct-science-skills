"""A single operator sheet, optional local edit crops, then review of the actual PNG."""
from pathlib import Path
import json,sys,shutil
from PIL import Image
from contract import parse,digest
from labels import edit,index_rows,changed
from review import confirm
from inspect_final import inspect


def check(ok,reason):
    if not ok:
        raise ValueError(reason)


def write(p,obj):
    with p.open("x",encoding="utf8") as f:
        json.dump(obj,f,ensure_ascii=False,indent=2)


def asset(root,file):
    p=(root/file).resolve(strict=True)
    check(root.resolve() in p.parents and p.is_file(),"input path")
    return p


def compile_plan(src,sheet,local):
    s=parse(sheet);language=s["language"];original=digest(src)
    check(language in ("zh","en","bilingual"),"confirm language")
    check(original==s.get("source_sha256",original),"source differs")
    manifest=src.parent/"case.json"
    signed=False
    if manifest.is_file():
        for entry in parse(manifest).get("input_files",[]):
            if not isinstance(entry,dict) or not entry.get("sha256"):continue
            p=asset(src.parent,entry["path"].removeprefix("/input/"))
            check(digest(p)==entry["sha256"] and p.stat().st_size==entry.get("bytes",p.stat().st_size),"source mismatch "+p.name)
            signed|=p==src.resolve()
    check(signed or s.get("source_sha256")==original,"bind the original by digest")
    check(not set(s)-set(("language","protected","style","labels","source_sha256","lexicon","old_color","flat_checked")),"unknown sheet field")
    rows=index_rows(s["labels"])
    authority=None
    if s.get("lexicon"):
        f=asset(src.parent,s["lexicon"])
        table=parse(f)
        check(table["language"]==language,"wrong lexicon language")
        authority=table["entries"]
        check(set(authority)==set(rows),"check target IDs against requested entries")
    targets=[];edits=[]
    im=Image.open(src)
    check(im.mode in ("RGB","RGBA") and getattr(im,"n_frames",1)==1,"use single RGB(A) working image")
    used=Image.new("L",im.size)
    def box(b):
        x,y,r,bottom=b
        check(all(type(t)is int for t in b) and 0<=x<r<=im.width and 0<=y<bottom<=im.height,"invalid rectangle")
        return b
    for b in s["protected"]:used.paste(255,box(b))
    for key,row in rows.items():
        check(isinstance(key,str) and key.strip() and row.get("object"),"identify owner and id")
        q={**s.get("style",{}),**row}
        check(not (set(q)-set("id object box text original fonts color background old_color min_px max_px align allow_runs delete wrap layouts padding flat_checked".split())),"unsupported field; check spelling")
        if authority is not None:
            ref=authority[key]
            check(set(ref)<=set("original text object box delete".split()),"unsupported dictionary fields")
            for field in ("original","text","object","box","delete"):
                if field in ref:
                    check(field not in q or q[field]==ref[field],"term/owner mismatch "+key)
                    q[field]=ref[field]
            check("original" in ref and "text" in ref,"incomplete entry")
            check(bool(ref.get("delete",False))==bool(q.get("delete",False)),"deletion permission")
        check(isinstance(q["original"],str) and isinstance(q["text"],str),"exact text strings")
        b=box(q["box"]);check(used.crop(b).getbbox() is None,"overlap or protected area "+key)
        used.paste(255,b)
        check((q.get("delete") is True and q["text"]=="") or
              (q.get("delete",False) is False and q["text"].strip()),"deletion or blank "+key)
        check(not q.get("wrap") or ("\n" not in q["text"] and not q.get("layouts")),"hard breaks take precedence")
        q.update(language=language,measure=True,old_color=q.get("old_color",s.get("old_color")))
        if local:
            check(q.get("flat_checked",s.get("flat_checked")) is True,"inspect actual background")
            q.update(flat_checked=True)
        fonts=q["fonts"]
        for f in fonts:
            check(set(f)<=set(("font","face","sha256")) and Path(f["font"]).is_absolute(),"supply absolute font file")
        if not fonts and q.get("delete") is not True:raise ValueError("confirm typeface")
        targets.append(q)
        edits.append({**q,**(fonts[0] if fonts else {}),"allowed_fallbacks":fonts[1:]})
    return dict(source_sha256=original,sheet_sha256=digest(sheet),case_sha256=digest(manifest) if manifest.is_file() else None,language=language,protected=s["protected"],
                targets=targets,edits=edits,lexicon_sha256=(digest(asset(src.parent,s["lexicon"])) if authority is not None else None))


def prepare(src,sheet,job,local):
    plan=compile_plan(src,sheet,local)
    job.mkdir(exist_ok=False)
    write(job/"plan.json",plan)
    shutil.copyfile(sheet,job/"sheet.json")
    if local:
        audit=edit(src,job/"plan.json",job/"draft")
        print("Inspect draft/figure.png",audit["figure_sha256"])
        return
    im=Image.open(src);items=[]
    for i,q in enumerate(plan["targets"]):
        l,t,r,b=q["box"]
        a,c=max(0,l-40),max(0,t-40)
        crop=im.crop((a,c,min(im.width,r+40),min(im.height,b+40)))
        roi=[l-a,t-c,r-a,b-c]
        mask=Image.new("L",crop.size)
        mask.paste(255,roi)
        crop.save(job/f"{i}.png");mask.save(job/f"{i}-mask.png")
        items.append(dict(index=i,id=q["id"],object=q["object"],original=q["original"],target=q["text"],
                          editable=roi,context_size=crop.size,mask="255 = edit, 0 = hold"))
    write(job/"crops.json",items)


def collect(src,job,returns):
    plan=parse(job/"plan.json")
    check(plan["source_sha256"]==digest(src),"wrong source")
    im=Image.open(src);out=im.copy();log=[]
    for q,c in zip(plan["targets"],parse(job/"crops.json"),strict=True):
        file=returns/(str(c["index"])+".png");p=Image.open(file)
        check(q["id"]==c["id"] and p.format=="PNG" and p.mode==im.mode and p.n_frames==1 and list(p.size)==c["context_size"],"wrong return")
        cut=p.crop(c["editable"]);prior=im.crop(q["box"])
        check(prior.size==cut.size and changed(prior,cut).getbbox(),"check local dimensions and change")
        out.paste(cut,q["box"])
        log.append(dict(id=q["id"],file=file.name,sha256=digest(file)))
    d=job/"external";d.mkdir()
    out.save(d/"figure.png",**{k:im.info[k] for k in ("dpi","icc_profile") if k in im.info})
    write(d/"returns.json",log)
    print("Inspect external/figure.png",digest(d/"figure.png"))


def finish(src,job,readings,out):
    out.mkdir(exist_ok=True,parents=True)
    check(not any(out.iterdir()),"use fresh output")
    cfg=job/"plan.json"
    check(compile_plan(src,job/"sheet.json",not (job/"external").exists())==parse(cfg),"source, sheet or vocabulary changed")
    fields=parse(src.parent/"case.json")
    contract=fields["output_contract"]
    check(isinstance(contract,dict) and set(contract)=={"figure","labels_check"} and
          all(contract[k].get("value")==v for k,v in (("figure","figure.png"),("labels_check","labels_check.json"))),
          "different contract; assemble using native commands")
    dest=job/"checked.json"
    if (job/"external").exists():
        d=job/"external"
        inspect(src,cfg,d/"figure.png",readings,dest)
    else:
        d=job/"draft"
        confirm(src,cfg,d,readings,dest)
    audit=parse(dest);p=parse(cfg)
    audit["sheet_sha256"]=p["sheet_sha256"];audit["lexicon_sha256"]=p["lexicon_sha256"]
    context=index_rows(p["targets"])
    for rec in audit["labels"]:rec["object"]=context[rec["id"]]["object"]
    shutil.copyfile(d/"figure.png",out/"figure.png")
    check(digest(out/"figure.png")==audit["figure_sha256"],"copy changed")
    write(out/"labels_check.json",audit)
    write(out/"result.json",dict(case_id=fields["case_id"],figure="figure.png",labels_check="labels_check.json"))


if __name__=="__main__":
    command,*args=sys.argv[1:]
    args=list(map(Path,args))
    if command in ("draft","prepare"):prepare(*args,local=command=="draft")
    elif command=="collect":collect(*args)
    elif command=="finish":finish(*args)
    else:raise SystemExit("draft|prepare SOURCE SHEET JOB   collect SOURCE JOB RETURNS   finish SOURCE JOB READINGS OUT")
