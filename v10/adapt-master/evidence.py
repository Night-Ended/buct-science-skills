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

def norm(v):
    import unicodedata
    return ' '.join(unicodedata.normalize('NFC',v).replace('−','-').split())

def pages(path):
    if path.suffix.lower()=='.pdf':
        with fitz.open(path) as doc:
            # Keep full text blocks intact, including any negation on a preceding line.
            return [[b[4].strip() for b in p.get_text('blocks') if b[6]==0 and b[4].strip()] for p in doc]
    need(path.suffix.lower() in ('.md','.txt'),'expected a text or PDF document')
    return [[s.strip() for s in t.splitlines() if s.strip()] for t in path.read_text(encoding='utf-8-sig').split('\f')]

CITE=re.compile(r'\[([^\[\]/\\\n]+\.(?:pdf|md|txt))\s+(?:p\.?|第)\s*(\d+)\s*页?\]',re.I)

def supported(statement,blocks):
    # Whole source blocks in order, never a substring, inferred sign or partial unit.
    q=norm(statement)
    if not q:return []
    for i in range(len(blocks)):
        chunk=''
        for j in range(i,len(blocks)):
            chunk=norm(chunk+' '+blocks[j])
            if chunk==q:return list(range(i+1,j+2))
            if not q.startswith(chunk+' '):break
    return []

