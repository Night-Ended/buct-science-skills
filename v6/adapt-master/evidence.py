"""Trace source slides and literal citation locations, without inventing reasons or facts."""
from pathlib import Path
from decimal import Decimal
import csv
import re
import fitz
from contract import digest
from native import need

def compact(value):
    return ''.join(str(value).split()).replace('−','-')

def inside(root, filename):
    p=(root/filename).resolve()
    need(root.resolve() in p.parents and p.is_file(),"missing input: "+str(filename))
    return p

def trace(root, material, original, audit, seconds, reviews=None):
    # Statements and proof are tied to the actual source. An excerpt only
    # establishes its location. The user must still judge the interpretation.
    if reviews is not None:
        need(isinstance(reviews,list),"expected a list of checked paraphrases")
    todo=[]
    checked=iter(reviews or [])
    deck_sha=digest(original)
    references=[]
    warnings=[]
    pdfs={p.name:p for p in root.rglob("*") if p.is_file() and p.suffix.lower()==".pdf"}
    cache={}
    data=material.get("data",material.get("primary"))
    csvpath=inside(root,data) if isinstance(data,str) and data.lower().endswith(".csv") else None
    if csvpath:
        with csvpath.open(encoding="utf-8-sig",newline="") as f:
            log=list(csv.reader(f))
        need(log and len(log)>1 and all(len(r)==len(log[0]) for r in log),"check CSV dimensions")
    for i,row in enumerate(audit['pages']):
        title=next(s["text"] for s in row['slots'] if s['kind']=='title')
        sources=[f"{original.relative_to(root)} slide {i+1} shapes "+','.join(str(s['source']) for s in row['slots'])]
        entries=[('notes',row['notes'])]+[(str(s['source']),s['text']) for s in row['slots'] if 'text' in s]
        if not row["notes"]:
            warnings.append(f"p.{i+1}: no notes in source")
        matches=[]
        for label,text in entries:
            for ref in re.finditer(r"([\w.-]+\.pdf)\s+(?:pp?\.?|第)\s*(\d+)(?!\d)",text,re.I):
                name,n=ref[1],int(ref[2])
                need(name in pdfs and sum(p.name==name for p in root.rglob("*"))==1,"missing or ambiguous citation "+name)
                if name not in cache:
                    with fitz.open(pdfs[name]) as doc:
                        cache[name]=[p.get_text() for p in doc]
                need(1<=n<=len(cache[name]),f"p.{i+1} citation outside {name}")
                raw=cache[name][n-1]
                excerpt=text[:ref.start()].rstrip(" [（(").strip()
                literal=bool(excerpt and compact(excerpt) in compact(raw))
                match=dict(object=label,file=name,page=n,literal=literal,source_sha256=digest(pdfs[name]))
                status="literal"
                if not literal:
                    status="location only"
                    item=dict(slide=i+1,object=label,file=name,page=n,statement=text,
                              source_sha256=match["source_sha256"],deck_sha256=deck_sha)
                    if reviews is None:
                        todo.append(dict(item,quote="",assessment=""))
                        warnings.append(f"p.{i+1} {label}: verify paraphrase against {name} p.{n}")
                    else:
                        record=next(checked,None)
                        need(isinstance(record,dict) and all(type(record.get(k))==type(v) and record[k]==v for k,v in item.items()),
                             "review must match source, text, position and order")
                        quote,reason=record.get("quote"),record.get("assessment")
                        need(isinstance(quote,str) and compact(quote) and compact(quote) in compact(raw),"excerpt not found on cited page")
                        need(isinstance(reason,str) and reason.strip(),"explain support and limits")
                        match.update(quote=quote,assessment=reason)
                        status="review supplied, excerpt located"
                sources.append(f"{label} -> {name} p. {n} ({status})")
                matches.append(match)
        if pdfs and not matches:
            warnings.append(f"p.{i+1}: no explicit paper location; manual mapping needed")
        row['citations']=matches
        for obj in row['slots']:
            if 'bindings' in obj:
                for ser in obj['bindings']:
                    sources.append("embedded "+' / '.join(ser[k]['range'] for k in ['tx','cat','val']))
                if csvpath:
                    series=obj['bindings']
                    need(len(series)+1==len(log[0]),"check CSV series count")
                    for j,ser in enumerate(series,1):
                        name=ser['tx']['values'][0]
                        need(log[0][j]==name or log[0][j].startswith(name+'_'),"CSV series mismatch")
                        if log[0][j]!=name:
                            suffix=log[0][j][len(name)+1:]
                            axis=obj.get("value_axis_title","").strip()
                            if not suffix or not axis.endswith(("("+suffix+")","["+suffix+"]","（"+suffix+"）")):
                                warnings.append(f"p.{i+1}: verify CSV column {log[0][j]} against {name} and axis {axis!r}")
                        need([str(v) for v in ser['cat']['values']]==[r[0] for r in log[1:]],"CSV categories mismatch")
                        need([Decimal(str(v)) for v in ser['val']['values']]==[Decimal(r[j]) for r in log[1:]],"CSV values mismatch")
                    sources.append(f"{csvpath.name} rows 1-{len(log)}")
            if csvpath and 'table' in obj:
                if obj['table']==log:
                    sources.append(f"{csvpath.name} rows 1-{len(log)}")
                else:
                    warnings.append(f"p.{i+1}: check table against supporting data")
        references.append(dict(page=i+1,claim=title,sources=sources,seconds=seconds[i],notes=row['notes'],
                               changes=[dict(master=row["master"],layout=row["layout"],theme=row["theme"],
                                             mapping=[{k:v for k,v in o.items() if k in ('source','kind','idx','pt')} for o in row["slots"]])],
                               uncertainty="Original wording retained. Check interpretation and figure context against the cited material."))
    need(not list(checked),"unused citation reviews")
    return references,warnings,todo

