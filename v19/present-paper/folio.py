"""Inspect the real paper and template, then build a reviewed briefing. No external tools beyond the local renderer."""
from pathlib import Path
import json,sys,re,io,shutil,tempfile,math,zipfile
import fitz
from pptx import Presentation
from pptx.util import Pt
from pptx.dml.color import RGBColor
from pptx.enum.shapes import PP_PLACEHOLDER as PH
from pptx.enum.text import PP_ALIGN,MSO_ANCHOR,MSO_AUTO_SIZE
from pptx.oxml.xmlchemy import OxmlElement
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE,XL_LABEL_POSITION
from contract import parse,digest
import paper,deck
from folio_data import bind,require,clean,norm

I=Path('/input');O=Path('/app/output')
def store(f,x):
    with f.open('x',encoding='utf8')as h:json.dump(x,h,indent=2,ensure_ascii=False)
def infile(n):
    f=(I/n).resolve()
    require(I in f.parents and f.is_file(),'missing/outside input '+n)
    return f

def load():
    spec=parse(infile('case.json'));work=parse(infile('artifacts/slide-workorder.json'))
    mat=parse(infile('material.json'));infile('task.md').read_text(encoding='utf-8-sig')
    for record in spec.get('input_files',[]):
        if isinstance(record,str):infile(record)
        else:
            f=infile(record['path'])
            require(record.get('sha256',digest(f))==digest(f) and record.get('bytes',f.stat().st_size)==f.stat().st_size,'changed input '+f.name)
    return spec,work,infile(mat['primary']),infile(work['template'])

def inspect():
    require(not any(Path.cwd().iterdir()),'inspect requires an empty working directory')
    spec,w,p,t=load()
    from mandate import enforce
    enforce(I,spec,w,inspect=True)
    doc=Presentation(t)
    pages=paper.extract(p)
    print('Inputs inspected. Read the work order and captions. Select physical blocks and rectangles from the pages.')
    with fitz.open(p) as pdf:
        geometry=[]
        for i,page in enumerate(pdf,1):
            with Path(f'original-{i:03d}.png').open('xb')as image:
                image.write(page.get_pixmap(matrix=fitz.Matrix(1.3,1.3)).tobytes('png'))
            geometry.append(dict(page=i,size=list(page.rect),words=page.get_text('words')))
    store(Path('catalog.json'),dict(paper=digest(p),template=digest(t),case=digest(infile('case.json')),
         source=pages,geometry=geometry,template_info=deck.inventory(t),order=w))
    print(len(pages),'blocks;',len(doc.slides),'existing slides;',len(doc.slide_layouts),'layouts')
    # A compact reading index avoids feeding all word coordinates to a planning session.
    sheet=[f'paper {digest(p)}',f'template {digest(t)}',f'case {digest(infile("case.json"))}']
    sheet+=['layout '+s.name for s in doc.slide_layouts]
    for key,b in pages.items():
        line=clean(b['text']);hit=re.search(r'(?i)(?:figure|table|fig[.]|图|表)\s*\d+',line)
        sheet.append(key+'  '+(line[max(0,hit.start()-16):hit.start()+130]if hit else line[:122]))
    with Path('reading.txt').open('x',encoding='utf8')as f:f.write('\n'.join(sheet)+'\n')
    with Path('outline.json').open('x',encoding='utf8')as f:
        json.dump(dict(paper=digest(p),template=digest(t),case=digest(infile('case.json')),credit='',
             slides=[dict(title='',claims=[['','']],refs=[],sec=s,notes='',scope='')for s in w.get('durations',[None]*w['count'])]),f,ensure_ascii=False,indent=2)