def trace(root, material, original, audit, seconds, reviews=None,article=None):
    # Statements and proof are tied to the actual source. An excerpt only
    # establishes its location. The user must still judge the interpretation.
    if reviews is not None:
        need(isinstance(reviews,list),"expected a list of checked paraphrases")
    todo=[]
    checked=iter(reviews or [])
    deck_sha=digest(original)
    if article:
        import hashlib,json
        deck_sha=hashlib.sha256(json.dumps(article,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    references=[]
    warnings=[]
    documents=[p for p in root.rglob("*") if p.is_file() and p.name!="task.md" and p.suffix.lower() in (".pdf",".md",".txt")]
    cache={}
    data=material.get("data",material.get("primary"))
    csvpath=inside(root,data) if isinstance(data,str) and data.lower().endswith(".csv") else None
    if csvpath:
        with csvpath.open(encoding="utf-8-sig",newline="") as f:
            log=list(csv.reader(f))
        need(log and len(log)>1 and all(len(r)==len(log[0]) for r in log),"check CSV dimensions")
    for i,row in enumerate(audit['pages']):
        title=next(s["text"] for s in row['slots'] if s['kind']=='title')
        sources=([f"{original.relative_to(root)} slide {i+1} shapes "+','.join(str(s['source']) for s in row['slots'])]
                 if article is None else [f"{article[i]['file']} page {article[i]['page']} via evidence/article.json"])
        entries=[('notes',row['notes'])]+[(s['kind']+' #'+str(s['source']),s['text']) for s in row['slots'] if 'text' in s]
        anchored={label:list(CITE.finditer(text)) for label,text in entries}
        allrefs={(m[1],int(m[2])) for ms in anchored.values() for m in ms}
        matches=[]
        if not allrefs:warnings.append(f"p.{i+1}: no explicit paper location; verify against source")
        for label,text in entries:
            refs=anchored[label]
            own={(m[1],int(m[2])) for m in refs}
            possible=own or allrefs
            if len(possible)!=1:
                warnings.append(f"p.{i+1} {label}: missing or ambiguous reference")
                matches.append(dict(object=label,literal=False,statement=text,locations=sorted(possible)))
                continue
            name,n=next(iter(possible))
            found=[p for p in documents if p.name==name]
            valid=len(found)==1
            if valid and name not in cache:cache[name]=pages(found[0])
            if not valid or not 1<=n<=len(cache[name]):
                warnings.append(f"p.{i+1} {label}: unresolved {name} p.{n}")
                matches.append(dict(object=label,file=name,page=n,literal=False,statement=text))
                continue
            blocks=cache[name][n-1]
            excerpt=text[:refs[0].start()] if refs else text
            tail=bool(refs and (len(refs)!=1 or text[refs[0].end():].strip()))
            ids=[] if tail else supported(excerpt,blocks)
            match=dict(object=label,file=name,page=n,literal=bool(ids),source_sha256=digest(found[0]),
                       blocks=ids,statement=text,explicit=bool(refs),trailing_text=tail)
            if not ids:
                item=dict(slide=i+1,object=label,file=name,page=n,statement=text,
                          source_sha256=match["source_sha256"],deck_sha256=deck_sha)
                todo.append(dict(item,quote="",assessment=""))
                reason="text after citation or multiple citations" if tail else "no exact source block; check sign, magnitude, unit, negation and scope"
                warnings.append(f"p.{i+1} {label}: {reason} at {name} p.{n}")
                if reviews is not None:
                    record=next(checked,None)
                    need(isinstance(record,dict) and all(type(record.get(k))==type(v) and record[k]==v for k,v in item.items()),
                         "review must match source, text, position and order")
                    quote,reason=record.get("quote"),record.get("assessment")
                    need(isinstance(quote,str) and supported(quote,blocks),"need a whole original block")
                    need(isinstance(reason,str) and reason.strip(),"explain support and limits")
                    match.update(quote=quote,assessment=reason)
            if label=='notes' and not refs:warnings.append(f"p.{i+1}: missing explicit notes citation")
            sources.append(f"{label} -> {name} p. {n} "+(f"blocks {ids}" if ids else "location only"))
            matches.append(match)
        row['citations']=matches
        row['all_text_located']=bool(matches) and all(m['literal'] for m in matches)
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
                    actual=obj['table']
                    if len(actual)==len(log) and all(len(a)==len(b) for a,b in zip(actual,log)):
                        for r,(a,b) in enumerate(zip(actual,log),1):
                            for c,(u,v) in enumerate(zip(a,b),1):
                                if u!=v:
                                    warnings.append(f"p.{i+1} table R{r}C{c}: {u!r} vs {csvpath.name} {v!r}")
        references.append(dict(page=i+1,claim=title,text_evidence=matches,all_text_located=row["all_text_located"],sources=sources,seconds=seconds[i],notes=row['notes'],
                               changes=[dict(master=row["master"],layout=row["layout"],theme=row["theme"],
                                             mapping=[{k:v for k,v in o.items() if k in ('source','kind','idx','pt')} for o in row["slots"]])],
                               uncertainty="Original wording retained. Check interpretation and figure context against the cited material."))
    need(not list(checked),"unused citation reviews")
    return references,warnings,todo

def separated_quantity(text, lines):
    # Only an adjacent number/unit in the source may trigger a typography change.
    unit = r"(?:[kMGTmunpµμ]?Pa|[kMGTmunpµμ]?Hz|(?:da|[kMGTmunpµμcdh])?m(?:[²³]|/[hs](?:²)?)?|[kMGTmunpµμ]?s|[kMGTmunpµμ]?g|kg/m[³3]|min|h|°[CF]|%|[kMGTmunpµμ]?[VWAJL])"
    pair = re.compile(r"(?<![\w.])([+−-]?\d+(?:[.,]\d+)?(?:[eE][+−-]?\d+)?)[ \t\u00a0\u202f]+("+unit+r")(?![\w/])")
    for hit in pair.finditer(text):
        number, symbol = hit.groups()
        for left,right in zip(lines,lines[1:]):
            if re.search(r"(?<![\w.])"+re.escape(number)+r"$",left) and re.match(re.escape(symbol)+r"(?![\w/])",right):
                return True
    return False

def whole_order(order):
    """An unrecognized scalar or any nested rule prevents whole-deck edits."""
    numbers={'count','seconds','master','body_inset_limit_pt'}
    flags={'page_numbers','replace_samples','replace_template_demo','strict_contrast'}
    text={'mode','starting','template','brand','footer','instruction'}
    vectors={'durations','title_ids','title_steps','body_steps','table_steps'}
    for k,v in order.items():
        if k in numbers and type(v) in (int,float):continue
        if k in flags and type(v) is bool:continue
        if k in text and type(v) is str:continue
        if k in vectors and type(v) is list and all(type(x) in (int,float) for x in v):continue
        if k in ('layouts','allowed_layouts') and type(v) is list and all(type(x) is str for x in v):continue
        return False
    return True

def limited(raw):
    import unicodedata
    raw=unicodedata.normalize('NFKC',raw).replace('’',"'")
    return bool(re.search(
        r"\b(?:except\w*|unless|excluding|however|override\w*|instead|ignore|prohibit\w*|forbid\w*|deny|denied|"
        r"only|solely|just|apart from|skip|omit|exclude|restrict\w*|limit(?:s|ed)?|but|otherwise|"
        r"no|not|never|without|don't|cannot|can't|disable\w*|unnumbered|example|sample|hypothetical|"
        r"revok\w*|withdraw\w*|cancel\w*|invalid\w*|waiv\w*|suspend\w*|disallow\w*|deni\w*|leave|blank|empty|exempt\w*|avoid|prevent|ban\w*|first|second|third|fourth|last|closing|opening|specific|even|odd|appendix|cover|selected|certain)\b|"
        r"\b(?:slides?|pages?|pp?\.?)\s*(?:#|nos?\.?)?\s*(?:\d|[ivx]+\b|one\b|two\b|three\b|four\b|five\b|six\b|seven\b|eight\b|nine\b|ten\b)|"
        r"\b\d+(?:st|nd|rd|th)\s+(?:page|slide)|"
        r"适用范围|范围为|范围是|限[定制]|(?<!原稿)(?<!整册)[0-9一二三四五六七八九十]\s*[页张](?!原稿|幻灯片|演示文稿)|第.{0,10}[页张]|只限|只(?:有|允许|能|在|对|可|用)|仅|限于|例外|不准|禁止|不许|不得|但|取消|"
        r"除外|禁用|不允|忽略|不要|不可|不能|不应|切勿|严禁|跳过|例句|示例|范例|附录|封面|末页|首页|"
        r"[:：?？]|\bfor\s+(?:the\s+)?(?:\w+\s+){0,3}(?:page|slide)s?\b|例示|除非|除了|其余|部分页面|奇数页|偶数页|无页码|停用",raw,re.I))

def inset_permission(task,order):
    cap=order.get('body_inset_limit_pt')
    if cap is None:return 0
    need(type(cap) is int and 1<=cap<=96,'invalid body inset limit')
    token=f'For split measurements only, allow up to {cap} pt extra right inset in body placeholders.'
    lines=task.rstrip().splitlines()
    need(task==order.get('instruction') and lines and lines[-1]==token,'unconfirmed body inset permission')
    context='\n'.join(lines[:-1])
    # Only discard an entire independent grant, never the word "only" in isolation.
    from migrate import number_clearance
    grant=number_clearance(task,order)
    if grant:
        context=context.replace(grant,'',1)
    context=re.sub(r'(?im)(?:^|(?<=[.!]))\s*(?:keep|leave) (?:the )?(?:data|values)(?: and (?:the )?axes)? unchanged\.', ' ', context)
    need(whole_order(order) and not limited(context),'review body inset scope')
    need(not re.search(r'(?i)\b(?:indents?|margins?|insets?|padding|spacing|reflow|typography|lock\w*|frozen|freeze|position\w*|fixed|dimensions?|geometry|align\w*|remain|retain|unchanged|intact|exactly|immutable|must|mustn.t|except\w*|apart|restricted|subject)\b|[\u3400-\u9fff]',context),'review conflicting or unclear typography instruction')
    for clause in re.split(r'[.!\n]+',context):
        if re.search(r'\b(?:layout\w*|body|placeholder\w*|boxes|frame\w*|style\w*|format\w*|template)\b',clause,re.I):
            need(not re.search(r'\b(?:preserve|keep|maintain|original|as is|unaltered|match|same|unchanged|do|no)\b',clause,re.I),'review layout preservation')
    return cap

def earlier_break(page,area,ph,cap):
    # Require a single verifiable break. Limit the new width from the
    # measured right edge of the numeric token, not its character count.
    import math
    words=page.get_text('words',clip=area)
    matches=[]
    for left,right in zip(words,words[1:]):
        if right[1] < left[3]-1:continue
        if not separated_quantity(ph.text,[left[4],right[4]]):continue
        if not re.search(r'(?<![\w.])'+re.escape(left[4])+r'[ \t\u00a0\u202f]+'+re.escape(right[4])+r'(?!\w)',ph.text):continue
        old=ph.text_frame.margin_right/12700
        delta=math.ceil(area.x1-left[2]+1-old)
        if delta>0:
            increase=min(delta,cap,math.floor(.28*area.width))
            if increase>0:matches.append(increase)
    return matches[0] if len(matches)==1 else None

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
                    if lines and spec['kind']=='body' and separated_quantity(ph.text, lines):
                        if key not in bad and order.get('body_inset_limit_pt') and not spec.get('inset_checked'):
                            extra=earlier_break(page,area,ph,order['body_inset_limit_pt'])
                            if extra:
                                bad[key]={'action':'earlier_break','extra_pt':extra}
                                continue
                        if not sizes or not spec.get('pt') or spec['pt']<=min(sizes):
                            raise ValueError(f"page {i+1} slot {key}: number and unit still separated at minimum approved size; review layout")
                        bad[key]="measurement split across lines"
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
                printed_number(slide,page,i)
            if bad:
                defects[i]=bad
    return defects


def printed_number(slide,page,i):
    from pptx.enum.shapes import PP_PLACEHOLDER as P
    slots=[shape for shape in slide.placeholders if shape.placeholder_format.type==P.SLIDE_NUMBER]
    from fixed_fields import decoration
    active=decoration(slide.slide_layout,P.SLIDE_NUMBER)
    if active is not None:slots.append(active)
    need(len(slots)==1,f"page {i+1}: number placeholder missing or ambiguous")
    pos=slots[0]
    limits=[pos.left,pos.top,pos.width,pos.height]
    need(all(v is not None for v in limits) and min(limits[2:])>0,f"page {i+1}: unresolved number bounds")
    left,top,width,height=(v/12700 for v in limits)
    box=fitz.Rect(left,top,left+width,top+height)
    marks=[]
    for word in page.get_text("words"):
        if word[4]!=str(i+1):continue
        x,y,r,b=word[:4]
        if box.contains(fitz.Point((x+r)/2,(y+b)/2)):marks.append(word[:4])
    need(len(marks)==1,f"page {i+1}: expected one rendered page number in assigned slot")
    return dict(box=list(box), observed=list(marks[0]))
