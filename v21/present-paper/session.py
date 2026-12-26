"""Read the actual packet, bind a short author outline, render and reopen."""
from pathlib import Path
import hashlib, json, re, sys, shutil, tempfile, zipfile
import fitz
from pptx import Presentation
from pptx.enum.shapes import PP_PLACEHOLDER as Ph
from pptx.enum.dml import MSO_THEME_COLOR as Color
from pptx.util import Pt
import brief, deck, notes, paper, talk, printed
from contract import digest, parse
from paper import require
from brief import store

I=Path('/input')
O=Path('/app/output')

def src(filename):
    f=(I/filename).resolve()
    require(I in f.parents and f.is_file(),'missing local input '+filename)
    return f

def packet():
    case=parse(src('case.json'))
    task=src('task.md').read_text(encoding='utf-8-sig')
    files={str(p.relative_to(I)):digest(p) for p in sorted(I.rglob('*')) if p.is_file()}
    for rec in case.get('input_files',[]):
        if isinstance(rec,dict) and rec.get('sha256'):
            require(files.get(rec['path'])==rec['sha256'],'source changed: '+rec['path'])
    mat=parse(src('material.json')) if 'material.json' in files else {}
    wk='artifacts/slide-workorder.json'
    w=parse(src(wk)) if wk in files else case
    def locate(name,suffix):
        if name:return src(name)
        options=[p for p in files if p.lower().endswith(suffix)]
        require(len(options)==1,'identify the '+suffix+' input before proceeding')
        return src(options[0])
    pdf=locate(mat.get('primary'),'.pdf')
    template=locate(w.get('template'),'.pptx')
    sig=hashlib.sha256(json.dumps(files,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    if 'seconds' not in w and 'time_budget_sec' in case:
        w=dict(w,seconds=case['time_budget_sec'])
    return case,task,mat,w,pdf,template,sig

def check(case,task,mat,w):
    """The operator checks the meaning of the brief. Block common conflicting settings."""
    def walk(d):
        if isinstance(d,list):
            for v in d:walk(v)
        if isinstance(d,str):
            ban=r"(?i)(?:do not|don't|must not|never|no)\s+(?:\w+ ){0,2}(?:export|outputs?|previews?|deliver|generate|render|write|pdf|png|pptx)\b|(?:不许|不得|禁止|请勿|不能)(?:额外|另行|私自)?(?:出稿|交付|导出|写入|制稿|预览|生成)|仅核验|只审阅|review[- ]only"
            require(not re.search(ban,d.replace('’',"'")),'confirm conflicting permission before rendering')
        if not isinstance(d,dict):return
        for k,v in d.items():
            a=re.sub(r'[^a-z]','',k.lower())
            if a=='outputcontract':continue
            if a=='inputfiles':
                for f in v:
                    if isinstance(f,dict):walk(f)
                continue
            if a in ('startingdeck','startingpptx','existingdeck','originaldeck','sourcedeck','basedeck','reviewonly','readonly','auditonly','dryrun','requireapproval','lockedpages','protectedpages'):
                require(v in (None,'',False,[]),'not a new talk: '+k)
            if a.startswith(('allow','can','permit','enable')) and a.endswith(
                ('export','previews','preview','pdf','pdfexport','png','output','render','rendering','editing','create','delivery','files','pptx','attachments','slidecreation','exports','images','copy')):
                require(v is True,'verify restriction '+k)
            if a in ('export','render','previews','preview','pdf','editablesource','pptx','images','write','delivery','create') and (v is False or v is None):
                raise ValueError('check permission '+k)
            if a.startswith(('deny','forbid','noexport','nopreview','nodelivery')) and v:
                raise ValueError('check restriction '+k)
            if isinstance(v,(dict,list)) or a in ('instruction','instructions','prompt','task','restrictions','constraints','description','policy','directive','request','permission','permissions'):
                walk(v)
    walk([case,task,mat,w])
    require(case.get('mode','create')==w.get('mode','create')=='create','use a new-talk packet')
    rules=case.get('output_contract',[])
    if isinstance(rules,list):rules={k:{} for k in rules}
    keys=dict(case_id=type(case['case_id']),status=str,editable_source=str,export_artifact=str,
              content_map=list,compliance_checks=dict,exceptions=list,previews=list)
    types={'path':str,'string':str,'object':dict,'array':list,'integer':int,'number':int}
    for key,s in rules.items():
        if isinstance(s,str):s={'type':s}
        if s is True or s is None:s={}
        require(isinstance(s,dict),'inspect contract '+key)
        if key not in keys and s.get('required') is False:continue
        require(key in keys and ('type' not in s or types.get(s['type'])==keys[key]), 'adapt contract '+key)
        require(not set(s)-{'required','type','value','const','enum','minItems','maxItems','description','required_if'},'review contract '+key)
        sample=dict(case_id=case['case_id'],editable_source='presentation.pptx',export_artifact='presentation.pdf',status='complete')
        for prop in ['const','value','enum']:
            if prop in s:
                require(key in sample and (sample[key] in s[prop] if prop=='enum' else sample[key]==s[prop]),'review output '+key)
    return rules

def scan(folder):
    case,text,mat,w,pdf,template,sig=packet()
    print(text,json.dumps([case,mat,w],ensure_ascii=False),sep='\n')
    check(case,text,mat,w)
    folder.mkdir(exist_ok=False)
    info=deck.inventory(template)
    store(folder/'template.json',info)
    blocks=paper.extract(pdf,folder/'blocks.json')
    lines=[]
    for a,master in enumerate(info['masters']):
        for b,layout in enumerate(master):
            slots=', '.join(f"{p['idx']} {p['role'].split()[0]}" for p in layout['slots'])
            lines.append(f"{a}.{b}   {layout['name']}   {slots}")
    with fitz.open(pdf) as doc:
        for i,page in enumerate(doc,1):
            page.get_pixmap(matrix=fitz.Matrix(1.45,1.45)).save(folder/f'{i:03}.png')
            lines.append(f'\nPAGE {i}   {page.rect}')
            for k,v in blocks.items():
                if v['page']==i:
                    lines.append(k+' '+str([round(a,1) for a in v['bbox']])+' '+paper.norm(v['text']))
    (folder/'read.txt').write_text('\n'.join(lines),encoding='utf8')
    skeleton=dict(source=sig,pages=[dict(title='',lines=[['','']],notes='',refs=[],why='',scope='') for _ in range(w.get('count',1))])
    store(folder/'outline.json',skeleton)
    print('Check each page, especially tables and captions. Source key:',sig)

def choose(book,kind,name):
    usable=[]
    for master in book.slide_masters:
        for layout in master.slide_layouts:
            if name and name!=layout.name:continue
            ph=list(layout.placeholders)
            if layout._element.get('type','').lower().startswith('vert'):continue
            if any(x._element.xpath('.//p:ph[@orient="vert"] | .//a:bodyPr[@vert and @vert!="horz"] | .//a:xfrm[@rot and @rot!="0"]') for x in ph):continue
            title=[p for p in ph if p.placeholder_format.type in (Ph.TITLE,Ph.CENTER_TITLE)]
            body=[p for p in ph if p.placeholder_format.type in (Ph.OBJECT,Ph.BODY,Ph.TABLE,Ph.PICTURE)]
            if len(title)!=1 or len(body)!=(2 if kind=='figure' else 1):continue
            if any(None in [s.width,s.height,s.left,s.top] or s.left<0 or s.top<0 or
                   s.left+s.width>book.slide_width+Pt(1) or s.top+s.height>book.slide_height+Pt(1)
                   for s in [*title,*body]):continue
            if title[0].width<book.slide_width*.42:continue
            if kind=='figure':
                pics=[x for x in body if x.placeholder_format.type in (Ph.PICTURE,Ph.OBJECT)]
                if not pics:continue
                pic=max(pics,key=lambda x:x.width*x.height)
                text=next(z for z in body if z!=pic)
                if text.placeholder_format.type not in (Ph.OBJECT,Ph.BODY):continue
                body=[text,pic]
            elif kind=='table':
                if body[0].placeholder_format.type not in (Ph.TABLE,Ph.OBJECT):continue
            elif body[0].placeholder_format.type not in (Ph.OBJECT,Ph.BODY):continue
            if kind!='figure' and (body[0].width<book.slide_width*.55 or body[0].top<title[0].top+title[0].height):continue
            if kind=='figure' and any(z.height<Pt(54)for z in body):continue
            score=sum(x.width*x.height for x in body)
            if kind=='table' and body[0].placeholder_format.type==Ph.TABLE:score*=2
            usable.append((score,layout,[x.placeholder_format.idx for x in body]))
    require(usable and (not name or len(usable)==1),'review template slots for '+str(name or kind))
    _,layout,slots=max(usable,key=lambda r:r[0])
    s=book.slides.add_slide(layout)
    return s,[s.placeholders[i] for i in slots]

def expand(rows,blocks,w,times,rate):
    pages=[]
    for n,(r,t) in enumerate(zip(rows,times,strict=True),1):
        require(not set(r)-{'title','lines','notes','refs','why','scope','layout','figure','table','seconds'},'unknown page field')
        require(r['title'].strip() and r['notes'].strip() and r['scope'].strip() and r['why'].strip(),'explain page '+str(n))
        require(not ('figure'in r and 'table'in r),'separate figure and table')
        claims=[]
        keys=[]
        for key,line in r['lines']:
            q=blocks[key]['text'].strip()
            claims.append(dict(block=key,claim=line,quote=q,reading=dict(basis=q,limit=r['scope'],reason=r['why'])))
            keys.append(key)
        if 'figure'in r:keys.append(r['figure']['caption'])
        if 'table'in r:keys.extend([r['table']['caption'],*r['table']['blocks']])
        refs=[dict(block=k,quote=blocks[k]['text'].strip()) for k in dict.fromkeys(keys+r.get('refs',[]))]
        pages.append(dict(page=n,seconds=t,title=r['title'],claims=claims,notes=r['notes'],
                          note_sources=[dict(span=r['notes'],refs=refs,reason=r['why'])]))
    cfg=dict(count=len(rows),seconds=w['seconds'],words_per_minute=rate,require_note_sources=True,slides=pages)
    paper.validate(cfg,blocks)
    return cfg

def draw(slide,slots,r,p,blocks,pdf,doc,credit):
    title=slide.shapes.title
    brief.style(title,[p['title']],26 if title.height<Pt(52) else 30,Color.DARK_2,True)
    body=slots[0]
    pages=sorted({blocks[z['block']]['page'] for z in p['claims']})
    label=('p. ' if len(pages)==1 else 'pp. ')+', '.join(map(str,pages))
    if credit: label=credit+'    /    '+label
    def location(item):
        loc=item['label']+'   /   p. '+str(item['page'])
        others=[v for v in pages if v!=item['page']]
        if others:loc+='    ·    '+('文' if re.search('[一-鿿]',p['title']) else 'Text')+' p. '+', '.join(map(str,others))
        return loc
    meta={}
    lines=[x['claim'] for x in p['claims']]
    if 'table' in r:
        tab=printed.read_table(doc,blocks,r['table'],p['notes'])
        require(len(lines)==1,'give the table one reading cue')
        x,y,w,h=body.left,body.top,body.width,body.height
        body._element.getparent().remove(body._element)
        prompt=slide.shapes.add_textbox(x,y,w,Pt(46))
        brief.style(prompt,lines,20,Color.DARK_2)
        printed.draw(slide,(x,y+Pt(51),w,h-Pt(92)),tab)
        slot=slide.shapes.add_textbox(x,y+h-Pt(35),w,Pt(35))
        brief.style(slot,[location(tab)],15,Color.ACCENT_1,True)
        meta['table']=tab
    else:
        if 'figure'in r:
            spec=dict(r['figure'],slot=slots[1].placeholder_format.idx)
            meta['figure']=talk.add_figure(pdf,blocks,slide,spec)
            label=location(spec)
        brief.style(body,lines,19 if len(slots)>1 else 24,Color.DARK_2)
        f=body.text_frame
        f.margin_top=f.margin_bottom=Pt(0)
        if len(lines)>1:f.paragraphs[0].font.bold=True
        last=f.paragraphs[-1]
        last.space_after=Pt(5 if body.height<Pt(100) else 16)
        tail=f.add_paragraph()
        tail.text=label
        q=last._p.pPr
        from copy import deepcopy
        tail._p.replace(tail._p.get_or_add_pPr(),deepcopy(q))
        tail.font.size=Pt(15);tail.font.bold=True;tail.font.color.theme_color=Color.ACCENT_1
        tail.space_after=Pt(0)
    slide.notes_slide.notes_text_frame.text=r['notes']
    return meta

def publish(plan,folder):
    case,task,mat,w,pdf,template,sig=packet()
    rules=check(case,task,mat,w)
    data=parse(plan)
    require(data['source']==sig and set(data)<={'source','pages','words_per_minute','credit'},'reread original input or review outline fields')
    credit=''
    if 'credit'in data:
        author_block,credit=data['credit']
        require(credit.strip() and len(credit)<=70,'give a short author line')
    rows=data['pages']
    require(all(type(r) is dict for r in rows),'set one object per slide')
    n=len(rows)
    require(n>0 and w.get('count',n)==n,'page count')
    require('seconds' in w,'set the time limit from the work order before building')
    if 'layouts' in case:require(case['layouts']==w.get('layouts',case['layouts']),'layout disagreement')
    times=w.get('durations',[r.get('seconds') for r in rows])
    require(len(times)==n and all(type(t) is int and t>0 and r.get('seconds',t)==t for r,t in zip(rows,times)), 'confirm durations')
    rate=data.get('words_per_minute',w.get('words_per_minute'))
    require(type(rate) in (int,float) and 0<rate<=w.get('words_per_minute',rate),'confirm speaking rate')
    for v in [case,w]:
        require(v.get('min_slides',1)<=n<=v.get('max_slides',n) and v.get('count',n)==n,'slide limit')
        require(sum(times)<=min(v.get(x,sum(times)) for x in ('seconds','time_budget_sec','max_seconds')),'time limit')
        require(v.get('durations',times)==times,'different slide times')
    for k,rule in rules.items():
        if isinstance(rule,dict) and set(rule)&{'minItems','maxItems'}:
            count={'content_map':n,'exceptions':0,'previews':n}.get(k)
            a,b=rule.get('minItems',0),rule.get('maxItems',count)
            require(type(a)is int and type(b)is int and count is not None and 0<=a<=count<=b,'check array contract '+k)
    book=Presentation(template)
    require(not len(book.slides),'need empty template; preserve existing pages')
    d=folder/'evidence';d.mkdir()
    blocks=paper.extract(pdf,d/'blocks.json')
    require(not parse(d/'blocks.json')['pages_without_text'],'inspect scans in the original before authoring')
    if credit:
        names=re.findall(r"[^\W\d_]+",credit)
        byline=blocks[author_block]['text']
        check_names=[x for x in names if x.lower() not in ('et','al','and','等')]
        require(check_names and all(paper.literal(x,byline) for x in check_names),'check author credit on title page')
        rows[0].setdefault('refs',[]).append(author_block)
    cfg=expand(rows,blocks,w,times,rate)
    for item in [case,mat,w]:
        for marker in ('figure','table'):
            key='required_'+marker
            if key in item:
                tags=[r[marker]['label'] for r in rows if marker in r]
                require(any(t==item[key] or re.fullmatch(r'(?i)(?:fig(?:ure)?[.]?|图|table|表)\s*'+re.escape(str(item[key])),t) for t in tags),'verify '+key)
    script=store(d/'expanded.json',cfg)
    shutil.copyfile(plan,d/'outline.json')
    layouts=w.get('layouts',case.get('layouts',[None]*n))
    mapping=[]
    with fitz.open(pdf)as doc:
        for r,p,layout in zip(rows,cfg['slides'],layouts,strict=True):
            try:
                require(not layout or r.get('layout',layout)==layout,'requested layout differs')
                kind='table' if 'table'in r else 'figure' if 'figure'in r else 'words'
                s,slots=choose(book,kind,layout or r.get('layout'))
                slot_ids=[v.placeholder_format.idx for v in slots]
                meta=draw(s,slots,r,p,blocks,pdf,doc,credit if p['page']==1 else '')
                refs=[f"{pdf.name} p. {blocks[c['block']]['page']} block {c['block']}"for c in p['claims']]
                if p['page']==1 and credit:refs.append(credit+' / '+pdf.name+' block '+author_block)
                for name,item in meta.items():
                    refs.append(f"{pdf.name} {item['label']} p. {item['page']}")
                refs+=notes.labels(pdf,notes.verify(p,blocks))
                loc=dict(layout=s.slide_layout.name,master=str(s.slide_layout.slide_master.part.partname),
                         slots=slot_ids,kind=kind)
                mapping.append(dict(page=p['page'],claim=p['title'],notes=r['notes'],seconds=p['seconds'],sources=refs,
                                    changes=[loc],uncertainty=r['scope'],reason=r['why'],**meta))
            except Exception as exc:raise ValueError('slide '+str(p['page'])+': '+str(exc)) from exc
    src=folder/'presentation.pptx';export=folder/'presentation.pdf'
    book.save(src)
    proof=folder/'proof'
    report=deck.review(src,proof)
    shutil.copy2(proof/export.name,export)
    tpl=deck.check_template(template,report)
    with zipfile.ZipFile(template) as a,zipfile.ZipFile(src)as b:
        for key in a.namelist():
            if key.startswith(('ppt/slideMasters/','ppt/slideLayouts/','ppt/theme/')):
                require(a.read(key)==b.read(key),'template part changed: '+key)
    with fitz.open(export)as projection:
        for m,item,page in zip(mapping,report['slides'],projection,strict=True):
            where='slide '+str(m['page'])+': '
            require(m['notes']==item['notes'] and brief.flat(m['claim'])in brief.flat(item['pdf_text']),where+'read back title and notes')
            require(not item['review'] and not item['edge_words'],where+'inspect layout '+str(item['review'] or item['edge_words'])[:230])
            require(brief.flat(w.get('brand','')) in brief.flat(item['pdf_text']),where+'check brand')
            for b in page.get_text('dict',flags=0)['blocks']:
                for line in b.get('lines',[]):
                    if any(v['size']>=15 and v['text'].strip() for v in line['spans']):
                        require(line['dir'][0]>.99,where+'unexpected rotated text')
            if 'figure'in m:require(any(h.get('image_sha256')==m['figure']['image_sha256']for h in item['shapes']),where+'check crop')
            if 'table'in m:
                grid=m['table']['rows']
                require([v['table']for v in item['shapes']if 'table'in v]==[grid],where+'reopen editable cells')
                sl=Presentation(src).slides[m['page']-1]
                obj=next(h for h in sl.shapes if h.has_table)
                y=obj.top
                for i,r in enumerate(grid):
                    x=obj.left;h=obj.table.rows[i].height
                    for j,text in enumerate(r):
                        width=obj.table.columns[j].width
                        box=fitz.Rect([v/12700 for v in [x,y,x+width,y+h]])
                        observed=page.get_text(clip=box+(-1,-1,1,1))
                        require(brief.flat(observed)==brief.flat(text),where+f'cell {i+1},{j+1} clipped or moved: {text}')
                        x+=width
                    y+=h
    audit=dict(template=tpl,seconds=sum(times),words_per_minute=rate,packet=sig,
               source_sha256=digest(src),pdf_sha256=digest(export),input_sha256={pdf.name:digest(pdf),template.name:digest(template)},
               plan_sha256=digest(plan),pair=deck.pair(src,export))
    result=store(folder/'result.json',dict(case_id=case['case_id'],status='complete',content_map=mapping,
            editable_source=src.name,export_artifact=export.name,compliance_checks=audit,exceptions=[],
            previews=['proof/page-%03d.png'%i for i in range(1,n+1)]))
    store(d/'notes.json',notes.audit(pdf,script,src,result))

def issue(plan,O=O):
    O.mkdir(exist_ok=True,parents=True)
    require(not O.is_symlink() and not any(O.iterdir()),'use an empty destination')
    with tempfile.TemporaryDirectory() as td:
        folder=Path(td)
        try:publish(plan,folder)
        except Exception as exc:
            failure=dict(case_id=parse(src('case.json'))['case_id'],status='partial',content_map=[],
                         compliance_checks=dict(issued=False),exceptions=[str(exc)])
            with (O/'result.json').open('x',encoding='utf-8') as f:json.dump(failure,f,ensure_ascii=False,indent=2)
            raise
        require(not any(O.iterdir()),'destination changed')
        for p in sorted(folder.iterdir(),key=lambda p:p.name=='result.json'):
            shutil.move(str(p),O/p.name)

if __name__=='__main__':
    op=sys.argv[1:]
    if len(op)==2 and op[0]=='read':scan(Path(op[1]))
    elif len(op)==3 and op[0]=='build':
        tmp=Path(op[2]).resolve()
        require(Path('/app/work') in tmp.parents and not tmp.exists(),'use a NEW folder in /app/work')
        issue(Path(op[1]),tmp)
    elif op and op[0]=='build' and len(op)==2:issue(Path(op[1]))
    else:raise SystemExit('session.py read NEW_DIR | build OUTLINE.json')