def slot(book,requested):
    candidates=[]
    for l in book.slide_layouts:
        if requested and l.name!=requested:continue
        title=[s.placeholder_format.idx for s in l.placeholders if s.placeholder_format.type in (PH.TITLE,PH.CENTER_TITLE)]
        body=[s.placeholder_format.idx for s in l.placeholders if s.placeholder_format.type in (PH.OBJECT,PH.BODY)]
        if len(title)==len(body)==1:candidates.append((l,title[0],body[0]))
    require(candidates and (not requested or len(candidates)==1),'no unique suitable title/body layout for '+str(requested))
    return candidates[0]

def frame(s,x,y,w,h):
    require(min(w,h)>0,'insufficient area')
    s.left,s.top,s.width,s.height=map(Pt,(x,y,w,h))

def style(obj,size,col,bold=False,center=False):
    f=obj.text_frame;f.auto_size=MSO_AUTO_SIZE.NONE;f.vertical_anchor=MSO_ANCHOR.MIDDLE;f.word_wrap=True
    f.margin_top=f.margin_bottom=Pt(0);f.margin_left=f.margin_right=Pt(2)
    for j,p in enumerate(f.paragraphs):
        p.font.size=Pt(size);p.font.name='Liberation Sans';p.font.bold=bold;p.font.color.rgb=RGBColor.from_string(col)
        p.alignment=PP_ALIGN.CENTER if center else PP_ALIGN.LEFT;p.space_before=Pt(12 if j else 0);p.space_after=Pt(0)
        pp=p._p.get_or_add_pPr();pp.set('marL','0');pp.set('indent','0')
        for n in list(pp):
            if n.tag.split('}')[-1] in ('buChar','buAutoNum','buBlip','buNone'):pp.remove(n)
        pp.insert_element_before(OxmlElement('a:buNone'),'a:tabLst','a:defRPr','a:extLst')

def note(slide,s,rect,size,col,bold=False):
    sh=slide.shapes.add_textbox(*map(Pt,rect));sh.text=s;style(sh,size,col,bold)
    return sh

def tabulate(slide,t,box,col):
    rows=t['rows'];x,y,w,h=box;N=len(rows);K=len(rows[0])
    h=min(h,N*53);require(h/N>=29,'table too dense. Select fewer measurements')
    table=slide.shapes.add_table(N,K,*map(Pt,(x,y,w,h))).table
    widths=[max([len(r[j])for r in rows]+[6])for j in range(K)]
    weights=[max(9,q)for q in widths]
    for j,c in enumerate(table.columns):c.width=Pt(w*weights[j]/sum(weights))
    for i,rr in enumerate(rows):
        for j,val in enumerate(rr):
            c=table.cell(i,j);c.text=val;c.vertical_anchor=MSO_ANCHOR.MIDDLE;c.margin_left=c.margin_right=Pt(2);c.margin_top=c.margin_bottom=Pt(0)
            c.fill.solid();c.fill.fore_color.rgb=RGBColor.from_string(col if not i else ('E6EFF2'if i%2 else 'F3F6F7'))
            style(c,17 if N<=6 else 16,'FFFFFF' if i==0 else ('182D38'if j<K-1 else col),not i or j==K-1,True)
    for row in table.rows:row.height=Pt(h/N)

def graph(slide,t,box,col):
    rows=t['rows'];require(len(rows[0])==2,'optional chart needs one printed series')
    vals=[r[1]for r in rows[1:]]
    require(len({len(v.partition('.')[2])for v in vals})==1 and all(float(v)>0 and math.isfinite(float(v))for v in vals),'chart requires common precision and positive values')
    places=len(vals[0].partition('.')[2]);fmt='0'+('.'+'0'*places if places else '')
    data=CategoryChartData();data.categories=[r[0]for r in rows[1:]]
    data.add_series(rows[0][1],[float(v)for v in vals],number_format=fmt)
    ch=slide.shapes.add_chart(XL_CHART_TYPE.BAR_CLUSTERED,*map(Pt,box),data).chart
    ch.has_legend=False;ch.has_title=False;ch.category_axis.reverse_order=True
    ch.value_axis.minimum_scale=0;ch.value_axis.maximum_scale=max(map(float,vals))*1.29
    ch.value_axis.visible=False;ch.value_axis.has_major_gridlines=False
    ch.category_axis.tick_labels.font.size=Pt(16)
    ss=ch.series[0];ss.format.fill.solid();ss.format.fill.fore_color.rgb=RGBColor.from_string(col)
    plot=ch.plots[0];plot.gap_width=80;plot.has_data_labels=True
    l=plot.data_labels;l.position=XL_LABEL_POSITION.OUTSIDE_END;l.show_value=True;l.font.size=Pt(17);l.font.bold=True;l.number_format=fmt
    l.font.color.rgb=RGBColor.from_string('162E3C')

