"""Select stable placeholder mappings from the actual slide masters and source."""
import math
from pptx.enum.shapes import PP_PLACEHOLDER as P
from slots import TITLE, fit, require
from richtext import inspect_slide

ALLOWED = {
    "title":TITLE, "body":(P.BODY,P.SUBTITLE,P.OBJECT),
    "picture":(P.OBJECT,P.PICTURE), "chart":(P.OBJECT,P.CHART), "table":(P.OBJECT,P.TABLE)
}

def bounds(x):
    return tuple(v/12700 for v in (x.left,x.top,x.width,x.height))

def collision(a,b):
    x,y,w,h=a
    l,t,u,v=b
    return min(x+w,l+u)-max(x,l)>1 and min(y+h,t+v)-max(y,t)>1

def table_size(shape, box, steps):
    if not steps:
        return None
    t=shape.table
    for size in steps:
        require(size>=14,"unauthorized table shrink")
        for r in t.rows:
            limit=box[3]*r.height/shape.height-8
            def needed(col,cell):
                width=box[2]*col.width/shape.width-16
                if width<12:
                    return math.inf
                return size*1.28*sum(max(1,math.ceil(sum(.65 if c.isascii() else 1 for c in line)*size/width)) for line in cell.text.splitlines())
            if any(needed(c,v)>limit for c,v in zip(t.columns,r.cells)):
                break
        else:
            return size
    raise ValueError("table will not fit")

def rank(slide, src, target, order, i):
    inspect_slide(slide)
    objects=[x for x in slide.shapes if not (x.has_text_frame and not x.text)]
    require(objects and len(objects)<=10,"need one to ten objects per slide")
    require(len({x.shape_id for x in objects})==len(objects),"duplicate source ID")
    heads=[x for x in objects if x.is_placeholder and x.placeholder_format.type in TITLE]
    if not heads and order.get('title_ids'):
        heads=[x for x in objects if x.has_text_frame and x.shape_id==order['title_ids'][i]]
    require(len(heads)==1,"identify a unique source title, or supply reviewed title_ids")
    def kind(obj):
        if obj==heads[0]:
            return "title"
        if obj.has_chart:
            return "chart"
        if obj.has_table:
            return "table"
        return "body" if obj.has_text_frame else "picture"
    W,H=target.slide_width/12700,target.slide_height/12700
    found=[]
    for mi,master in enumerate(target.slide_masters):
        for li,layout in enumerate(master.slide_layouts):
            if order.get("layouts") and order["layouts"][i]!=layout.name:
                continue
            if "allowed_layouts" in order and layout.name not in order["allowed_layouts"]:
                continue
            if "master" in order and mi!=order["master"]:
                continue
            allph=list(layout.placeholders)
            kinds={x.placeholder_format.type for x in allph}
            if (order.get("footer") and P.FOOTER not in kinds) or (order.get("page_numbers") and P.SLIDE_NUMBER not in kinds):
                continue
            if len({x.placeholder_format.idx for x in allph})!=len(allph):
                continue
            def has_box(x):
                return None not in [x.left,x.top,x.width,x.height]
            ph=[x for x in allph if x.placeholder_format.type in {k for group in ALLOWED.values() for k in group} and has_box(x)]
            if len(ph)<len(objects):
                continue
            reserved=[bounds(x) for x in allph if has_box(x) and
                      ((x.placeholder_format.type==P.FOOTER and order.get("footer")) or
                       (x.placeholder_format.type==P.SLIDE_NUMBER and order.get("page_numbers")))]
            for group in (master.shapes,layout.shapes):
                for logo in group:
                    if not logo.is_placeholder and has_box(logo) and (logo.element.tag.endswith('}pic') or (logo.has_text_frame and logo.text.strip())):
                        if logo.width*logo.height<target.slide_width*target.slide_height*.35:
                            reserved.append(bounds(logo))
            # Bounded assignment. Smaller source-target center distance breaks ties.
            frontier=[(-8*(len(ph)-len(objects)),{},reserved)]
            for x in sorted(objects,key=lambda z:(kind(z)=='body',z.top,z.left)):
                role=kind(x)
                pairs=[]
                for y in ph:
                    typ=y.placeholder_format.type
                    if typ not in ALLOWED[role]:
                        continue
                    box=bounds(y)
                    a,b,w,h=box
                    if min(a,b,w-1,h-1,W-a-w,H-b-h)<-0.5:
                        continue
                    idx=str(y.placeholder_format.idx)
                    d=abs((x.left+x.width/2)/src.slide_width-(a+w/2)/W)+abs((x.top+x.height/2)/src.slide_height-(b+h/2)/H)
                    score=-15*d
                    size=None
                    try:
                        if role in ('title','body'):
                            size=fit(y,x.text,order.get(role+'_steps'),probe=True)
                            score+=(size or 0)*.85
                            if role=='title':
                                score+=24 if (i==0)==(typ==P.CENTER_TITLE) else -28
                        else:
                            usable=w*h
                            if role=='table':
                                size=table_size(x,box,order.get('table_steps'))
                                score+=12*min(1,w/(.75*W))
                            if role=='chart':
                                if w<200 or h<140:
                                    continue
                                score+=18*min(1,h/280,w/400)
                            if role=='picture':
                                px,py=x.image.size
                                usable=min(w/px,h/py)**2*px*py
                            score+=85*usable/(W*H)
                    except ValueError:
                        continue
                    spec={'from':x.shape_id,'kind':role}
                    if size is not None:
                        spec['pt']=size
                    pairs.append((idx,spec,box,score))
                frontier=sorted([(s+weight,{**mapping,idx:spec},boxes+[box])
                                 for s,mapping,boxes in frontier for idx,spec,box,weight in pairs
                                 if idx not in mapping and not any(collision(box,z) for z in boxes)],
                                key=lambda v:-v[0])[:32]
                if not frontier:
                    break
            for score,mapping,_ in frontier[:4]:
                found.append((score,dict(source_page=i+1,master=mi,layout=li,layout_name=layout.name,slots=mapping)))
    require(found,f"page {i+1}: no compatible layout at permitted sizes, review overlap or capacity")
    return [row for _,row in sorted(found,key=lambda v:-v[0])]

def reduce_or_change(candidates, index, order, notices):
    """Try only smaller authorized text steps or the next legal mapping."""
    row=candidates[index]
    changed=False
    for key,spec in row["slots"].items():
        if key not in notices:
            continue
        note=notices[key]
        if isinstance(note,dict) and note.get('action')=='earlier_break':
            require(spec['kind']=='body' and not spec.get('inset_checked'),'duplicate adjustment')
            spec['extra_inset_pt']=note['extra_pt']
            spec['inset_checked']=True
            changed=True
            continue
        if not spec.get("pt"):
            continue
        spec.pop('extra_inset_pt',None)
        steps=order.get(spec["kind"]+"_steps",[])
        smaller=[v for v in steps if v<spec["pt"]]
        if smaller:
            spec['pt']=max(smaller)
            changed=True
    if changed:
        return index
    require(index+1<len(candidates),f"page {row['source_page']}: no safe rendering")
    return index+1