def check_print(pdf_path, p, config, order):
    defects={}
    with fitz.open(pdf_path) as pdf:
        for i,(slide,page,row) in enumerate(zip(p.slides,pdf,config["pages"],strict=True)):
            bad={}
            for key,spec in row["slots"].items():
                ph=slide.placeholders[int(key)]
                x,y,w,h=[v/12700 for v in (ph.left,ph.top,ph.width,ph.height)]
                area=fitz.Rect(x,y,x+w,y+h)
                def read(rect):
                    return compact(page.get_text(clip=rect+(-2,-2,2,2)))
                printed=read(area)
                if ph.has_text_frame:
                    if not all(compact(line) in printed for line in ph.text.splitlines()):
                        bad[key]="text crosses box or is missing"
                    # Use the renderer, not just approximate character widths. With
                    # an approved smaller step, avoid cramped titles and dangling
                    # citation numbers even when the words remain extractable.
                    lines=[s.strip() for s in page.get_text(clip=area).splitlines() if s.strip()]
                    sizes=order.get(spec['kind']+'_steps',[])
                    if lines and sizes and spec.get('pt',0)>min(sizes):
                        if spec['kind']=='title' and len(lines)>2 and h<108:
                            bad[key]="cramped title"
                        if len(lines)>1 and re.fullmatch(r"\d+[\]）)]",lines[-1]):
                            bad[key]="isolated reference number"
                elif ph.has_table:
                    top=y
                    for r in ph.table.rows:
                        left=x
                        for cell,col in zip(r.cells,ph.table.columns):
                            rect=fitz.Rect(left,top,left+col.width/12700,top+r.height/12700)
                            if not all(compact(line) in read(rect) for line in cell.text.splitlines()):
                                bad[key]="cell text outside grid"
                            left+=col.width/12700
                        top+=r.height/12700
                elif ph.has_chart:
                    chart=ph.chart
                    labels=[]
                    if chart.has_legend:
                        labels.extend(s.name for s in chart.series)
                    if chart.category_axis.visible:
                        labels.extend(str(c.label) for c in chart.plots[0].categories)
                    for axis in (chart.value_axis,chart.category_axis):
                        if axis.has_title:
                            labels.append(axis.axis_title.text_frame.text)
                    if any(compact(t) not in printed for t in labels):
                        bad[key]="chart labels outside frame or missing"
                elif ph.element.tag.endswith("}pic"):
                    if not any(area.intersects(fitz.Rect(img['bbox'])) for img in page.get_image_info()):
                        bad[key]="picture absent in export"
            for name in ['brand','footer']:
                if order.get(name):
                    need(compact(order[name]) in compact(page.get_text()),f"missing {name} on slide {i+1}")
            if order.get("page_numbers"):
                need(str(i+1) in [v.strip() for v in page.get_text().splitlines()],f"missing number on slide {i+1}")
            if bad:
                defects[i]=bad
    return defects