def put(book,layout,ti,bi,p,pic,cfg,plan):
    W,H=book.slide_width/12700,book.slide_height/12700
    require(W>=650 and H>=455,'small template needs individual layout')
    col=plan.get('accent','174A5E');fg='182F3C'
    rgb=[int(col[n:n+2],16)/255 for n in (0,2,4)]
    require(len(col)==6 and 1.05/(.05+sum(a*(v/12.92 if v<=.04045 else ((v+.055)/1.055)**2.4)for a,v in zip((.2126,.7152,.0722),rgb)))>=4.5,'need a darker accent on the approved light layout')
    slide=book.slides.add_slide(layout);title=slide.placeholders[ti];body=slide.placeholders[bi]
    m=W*.051;w=W-2*m;y=max((title.top+title.height)/12700+8,94)
    foot=H-84;h=foot-y-12
    require(h>205,'insufficient body area in this layout')
    title.text=p['claim'];style(title,29 if W>=830 else 26,col,True)
    body.text='\n'.join(x['claim']for x in p['statements'])
    refs=sorted(set(r['page']for r in p['anchors'].values()))
    source=[plan['credit']]
    if pic:
        f=p['figure'];source.append(f['label']+' · p. '+str(f['page']))
        pw,ph=f['pixels'];wide=pw/ph>2.25
        if wide:
            bh=min(h*.29,90)
            frame(body,m,y,w,bh);style(body,20,fg)
            x0,y0,width,height=m,y+bh+4,w,h-bh-4
        else:
            left=0.41 if pw/ph<.95 else 0.54
            x0,y0,width,height=m,y,w*left,h
            frame(body,m+width+22,y,w-width-22,h);style(body,21,fg)
        scale=min(width/pw,height/ph);a,b=pw*scale,ph*scale
        shape=slide.shapes.add_picture(io.BytesIO(pic),Pt(x0+(width-a)/2),Pt(y0+(height-b)/2),Pt(a),Pt(b))
        shape.name=f['label'];f['frame_pt']=[shape.left/12700,shape.top/12700,a,b]
    elif p['table']:
        tab=p['table'];source.append(tab['label']+' · p. '+str(tab['page'])+' · selected rows')
        bh=64;frame(body,m,y,w,bh);style(body,20,fg)
        y+=bh+5;h-=bh+5
        if cfg['matrix'].get('chart') is True:
            tabulate(slide,tab,(m,y,w,110),col)
            graph(slide,tab,(m,y+114,w,h-114),col)
        else:tabulate(slide,tab,(m,y,w,h),col)
    else:
        frame(body,m,y,w,h);style(body,24 if len(body.text)<180 else 22,fg)
    exhibit=p['figure'] or p['table']
    other=[n for n in refs if not exhibit or n!=exhibit['page']]
    if other:source.append(('p. ' if len(other)==1 else 'pp. ')+', '.join(map(str,other)))
    if p['table']:source.append(p['table']['measure'])
    credit='     /     '.join(source)
    note(slide,credit,(m,foot,w,32),13,col,True)
    slide.notes_slide.notes_text_frame.text=p['notes']
    p.update(credit=credit,layout=layout.name,slots=[ti,bi],changes=[dict(action='create',layout=layout.name,
        content='editable title and body, attached notes and citation',table=bool(p['table']),picture=bool(pic),
        chart=cfg.get('matrix',{}).get('chart',False))])

