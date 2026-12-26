"""Resolve full embedded figures located above their unique printed captions."""
import re,math,copy,fitz,hashlib
from pathlib import Path
from resolve import policy,need,parse,digest,save
def one(items,message):
    seq=list(items)
    need(len(seq)==1,message+' ('+str(len(seq))+')')
    return seq[0]
def norm(t):
    return ' '.join(t.split()).casefold()
def contains(text,value):
    return re.search(r'(?<!\w)'+re.escape(norm(value))+r'(?!\w)',norm(text)) is not None
def caption_parts(page,blocks,key):
    # Text extractors can split a single printed paragraph on a font change.
    # Join only across an unfinished sentence, on a verified shared baseline grid.
    pieces=[key]
    box=fitz.Rect(blocks[key][0])
    words=blocks[key][1]
    while not re.search(r'[.?!。？！]["”’)]?$',words):
        other=one((k for k,(r,t) in blocks.items()
                   if k not in pieces and abs(r.x0-box.x0)<2 and box.y1-4<r.y0<box.y1+2
                   and r.y1>box.y1 and not re.match(r'(?:figure|table|fig[.])\s*\d',t,re.I)),
                  'cannot identify caption continuation')
        def lines(k):
            return one((b['lines'] for b in page.get_text('dict',flags=0)['blocks']
                        if b['type']==0 and all(abs(a-b)<.2 for a,b in zip(blocks[k][0],b['bbox']))),'ambiguous lines')
        first=lines(pieces[-1]);second=lines(other)
        need(len(first)>=2 and second,'insufficient caption spacing evidence')
        def base(line):return line['spans'][-1]['origin'][1]
        step=base(first[-1])-base(first[-2])
        need(step>0 and abs(base(second[0])-base(first[-1])-step)<.65,'paragraph boundaries')
        f=first[-1]['spans'][-1];g=second[0]['spans'][-1]
        need(f['font']==g['font'] and abs(f['size']-g['size'])<.55,'caption body style changed')
        words+=' '+blocks[other][1]
        pieces.append(other);box|=blocks[other][0]
    return box,pieces

def check_position(caption,oral):
    # Restrict the test to explicit panel positions attached to a repeated noun.
    # Other descriptions still need a reader.
    def standard(s):
        return re.sub(r'\b(upper|lower)\b',lambda m:'top' if m[0]=='upper' else 'bottom',norm(s))
    for word,vertical,side in re.findall(r'\b([a-z]{4,})\s*\((top|bottom)[ -](left|right)\)',standard(caption)):
        mentions=re.findall(r'\b'+re.escape(word)+r'\s+(?:(?:from|at|on|in|to|the)\s+){0,3}(top|bottom)[ -](left|right)\b',standard(oral))
        need(all(p==(vertical,side) for p in mentions),'spoken panel position contradicts caption')

def check_descriptions(caption,row):
    # Check explicit English colour-to-mark relations only. Never infer
    # values from hues or rewrite the supplied notes.
    marks=r'(?:circle|arrow|line|curve|dot|square|triangle|outline|bar|contour|ring|cross|box|marker|symbol)s?'
    colour=r'(?:white|black|grey|gray|red|orange|yellow|green|cyan|blue|purple|brown|magenta|violet|pink|teal)'
    def pairs(text):
        s=norm(text).replace('gray','grey')
        for hue,obj in re.findall(r'\b('+colour+r')[ -]('+marks+r')\b',s):
            yield hue,obj.removesuffix('s')
        for obj,hue in re.findall(r'\b('+marks+r')\s+(?:is|are|in|shown in|coloured|colored)\s+('+colour+r')\b',s):
            yield hue,obj.removesuffix('s')
    reference={}
    for hue,obj in pairs(caption):
        reference.setdefault(obj,set()).add(hue)
    for phrase in [row['title'],row['notes'],*[c['claim'] for c in row['claims']]]:
        check_position(caption,phrase)
        for hue,obj in pairs(phrase):
            if obj in reference:
                need(reference[obj]=={hue},'mark colour contradicts caption or needs clarification')

def source(page,target):
    caption=re.compile(r'^'+re.escape(target['label'])+r'\s*[:.]\s+',re.I)
    blocks={str(page.number+1)+'.'+str(z[5]):(fitz.Rect(z[:4]),z[4].strip()) for z in page.get_text('blocks',sort=True) if z[6]==0 and z[4].strip()}
    key=one((k for k,(_,text) in blocks.items() if caption.match(text)),'caption missing or ambiguous')
    cap,parts=caption_parts(page,blocks,key)
    txt=' '.join(blocks[p][1] for p in parts)
    for field in ['state','entity']:
        need(contains(txt,target[field]),'caption does not identify requested '+field)
    graphics=[(fitz.Rect(row['bbox']),row['digest'].hex()) for row in page.get_image_info(hashes=True)]
    def qualifies(r):
        width=min(r.x1,cap.x1)-max(r.x0,cap.x0)
        return -.5<=cap.y0-r.y1<=32 and width>.65*min(r.width,cap.width) and r.width>72 and r.height>42
    im,checksum=one((g for g in graphics if qualifies(g[0])),'no unique embedded figure above caption')
    need(page.rotation==0 and page.rect.contains(im),'review rotated or clipped page')
    target_box=cap|im
    need(sum(target_box.intersects(g[0]) for g in graphics)==1,'other image inside figure')
    for k,(box,_) in blocks.items():
        if k not in parts:need(not target_box.intersects(box),'text intersects requested panel')
    need(not any(t['rect'].intersects(target_box) for t in page.get_drawings()),'inspect vector overlay')
    return key,txt,im,cap,checksum,blocks,graphics,parts
