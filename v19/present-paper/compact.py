"""Offline paper talk compiler. All coordinates are PDF points, top left."""
import collections.abc
import hashlib
import io
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path

import fitz
import native
from pptx import Presentation
from pptx.enum.shapes import PP_PLACEHOLDER as Ph
from pptx.enum.text import MSO_AUTO_SIZE, MSO_ANCHOR
from pptx.util import Pt

def require(ok, why):
    if not ok:
        raise ValueError(why)

def read(path):
    from contract import parse
    return parse(path)

def dump(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf8')

def digest(data):
    return hashlib.sha256(data).hexdigest()

def canon(s):
    return ' '.join(unicodedata.normalize('NFC', s).split())

def compact(s):
    return ''.join(unicodedata.normalize('NFKC', s).split())

def index(pdf):
    pages, caps = [], []
    for page in pdf:
        lines = []
        for b in page.get_text('dict', flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES)['blocks']:
            block = [(fitz.Rect(line['bbox']), canon(''.join(s['text'] for s in line['spans'])))
                     for line in b.get('lines', [])]
            lines.extend(block)
            for j, (box, line) in enumerate(block):
                m = re.match(r'^(?:Figure|Fig\.?)\s*([A-Za-z]?\d+[a-z]?)(?=\b|[.:])', line, re.I)
                if m:
                    part=[line]
                    for _,continuation in block[j+1:]:
                        if re.match(r'^(?:Figure|Fig\.?)\s*[A-Za-z]?\d+',continuation,re.I):
                            break
                        part.append(continuation)
                    tail=canon(' '.join(part))
                    caps.append((page.number+1, m[1], box, tail[m.end():].lstrip(' .:|–—')))
        pages.append((canon(' '.join(x[1] for x in lines)), lines))
    return pages, caps

def figure(pdf, caps, f):
    key = canon(f['caption'])
    found = [c for c in caps if key and key in c[3]]
    require(len(found)==1, f'caption matches={len(found)}: {key}')
    p,n,b,cap = found[0]
    page = pdf[p-1]
    require(page.rotation==0, 'rotated figure page')
    def adjacent(r):
        return (r.width>=40 and r.height>=24 and -2 <= b.y0-r.y1 <= 48
                and min(b.x1,r.x1)-max(b.x0,r.x0) >= .42*min(r.width,b.width))
    # An embedded raster must be immediately above the caption in its own column.
    choices = [fitz.Rect(x['bbox']) for x in page.get_image_info() if adjacent(fitz.Rect(x['bbox']))]
    if 'rect' in f:
        r = fitz.Rect(f['rect'])
        if choices:
            require(len(choices)==1 and r.contains(choices[0]),'crop cuts or joins nearby images')
        require(not any(r.intersects(fitz.Rect(row[:4])) for row in page.get_text('blocks') if row[6]==0 and row[4].strip() and not r.contains(fitz.Rect(row[:4]))),'crop cuts printed text')
    else:
        require(len(choices)==1, f'{len(choices)} images above Fig. {n}, inspect scan and specify rect')
        r = choices[0]
    for img in page.get_image_info():
        box=fitz.Rect(img['bbox'])
        require(not box.intersects(r) or r.contains(box),'crop cuts another image')
    require(r in page.rect and adjacent(r), f'p{p} Fig. {n} crop outside anchor')
    require([k for k in caps if k[0]==p and r.intersects(k[2])]==[], 'crop includes caption')
    pix = page.get_pixmap(clip=r, matrix=fitz.Matrix(2,2), alpha=False)
    require(pix.color_topusage()[0]<.997, 'empty crop')
    png = pix.tobytes('png')
    return {'page':p, 'number':n, 'caption':key, 'caption_text':cap, 'caption_box':list(b),
            'rect':list(r), 'sha256':digest(png)}, png

# Match measured strings as a unit. No rounding and no inference from an isolated axis.
value = re.compile(r'([+−-]?\d+(?:[.,]\d+)*(?:[eE][+-]?\d+)?)'
                   r'(?:\s*((?:[%‰℃]|°[CFK]?|[a-zA-ZμµΩÅ]+(?:[²³⁻¹]+|[−-]?\d+)?)'
                   r'(?:(?:\s*[·/]\s*|\s+(?=[a-zA-ZμµΩÅ]+[−-]\d))[a-zA-ZμµΩÅ]+(?:[²³⁻¹]+|[−-]?\d+)?)*)'
                   r')?')
# An owner belongs to this mention, not to every number occurring on the slide.
# Detect common coded labels and allow exact paper labels with translated aliases.
named = re.compile(r'(?i:\b(?:group|mode|sample|arm|setting|cohort|variant|device|panel|condition)\s+)(?:[A-Z](?:\d+)?|\d+)\b'
                   r'|(?i:\b(?:baseline|control|treated|placebo)\b)')
reference = re.compile(r'(?i)\bfig(?:ure)?\.?\s*([A-Za-z]?\d+[a-z]?)\b')

category=r'group|mode|sample|arm|setting|cohort|variant|device|panel|condition|formulation|treatment|model|protocol'
tag=re.compile(rf'\b([A-Z][A-Za-z0-9_-]+)\s+(?i:{category})\b|\b(?i:{category})\s+([A-Z][A-Za-z0-9_-]+)\b')
numeric_prefix=re.compile(r'^[+−-]?\d+(?:[.,]\d+)*(?:[eE][+-]?\d+)?')

def derive_subjects(record,manual):
    # Learn from a named condition or a single varying word in parallel citations.
    # Mask only measured strings, never substitute an original value or group.
    slots={}
    terms=set()
    for q in record['sources']:
        text=q['quote']
        for m in tag.finditer(text):
            terms.add((m[1] or m[2]).casefold())
        if not value.search(text):
            continue
        words=re.findall(r'[a-z][a-z_0-9-]*|@',value.sub(' @ ',text.casefold()))
        for i,word in enumerate(words):
            if len(word)>=2:
                key=tuple(words[:i]+['*']+words[i+1:])
                slots.setdefault(key,set()).add(word)
    for labels in slots.values():
        if len(labels)>1:
            terms.update(labels)
    ignored=set('a an the all any one this that first second two each our both every for no with without and or'.split())
    assigned={name.casefold() for key,names in manual.items() for name in [key,*names]}
    learned=sorted(terms-ignored-assigned)
    record['inferred_subjects']=learned
    aliases={term:[] for term in learned}
    aliases.update(manual)
    bindings={}
    for owner,names in aliases.items():
        for label in [owner,*names]:
            prev=bindings.setdefault(label.casefold(),owner.casefold())
            require(prev==owner.casefold(),f'ambiguous subject alias {label}')
    return aliases

def unit_of(atom):
    return numeric_prefix.sub('',atom)

def owners(text,aliases):
    labels=[(m.start(),m.end(),canon(m[0]).casefold()) for m in named.finditer(text)]
    for owner,names in aliases.items():
        require(isinstance(names,list) and owner.strip(),'use an alias list for each subject')
        for term in [owner,*names]:
            require(term.strip(),'empty subject alias')
            token=re.escape(term)
            if re.match('[a-zA-Z0-9]',term):
                token=r'(?<![a-zA-Z0-9_])'+token
            if re.search('[a-zA-Z0-9]$',term):
                token+=r'(?![a-zA-Z0-9_])'
            for m in re.finditer(token,text,re.I):
                labels=[l for l in labels if l[1]<=m.start() or l[0]>=m.end()]
                labels.append((m.start(),m.end(),owner.casefold()))
    return sorted(labels)

def mentions(text,aliases):
    text=canon(text)
    # Preserve a detached plus/minus. A decimal with no integer part must
    # never turn into an unscaled integer. Do not silently convert units.
    text=re.sub(r'([+−-])\s+(?=\d|\.\d)',r'\1',text)
    text=re.sub(r'(?<![\d.])\.(?=\d)','0.',text)
    labels=owners(text,aliases)
    for m in value.finditer(text):
        num,unit=m.groups()
        unit=unit or ''
        if unit in ('and','of','or','in','to','at','vs','for','as','by','on'):
            unit=''
        left=[label for a,b,label in labels if b<=m.start() and not re.search(r'[;。；!?]|\.\s',text[b:m.start()])]
        right=[label for a,b,label in labels if a>=m.end() and re.fullmatch(r'\s*(?:for|in|under)?\s*',text[m.end():a],re.I)]
        subject=left[-1] if left else right[0] if right else None
        yield num+''.join(unit.split()),subject

def verify_values(text,field,record,aliases):
    fig=record.get('figure',{})
    allq=record['sources']
    for atom,subject in mentions(text,aliases):
        readings=record['source_readings']
        candidates=[[i,owner] for i,measured,owner in readings if measured==atom]
        unit=unit_of(atom)
        comparable=[(i,measured,owner) for i,measured,owner in readings if unit_of(measured)==unit]
        rivals=(len({i for i,_,_ in comparable})>1 and len({v for _,v,_ in comparable})>1
                and (bool(unit) or len({owner for _,_,owner in comparable if owner})>1))
        method='local'
        if subject is None and record['focus'] and (rivals or any(owner for _,owner in candidates)):
            subject=record['focus']
            method='slide'
        trace={'field':field, 'reading':atom, 'subject':subject, 'candidates':candidates,'binding':method}
        record['readings'].append(trace)
        require(candidates,f'{field} unsupported value/unit: {atom}')
        groups={owner for _,owner in candidates if owner}
        if rivals:
            require(subject and subject in {owner for _,_,owner in comparable},
                    f'{field} ambiguous subject for {atom}: competing readings, supply subjects or name the group')
        if subject and (groups or rivals or subject in {k.casefold() for k in aliases}):
            candidates=[pair for pair in candidates if pair[1]==subject]
            require(candidates,f'{field} wrong subject for {atom}: {subject} vs {sorted(groups)}')
        elif not subject and len(groups)>1:
            raise ValueError(f'{field}: ambiguous subject for {atom}, include a label')
        trace['sources']=sorted({i for i,_ in candidates})
        trace['subject_check']='matched' if subject and subject in groups else 'review'
        if fig.get('kind')=='data':
            n=fig['number'].casefold()
            refs={v.casefold() for i in trace['sources'] for v in reference.findall(allq[i-1]['quote'])}
            require(not refs or n in refs,f'{field}: {atom} cites figure {sorted(refs)}, not {n}')
            cap=record['caption_readings']
            claimed={owner for measured,owner in cap if measured==atom and owner}
            expected=subject or (next(iter(groups)) if len(groups)==1 else None)
            if expected and claimed:
                require(expected in claimed,f'{field}: caption assigns {atom} to {sorted(claimed)}')
            # A caption can be true for a different condition. Test the pair even
            # if the selected caption contains none of the requested digits.
            siblings=[(reading,owner) for reading,owner in cap if unit and unit_of(reading)==unit]
            owners_in_caption={owner for _,_,owner in owners(fig['caption_text'],aliases)}
            if expected and owners_in_caption:
                require(expected in owners_in_caption,
                        f'{field}: caption subject {sorted(owners_in_caption)} conflicts with {expected} for {atom}')
            if siblings and (rivals or expected in owners_in_caption):
                require(any(reading==atom and (not owner or owner==expected) for reading,owner in siblings),
                        f'{field}: caption reading conflicts with {expected} {atom}: {siblings}')
            trace['figure_check']='explicit' if refs=={n} or expected in claimed else 'review'

def seconds(s, rate):
    return math.ceil(60*len(re.findall(r'[\u3400-\u9fff]|[A-Za-zÀ-ž]+|\d|[%°μ±=×/]',s))/rate)

def whole_quote(full,start,stop,lines):
    before,after=full[:start],full[stop:]
    # Reject clipping a word, sign, decimal, exponent or unit. For a
    # quote require a complete sentence or complete line(s), even in prose.
    if before and before[-1].isalnum() and full[start].isalnum():
        return False
    if after and after[0].isalnum() and full[stop-1].isalnum():
        return False
    key=full[start:stop]
    if re.search(r'\d[.,，]$',key) and re.match(r'\d',after):
        return False
    if re.match(r'\d|[.,]\d',key) and re.search(r'(?:[−+±–—-]|\d[.,，]|\d[eE])\s*$',before):
        return False
    if re.search(r'\d$',key) and re.match(r'[.,，]\d|[eE][+−-]?\d|\s*[%‰℃°]',after):
        return False
    begins=set()
    ends=set()
    pos=0
    for _,line in lines:
        if line:
            begins.add(pos)
            ends.add(pos+len(line))
            pos+=len(line)+1
    first=start in begins or re.search(r'[.!?。！？]\s+$',before)
    last=stop in ends or re.search(r'[.!?。！？]$',key) or re.match(r'[.!?。！？](?:\s|$)',after)
    return bool(first and last)

def locator_consent(root,case,work,plan,edits,data):
    if not edits:return
    from mandate import normalized, key, VARIANTS, TEXT
    require(plan.get('allow_locator_repair') is True,'no locator repair requested')
    grant=[x['allow_locator_repair']for x in (case,work) if 'allow_locator_repair'in x]
    require(grant and all(x is True for x in grant),'confirm locator repair in the original case or work order')
    def restriction(v):
        if isinstance(v,list):return any(restriction(item)for item in v)
        if isinstance(v,dict):
            return any(restriction(z) for k,z in v.items() if isinstance(z,(dict,list)) or key(k) in TEXT|VARIANTS)
        if not isinstance(v,str):return False
        return bool(re.search(r"\b(?:(?:no|never|must not|don't|do not|cannot|may not|not allowed|not permitted|keep|retain|preserve|locked|freeze|unchanged)\b[^.?!;]{0,90}\b(?:change|correct|update|repair|locator|figure|number|page)s?\b|(?:locator|figure number|page number)s?\b[^.?!;]{0,60}\b(?:unchanged|fixed|locked|not permitted|prohibited)\b)|(?:不得|禁止|不许|请勿|不能|保留|锁定)[^。；]{0,30}(?:图号|页码|定位|修改|更正)",normalized(v)))
    docs=[case,work]
    for name in ('material.json','task.md'):
        f=root/name
        if f.is_file():docs.append(read(f) if f.suffix=='.json' else f.read_text(encoding='utf-8-sig'))
    require(not any(restriction(x) for x in docs),'check conflicting locator restriction')
    for i in set(e['slide']for e in edits):
        row,_=data[i-1];hint=plan['slides'][i-1]['figure'];fig=row['figure']
        require(fig['kind']=='data' and canon(hint['caption'])==fig['caption_text'],'need one full matching data caption')
        focus=row.get('focus')
        require(focus and not row.get('check_caption_subject') and
                any(owner==focus for _,owner in row.get('caption_readings',[])) and
                any(owner==focus for _,_,owner in row.get('source_readings',[])),
                'confirm same named subject in quotation, slide and caption before locator repair')

def resolve(pdf, plan, edits, evidence):
    pages, caps = index(pdf)
    evidence['unread_pages']=[i for i,(text,_) in enumerate(pages,1) if not text]
    resolved = []
    rate = plan.get('rate',130)
    require(0 < rate <= 240 and plan['minutes']>0, 'invalid speaking budget')
    for i,s in enumerate(plan['slides'],1):
        try:
            fields = [s['title'], *s['body'], s['notes']]
            require(isinstance(s['body'], list) and s['body'] and all(x.strip() and '\n' not in x for x in fields), 'empty field or line break')
            quotes = []
            record = dict(slide=i, title=s['title'], sources=quotes, readings=[], seconds=seconds(s['notes'],rate))
            evidence['slides'].append(record)
            require(isinstance(s['source'],list) and s['source'],'need a quote list')
            record.update(body=s['body'], notes=s['notes'])
            for q in s['source']:
                key = canon(q)
                matches = [p for p,(full,_) in enumerate(pages,1) for _ in range(full.count(key))] if key else []
                require(len(matches)==1, f'quote matches={len(matches)}: {key}')
                pos=matches[0]
                full,lines=pages[pos-1]
                start=full.index(key)
                stop=start+len(key)
                require(whole_quote(full,start,stop,lines),'use an entire source sentence or line')
                boxes=[]
                cursor=0
                for rect,line in lines:
                    if not line:
                        continue
                    if cursor<stop and cursor+len(line)>start:
                        boxes.append(list(rect))
                    cursor+=len(line)+1
                require(boxes,'missing quote coordinates')
                quotes.append({'page':pos,'quote':key,'line_boxes':boxes})
            require(quotes and isinstance(s['source'],list), 'missing source')
            require(record['seconds']>0,'empty speech')
            cite = 'PDF p. ' + ', '.join(str(x) for x in sorted({q['page'] for q in quotes}))
            png = None
            if 'figure' in s:
                f = s['figure']
                info,png = figure(pdf,caps,f)
                for k in ['page','number']:
                    if k in f and str(f[k])!=str(info[k]):
                        require(plan.get('allow_locator_repair') is True, f'check {k} against caption before correcting')
                        edits.append(dict(slide=i, hint=k, old=f[k], corrected=info[k]))
                kind = f['kind']
                require(kind in ('data','schematic','prior'), 'mark figure kind')
                record['figure'] = dict(info,kind=kind)
                cite += f"   |   Fig. {info['number']} · PDF p. {info['page']} · {kind}"
            record['citation']=cite
            aliases=derive_subjects(record,s.get('subjects',{}))
            record['source_readings']=[[j,atom,owner] for j,q in enumerate(quotes,1)
                                        for atom,owner in mentions(q['quote'],aliases)]
            if 'figure' in record:
                record['caption_readings']=[[atom,owner] for atom,owner in mentions(record['figure']['caption_text'],aliases)]
            title_labels={owner for _,_,owner in owners(s['title'],aliases)}
            visible={owner for text in fields for _,_,owner in owners(text,aliases)}
            focus=title_labels if len(title_labels)==1 else visible
            record['focus']=next(iter(focus)) if len(focus)==1 else None
            # Check named groups independently of the number extraction loop.
            cited={who for q in quotes for _,_,who in owners(q['quote'],aliases)}
            if visible and cited:
                require(visible<=cited,'group not present in the quoted source')
            if record.get('figure',{}).get('kind')=='data':
                captioned={who for _,_,who in owners(record['figure']['caption_text'],aliases)}
                group=visible or cited
                if group and captioned:
                    require(group<=captioned,'data figure belongs to a different group')
                elif group:
                    record['check_caption_subject']=True
            names=['title',*[f'body[{k}]' for k in range(len(s['body']))],'notes']
            for field,text in zip(names,fields):
                require(not re.search(r'(?i)(?:\bfig(?:ure)?\.?|\bp\.|图|第)\s*\d+', text), 'use auto figure/page references')
                if 'table' not in s:
                    verify_values(text,field,record,aliases)
            if 'table' in s:
                info=record['table']=native.locate(pdf,s)
                import direction
                direction.check(record)
                native.check_claims(info,list(zip(names,fields)),record['readings'])
                s['notes']=record['notes']=s['notes']+' '+info['spoken']
                record['seconds']=seconds(s['notes'],rate)
                record['citation']+=f"   |   Table {info['number']}" + ('' if {q['page'] for q in quotes}=={info['page']} else f" · PDF p. {info['page']}")
                # Keep both the printed grid and named units on the same slide.
                for binding in info['column_units']:
                    if binding['footer']:
                        record['citation']+='   |   '+binding['footer']
            if 'attribution' in plan:
                record['citation']=plan['attribution']+'   |   '+record['citation']
            resolved.append((record,png))
        except Exception as e:
            raise ValueError(f'slide {i}: {e}') from e
    elapsed = sum(rec['seconds'] for rec,_ in resolved)
    evidence['speech_seconds']=elapsed
    require(resolved and elapsed <= plan['minutes']*60, f'speech {elapsed}s exceeds {plan["minutes"]} min or empty deck')
    return resolved

def layouts(prs):
    for idx,layout in enumerate(prs.slide_layouts):
        for t in layout.placeholders:
            for b in layout.placeholders:
                if t.placeholder_format.type in (Ph.TITLE,Ph.CENTER_TITLE) and b.placeholder_format.type in (Ph.BODY,Ph.OBJECT):
                    yield [idx,t.placeholder_format.idx,b.placeholder_format.idx]

def write_box(shape, lines, size):
    frame = shape.text_frame
    frame.clear()
    frame.auto_size = MSO_AUTO_SIZE.NONE
    frame.word_wrap = True
    frame.vertical_anchor = MSO_ANCHOR.MIDDLE
    frame.margin_left = frame.margin_right = Pt(5)
    frame.margin_top = frame.margin_bottom = Pt(1)
    for i,line in enumerate(lines):
        p = frame.add_paragraph() if i else frame.paragraphs[0]
        p.text = line
        p.font.size = Pt(size)
        p.space_before = Pt(0)
        p.space_after = Pt(7 if i<len(lines)-1 else 0)
        p.line_spacing = 1.06

def compose(prs,plan,resolved):
    require(not len(prs.slides), 'expected empty template')
    require(plan.get('title_pt',30)>=22 and plan.get('body_pt',20)>=18,'review font size')
    opts = list(layouts(prs))
    require(opts, 'need title + body layout')
    for s,(rec,png) in zip(plan['slides'],resolved):
        layout = s.get('layout',plan.get('layout',opts[0]))
        require(layout in opts, f'layout unavailable: {layout}')
        idx,ti,bi = layout
        rec['layout']=layout
        slide = prs.slides.add_slide(prs.slide_layouts[idx])
        t,b = (slide.placeholders[k] for k in (ti,bi))
        x,y,w,h = b.left,b.top,b.width,b.height-Pt(27)
        # Setting only cy creates an explicit ext with cx=0 on inherited placeholders.
        # Snapshot the complete rectangle BEFORE the first write, including on text-only slides.
        rec['body_template_pt']=[v/12700 for v in (x,y,w,h+Pt(27))]
        require(w>0 and h>0, f"slide {rec['slide']} invalid body rectangle")
        b.left,b.top,b.width,b.height=x,y,int(w*.43) if png else w,h
        if 'table' in rec:
            below=Pt(76)
            nrows=len(rec['table']['rows'])
            if h-below<Pt(33)*nrows and len(s['body'])==1:
                # Keep the template body and type sizes. Use only the room needed
                # by a one-line introduction. The exported text must still fit.
                needed=Pt(max(38,plan.get('body_pt',20)*1.5+8))
                below=min(below,max(needed,h-Pt(28)*nrows))
            b.height=below-Pt(6)
            native.draw(slide,rec['table'],(x,y+below,w,h-below))
        if png:
            left = x+b.width+Pt(12)
            width = x+w-left
            pic = slide.shapes.add_picture(io.BytesIO(png),left,y,width=width)
            if pic.height>h:
                pic.width=int(pic.width*h/pic.height)
                pic.height=h
            pic.left += (width-pic.width)//2
            pic.top += (h-pic.height)//2
        cite=slide.shapes.add_textbox(x,y+h+Pt(4),w,Pt(23))
        write_box(t,[s['title']],plan.get('title_pt',30))
        write_box(b,s['body'],plan.get('body_pt',20))
        write_box(cite,[rec['citation']],12)
        slide.notes_slide.notes_text_frame.text = s['notes']+'\n'+rec['citation']

def render(deck,tmp):
    binary = shutil.which('libreoffice') or shutil.which('soffice')
    require(binary,'install LibreOffice Impress')
    subprocess.run([binary,'-env:UserInstallation='+(tmp/'profile').as_uri(),'--headless',
                    '--convert-to','pdf','--outdir',str(tmp),str(deck)],timeout=110,check=True)
    return fitz.open(tmp/'talk.pdf')

def rect(shape):
    return fitz.Rect(*(z/12700 for z in (shape.left,shape.top,shape.left+shape.width,shape.top+shape.height)))

def area(r):
    return max(0,r.width)*max(0,r.height)

def inspect(deck, expected, plan, resolved, tmp):
    actual=Presentation(str(deck))
    with render(deck,tmp) as doc:
        require(len(actual.slides)==len(doc)==len(resolved), 'slide count')
        for i,(slide,ref,page,(rec,png)) in enumerate(zip(actual.slides, expected.slides, doc, resolved),1):
            require(slide.slide_layout.part.partname==ref.slide_layout.part.partname, f'slide {i} layout')
            require(slide.notes_slide.notes_text_frame.text==ref.notes_slide.notes_text_frame.text, f'slide {i} notes')
            require(len(slide.shapes)==len(ref.shapes), f'slide {i} shape count')
            used=[]
            rec['rendered']=[]
            for a,b in zip(slide.shapes,ref.shapes):
                box=rect(a)
                label=f'slide {i} {a.name}'
                check={'name':a.name,'bounds_pt':list(box)}
                rec['rendered'].append(check)
                require(area(box)>0 and a.shape_type==b.shape_type and box==rect(b) and box in page.rect+(-1,-1,1,1),label+' bounds')
                if a.is_placeholder:
                    require(a.placeholder_format.idx==b.placeholder_format.idx, label+' placeholder')
                if b.has_table or a.has_table:
                    native.check_frame(a,b,page,check)
                elif a.has_text_frame:
                    require(a.text==b.text and [p.font.size for p in a.text_frame.paragraphs]==[p.font.size for p in b.text_frame.paragraphs],label+' text/size')
                    if not a.text:
                        continue
                    # Include small glyph overhang at box edges and ignore list markers.
                    raw=page.get_text(clip=box+(-3,-3,3,3))
                    rendered=compact(raw).replace('•','')
                    check['extracted']=raw
                    for p in a.text_frame.paragraphs:
                        if compact(p.text).replace('•','') not in rendered:
                            check.update(expected=p.text, page_text=page.get_text()[:3200])
                            raise ValueError(f'{label} missing in preview; box={list(box)} expected={p.text!r} extracted={raw!r}')
                else:
                    require(a.image.blob==png,label+' wrong image')
                    require(any(area(box & fitz.Rect(x['bbox'])) >= .96*area(box)
                                for x in page.get_image_info()),label+' image missing in preview')
                for prev in used:
                    overlap=prev & box
                    require(min(overlap.width,overlap.height)<2,label+' overlap')
                used.append(box)
            rec['fonts']=sorted({s['font'] for b in page.get_text('dict',flags=0)['blocks']
                                 for line in b.get('lines',[]) for s in line['spans']})
            rec['preview']=f'p{i:03}.png'
            page.get_pixmap(matrix=fitz.Matrix(1.55,1.55)).save(tmp/rec['preview'])

def limits(case,plan,data,evidence):
    # Read only explicit machine constraints. Do not treat a stale plan hint as an order.
    for origin,limits in [('case',case),('plan.limits',plan.get('limits',{}))]:
        for k in ['slide_count','min_slides','max_slides','duration_seconds','time_budget_sec','required_figure']:
            if k not in limits:
                continue
            expect=limits[k]
            if k=='slide_count':
                actual=len(data)
                ok=actual==expect
            elif k in ['min_slides','max_slides']:
                actual=len(data)
                ok=actual>=expect if k=='min_slides' else actual<=expect
            elif k in ('duration_seconds','time_budget_sec'):
                actual=evidence['speech_seconds']
                ok=actual<=expect
            else:
                actual=[r['figure']['number'] for r,_ in data if 'figure' in r]
                ok=str(expect) in actual
            evidence.setdefault('constraints',[]).append(dict(origin=origin, field=k, expected=expect, actual=actual))
            require(ok, f'{origin} {k}: expected {expect}, observed {actual}')

def main(args):
    action, paper, template,*rest=args
    if action=='scan':
        pdf=fitz.open(paper)
        pages,caps=index(pdf)
        print('layouts [layout,title,body]',list(layouts(Presentation(template))))
        for i,(_,lines) in enumerate(pages):
            print('PAGE',i+1,'IMAGES',[x['bbox'] for x in pdf[i].get_image_info()])
            for r,line in lines:
                print(*map(round,r),line)
        for c in caps:
            print('ANCHOR',*c)
        return
    require(action in ['build','audit'],'use scan/build/audit')
    casefile,planfile,out=map(Path,rest)
    case,plan,edits={},{},[]
    evidence={'inputs':{},'slides':[]}
    stage='inputs'
    build=action=='build'
    writable=False
    def result_base():
        changes=plan.get('changes',[])
        return dict(case_id=case.get('case_id'),
                    output_contract=case.get('output_contract'), sources=[Path(paper).name,Path(template).name],
                    uncertainties=plan.get('uncertainties',[]),changes=(changes if isinstance(changes,list) else [])+edits,
                    evidence='evidence.json')
    try:
        writable=build and (not out.exists() or not any(out.iterdir()))
        loaded=read(casefile)
        require(isinstance(loaded,dict),'invalid case')
        case=loaded
        loaded=read(planfile)
        require(isinstance(loaded,dict),'invalid plan')
        plan=loaded
        require(not build or writable,'use empty destination')
        require('case_id' in case and 'output_contract' in case,'case requires case_id and output_contract')
        for k,p in zip(['paper','template','case','plan'],args[1:5]):
            evidence['inputs'][k]=digest(Path(p).read_bytes())
        import delivery
        work=delivery.inputs(casefile,case,paper,template)
        require(plan.get('status','complete') in ('complete','partial'),'unknown status')
        require(isinstance(plan.get('uncertainties',[]),list) and isinstance(plan.get('changes',[]),list),'use lists')
        require(plan.get('status')!='partial' or plan.get('uncertainties'),'explain missing evidence')
        require(case.get('mode','create')=='create','new presentations only')
        stage='source'
        native.assign(case,plan)
        with fitz.open(paper) as pdf:
            data=resolve(pdf,plan,edits,evidence)
        stage='constraints'
        limits(case,plan,data,evidence)
        stage='template'
        prs=Presentation(template)
        compose(prs,plan,data)
        stage='workorder'
        from mandate import preflight,validate
        partial=preflight(casefile.resolve().parent,case,work,'compact',[rec['seconds'] for rec,_ in data],plan)
        locator_consent(casefile.resolve().parent,case,work,plan,edits,data)
        delivery.constraints(work,prs,data,plan,evidence)
        stage='destinations'
        paths=delivery.bindings(case['output_contract'],[f'p{i:03}.png' for i in range(1,len(data)+1)])
        def dst(k):
            return delivery.filename(out,paths[k])
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as d:
            tmp=Path(d)
            deck=tmp/'talk.pptx'
            if build:
                prs.save(str(deck))
            else:
                shutil.copyfile(dst('editable_source'),deck)
            stage='readback'
            evidence['deck']=digest(deck.read_bytes())
            inspect(deck,prs,plan,data,tmp)
            import deck as template_check
            evidence['template_audit']=template_check.verify_template(template,template_check.inventory(deck))
            stage='manifest'
            saved=tmp/'talk.pdf' if build else dst('export_artifact')
            if not build:
                with fitz.open(saved) as pdf:
                    require(len(pdf)==len(data),'PDF length')
                    for page,(rec,_) in zip(pdf,data):
                        pix=page.get_pixmap(matrix=fitz.Matrix(1.55,1.55))
                        require(pix.samples==fitz.Pixmap(str(tmp/rec['preview'])).samples,'delivered PDF differs from fresh export')
            evidence['pdf']=digest(saved.read_bytes())
            evidence['reading_rate']=plan.get('rate',130)
            evidence['audience']=case.get('audience',plan.get('audience'))
            issues=['Check scanned or unreadable pages: '+str(evidence['unread_pages'])] if evidence['unread_pages'] else []
            issues.extend('Check figure subject on slide '+str(r['slide']) for r,_ in data if r.get('check_caption_subject'))
            mapping=[dict(page=r['slide'],claim=r['title'],notes=r['notes'],seconds=r['seconds'],
                          sources=r['sources'],figure=r.get('figure'),**({'table':r['table']} if 'table' in r else {}),changes=[ch for ch in edits if ch['slide']==r['slide']],
                          uncertainty='Verify interpretation, chart labels and speaking pace.') for r,_ in data]
            for page,(item,_) in zip(mapping,data):
                for comparison in item.get('oral_directions',[])+item.get('display_directions',[]):
                    if comparison.get('outside_check'):
                        page['uncertainty']+=' '+comparison['outside_check']
            result=dict(result_base(),status='partial' if issues else plan.get('status','complete'),deck='talk.pptx',
                        editable_source='talk.pptx',export_artifact='talk.pdf',content_map=mapping,
                        compliance_checks=dict(files={key:evidence[key] for key in ['deck','pdf']},limits=evidence.get('constraints',[])),
                        exceptions=issues,
                        previews=[r['preview'] for r,_ in data],speech_seconds=evidence['speech_seconds'])
            result['uncertainties']=result['uncertainties']+issues
            result['changes']=[dict(created=len(data),layouts=[r['layout'] for r,_ in data])]+result['changes']
            result.update(paths)
            result['deck']=paths['editable_source']
            from mandate import cited_pair
            taskpath = casefile.resolve().parent/'task.md'
            prose = taskpath.read_text(encoding='utf-8-sig') if taskpath.is_file() else ''
            validate(case,'compact',result,partial=partial,cited=cited_pair(case,plan,prose))
            delivery.validate(result)
            if build:
                out.mkdir(parents=True,exist_ok=True)
                for key in paths:
                    dst(key).parent.mkdir(parents=True,exist_ok=True)
                shutil.copyfile(deck,dst('editable_source'))
                shutil.copyfile(saved,dst('export_artifact'))
                dump(dst('evidence'),evidence)
                if 'content_map' in paths:
                    dump(dst('content_map'),mapping)
                for name in result['previews']:
                    shutil.copyfile(tmp/name,out/name)
                dump(out/'result.json',result)
            else:
                require(read(out/'result.json')==result and read(dst('evidence'))==evidence, 'manifest/evidence mismatch')
                if 'content_map' in paths:
                    require(read(dst('content_map'))==mapping, 'changed content map')
                for name in result['previews']:
                    require((tmp/name).read_bytes()==(out/name).read_bytes(), 'preview changed: '+name)
            print(action,len(data),'slides',result['speech_seconds'],'s',edits)
    except Exception as exc:
        error=dict(stage=stage,type=type(exc).__name__,message=str(exc))
        evidence['failure']=error
        failure=dict(result_base(),status='partial',failure=error,deck=None,previews=[],exceptions=[error])
        failure['uncertainties']=[str(exc)]
        # Never replace the user's original result on audit or if the directory was occupied.
        if writable:
            out.mkdir(parents=True,exist_ok=True)
            dump(out/'evidence.json',evidence)
            dump(out/'result.json',failure)
        else:
            failure['evidence']=evidence
        print(json.dumps(failure,ensure_ascii=False),file=sys.stderr)
        raise SystemExit(2)

if __name__=='__main__':
    main(sys.argv[1:])