def validate_inputs(spec,w,plan,p,t):
    require(not any(w.get(k) for k in ('frozen','protected_pages','starting_deck','edit_pages')),'fixed or editable source pages require targeted editing')
    require(w.get('mode')=='create' and not w.get('starting') and not spec.get('starting'),'do not replace an existing deck')
    require(plan.get('paper')==digest(p) and plan.get('template')==digest(t),'reviewed plan refers to different source files')
    if 'case'in plan:require(plan['case']==digest(infile('case.json')),'different work order')
    require(all(k in plan for k in ('slides','credit')) and plan['credit'].strip(),'identify the authors')
    n=len(plan['slides']);require(n==w['count'] and spec.get('min_slides',1)<=n<=spec.get('max_slides',n),'page count mismatch')
    times=[s['sec'] for s in plan['slides']]
    require(sum(times)<=min(w['seconds'],spec.get('time_budget_sec',w['seconds'])) and w.get('durations',times)==times,'timing mismatch')
    require('layouts' not in w or len(w['layouts'])==n,'layout count')
    fields=spec['output_contract'];have={'case_id','status','editable_source','export_artifact','content_map','compliance_checks','exceptions','previews'}
    for name in fields:
        s=fields.get(name) if isinstance(fields,dict) else {}
        s=s if isinstance(s,dict) else {}
        require(name in have or s.get('required')is False,'unsupported required field '+str(name))
        if name in ('editable_source','export_artifact'):
            require(s.get('value','presentation.'+('pptx'if name=='editable_source'else'pdf'))=='presentation.'+('pptx'if name=='editable_source'else'pdf'),'nonstandard paths require manual packaging')
    require({'editable_source','export_artifact'}<=set(fields),'confirm approval of both outputs before running')
    return times

def build(planfile,folder):
    spec,w,p,t=load()
    plan=parse(planfile)
    from mandate import preflight,validate
    partial=preflight(I,spec,w,'folio',[s['sec'] for s in plan['slides']],plan)
    times=validate_inputs(spec,w,plan,p,t)
    book=Presentation(t);require(not len(book.slides) and len(book.slide_masters)==1,'preserve the source deck. Need an approved empty single-master template')
    blocks=paper.extract(p);items=[];blobs=[]
    with fitz.open(p)as doc:
        require(all(page.get_text().strip()for page in doc),'inspect missing text or scanned pages')
        for i,raw in enumerate(plan['slides'],1):
            try:
                info,blob=bind(raw,blocks,doc)
                rate=w.get('words_per_minute',120)
                words=len(re.findall(r'[\u3400-\u9fff]|[\w%-]+(?:\.\d+)?',info['notes']))
                require(words*60<=info['seconds']*rate,'spoken text exceeds estimated time')
                info.update(page=i,word_count=words,rate_limit=rate)
                items.append(info);blobs.append(blob)
            except Exception as e:raise ValueError(f'page {i}: {e}')from e
    for i,(info,blob,raw) in enumerate(zip(items,blobs,plan['slides'])):
        style_name=w['layouts'][i] if 'layouts'in w else raw.get('layout',plan.get('layout'))
        put(book,*slot(book,style_name),info,blob,raw,plan)
    src=folder/'presentation.pptx';book.save(src)
    rec=deck.review(src,folder/'proof');pdf=folder/'presentation.pdf';shutil.copyfile(folder/'proof/presentation.pdf',pdf)
    template=deck.check_template(t,rec)
    issues=[]
    for a,s in zip(items,rec['slides'],strict=True):
        if w.get('brand'):require(norm(w['brand']) in norm(s['pdf_text']),'check visible template brand')
        require(a['notes']==s['notes'],'speaker notes changed')
        if a['figure']:require(a['figure']['embedded_sha256'] in [sh.get('image_sha256')for sh in s['shapes']],'image bytes changed')
        if a['table']:
            tab=a['table']
            require([sh['table'] for sh in s['shapes'] if 'table' in sh]==[tab['rows']],'table mismatch')
            if a['changes'][0]['chart']:
                import openpyxl
                from zipfile import ZipFile
                sh,=[sh for sh in Presentation(src).slides[a['page']-1].shapes if sh.has_chart]
                sheet=openpyxl.load_workbook(io.BytesIO(sh.chart.part.chart_workbook.xlsx_part.blob),data_only=False).active
                require(sheet.cell(1,2).value==tab['rows'][0][1],'chart series label changed')
                for ix,(name,value) in enumerate(tab['rows'][1:],2):
                    require(sheet.cell(ix,1).value==name and sheet.cell(ix,2).value==float(value),'chart category or embedded value changed')
                require([sh['chart'][0]['values'] for sh in s['shapes'] if 'chart'in sh]==[[float(r[-1])for r in tab['rows'][1:]]],'chart mismatch')
        missing=[v for v in [a['claim'],a['credit']]+[x['claim']for x in a['statements']] if norm(v)not in norm(s['pdf_text'])]
        if missing or s['review'] or s['edge_words']:issues.append(dict(page=a['page'],missing=missing,review=s['review'],edge=s['edge_words']))
    checks=dict(seconds=sum(times),template=template,paper_sha256=digest(p),template_sha256=digest(t),outline_sha256=digest(planfile),
        pair=deck.pair(src,pdf),review='Readability, free paraphrases, implied scope, subpanels and scientific conclusions require review against the supplied blocks.')
    result=dict(case_id=spec['case_id'],status='partial'if issues else 'complete',exceptions=issues,
        editable_source=src.name,export_artifact=pdf.name,content_map=items,previews=[f'proof/page-{i:03d}.png'for i in range(1,len(items)+1)],compliance_checks=checks)
    try:validate(spec,'folio',result,partial=partial)
    except ValueError as exc:
        if issues:
            raise ValueError('problem on page(s) '+', '.join(str(v['page']) for v in issues)+': '+str(exc)) from exc
        raise
    store(folder/'result.json',result)