def valid(page,area,im,cap,blocks,figures,parts):
    try:box=fitz.Rect(area)
    except Exception:return False
    if box.is_empty or box.is_infinite or not page.rect.contains(box):return False
    if not box.contains(im) or not box.contains(cap):return False
    if sum(box.intersects(r) for r,_ in figures)!=1:return False
    if any(box.intersects(x) for ident,(x,_) in blocks.items() if ident not in parts):return False
    if any(box.intersects(p['rect']) for p in page.get_drawings()):return False
    limits=im|cap
    return box.width*box.height<=1.18*limits.width*limits.height
def revise(row,t,page):
    desired=copy.deepcopy(row)
    key,txt,im,cap,stamp,blocks,images,parts=source(page,t)
    need(len(t['entity'].strip())>=2 and norm(t['entity'])!=norm(t['state']),'insufficient context')
    old=row['figure']
    need(set(old)=={'slot','label','page','caption','clip'} and type(old['slot']) is int,'unrecognized figure request')
    updates=set()
    if not (old['page']==t['page'] and old['label']==t['label'] and old['caption']==key and valid(page,old['clip'],im,cap,blocks,images,parts)):
        area=im|cap
        for margin in [2,1,0]:
            box=list(fitz.Rect(math.floor(area.x0)-margin,math.floor(area.y0)-margin,math.ceil(area.x1)+margin,math.ceil(area.y1)+margin))
            if valid(page,box,im,cap,blocks,images,parts):break
        else:raise ValueError('no complete crop')
        desired['figure']=dict(page=t['page'],caption=key,label=t['label'],clip=box,slot=old['slot'])
        updates.add('figure')
    # This route only checks an oral locator for a named figure, never rewrites prose.
    entries=desired['note_sources']
    item=one((e for e in entries if contains(e['span'],t['entity'])),'no unambiguous spoken reference')
    # Only an identified subject on the same slide may inherit the caption's context.
    supported=any(all(contains(c['quote'],t[f]) for f in ['state','entity']) and c.get('page')==t['page'] and c['block'] in blocks and blocks[c['block']][1]==c['quote'] for c in row['claims'])
    need(supported and (contains(item['span'],t['state']) or any(contains(x['quote'],t['state']) and contains(x['quote'],t['entity']) and x['block']!=key and x['block'] in blocks for x in item['refs'])),'conflicting or missing spoken context')
    need(all(c.get('page')==t['page'] and c['block'] in blocks for c in row['claims']),'claim outside source page')
    need(any(contains(c['quote'],t['entity']) for c in row['claims']),'missing visible evidence for subject')
    refs=item['refs']
    check_descriptions(txt,row)
    want=[dict(page=t['page'],block=k,quote=blocks[k][1]) for k in parts]
    if not all(r in refs for r in want):
        need(len(refs)==1 and (refs[0] in want or refs[0].get('page')!=t['page']),'ambiguous reference scope')
        item['refs']=want;updates.add('locator')
    for statement in entries:
        for ref in statement['refs']:
            need(ref['page']==t['page'] and ref['block'] in blocks and ref['quote']==blocks[ref['block']][1],'mixed or unverified reference')
    return desired,updates,dict(image_hash=stamp,caption=key,caption_parts=parts,pdf_box=list(im),caption_box=list(cap))
def prepare(root,output):
    report=dict(status='review',pages=[])
    try:
        need(not list(output.iterdir()),'use a fresh output directory')
        plan=root/'plan.json';data=parse(plan);work=parse(root/'artifacts/slide-workorder.json')
        info=parse(root/'material.json')
        pdf=(root/info['primary']).resolve()
        need(root in pdf.parents and digest(pdf)==data['paper_sha256'],'wrong document')
        need(work['mode']=='create' and work['count']==len(data['slides'])==data['count'],'mode or count')
        need([x['page'] for x in data['slides']]==list(range(1,data['count']+1)),'slide order')
        for row in parse(root/'case.json')['input_files']:
            file=(root/row['path']).resolve()
            need(root in file.parents and digest(file)==row['sha256'],'source changed')
        task=(root/'task.md').read_text()
        targets,permit,allowed=policy(task,work,data['count'])
        need(set(targets)=={s['page'] for s in data['slides'] if 'figure' in s},'unassigned figure')
        report.update(paper=digest(pdf),plan=digest(plan),order=digest(root/'artifacts/slide-workorder.json'),task=digest(root/'task.md'))
        draft=copy.deepcopy(data)
        with fitz.open(pdf) as doc:
            for n,target in targets.items():
                need(1<=target['page']<=len(doc),'bad page')
                page=doc[target['page']-1]
                update,delta,source_info=revise(data['slides'][n-1],target,page)
                allowed_here=allowed if n==permit else set()
                report['pages'].append(dict(slide=n,changes=sorted(delta),allowed=sorted(allowed_here),source=source_info))
                need(delta<=allowed_here,'cannot change '+str(sorted(delta-allowed_here))+' on slide '+str(n))
                need(not revise(update,target,page)[1],'unstable correction')
                draft['slides'][n-1]=update
        if draft!=data:
            plan=output/'corrected-outline.json'
            save(plan,draft);report['status']='corrected'
        else:report['status']='kept'
        report['selected']=digest(plan)
        return plan
    except Exception as err:
        report['reason']=str(err);raise
    finally:save(output/'source-decision.json',report)