def main():
    if sys.argv[1:]==['inspect']:
        try:return inspect()
        except Exception as error:
            if O.is_dir() and not O.is_symlink() and not any(O.iterdir()):
                store(O/'result.json',dict(case_id=parse(infile('case.json')).get('case_id'),status='partial',content_map=[],
                    exceptions=[str(error)],compliance_checks=dict(issued=False)))
            raise
    if len(sys.argv)==3 and sys.argv[1]=='page':
        n=int(sys.argv[2]);cat=parse(Path('catalog.json'))
        require(1<=n<=len(cat['geometry']),'unknown physical page')
        print('Select rectangles in PDF points, upper left origin.')
        for key,b in cat['source'].items():
            if b['page']==n:print(key,[round(x,1)for x in b['bbox']],clean(b['text']))
        for w in cat['geometry'][n-1]['words']:
            if any(c.isdigit()for c in w[4]):print(w[4],[round(x,1)for x in w[:4]])
        return
    require(len(sys.argv)==3 and sys.argv[1]=='build','folio.py inspect | folio.py build reviewed.json')
    require(O.is_dir() and not O.is_symlink() and not any(O.iterdir()),'empty output directory needed')
    try:
        with tempfile.TemporaryDirectory(dir=Path.cwd())as tmp:
            build(Path(sys.argv[2]),Path(tmp))
            require(not any(O.iterdir()),'output occupied during review')
            for f in sorted(Path(tmp).iterdir(),key=lambda f:f.name=='result.json'):shutil.move(str(f),O/f.name)
    except Exception as exc:
        if not any(O.iterdir()):
            store(O/'result.json',dict(case_id=parse(infile('case.json'))['case_id'],status='partial',
                exceptions=[str(exc)],content_map=[],compliance_checks=dict(issued=False)))
        raise

if __name__=='__main__':main()
