"""Assemble an editable brief; preserve the published figure as one source object."""
from pathlib import Path
import re,sys,json,shutil,hashlib
from pptx import Presentation
from pptx.util import Pt
from pptx.enum.dml import MSO_THEME_COLOR as Color
from pptx.enum.shapes import PP_PLACEHOLDER as Role
from pptx.enum.text import PP_ALIGN,MSO_ANCHOR,MSO_AUTO_SIZE
from pptx.oxml.xmlchemy import OxmlElement
import paper,notes,deck,reading,talk
from contract import parse,digest
from reading import require

def store(p,a):
    p.write_text(json.dumps(a,indent=2,ensure_ascii=False))
    return p
def flat(t):return ''.join(t.split())
def style(item,lines,size,color=Color.DARK_2,strong=False,top=False):
    f=item.text_frame
    f.word_wrap=True;f.auto_size=MSO_AUTO_SIZE.NONE
    f.margin_left=f.margin_right=Pt(1)
    f.vertical_anchor=MSO_ANCHOR.TOP if top else MSO_ANCHOR.MIDDLE
    f.text='\n'.join(lines)
    for j,p in enumerate(f.paragraphs):
        p.font.size=Pt(size)
        p.font.color.theme_color=color;p.font.bold=strong
        p.alignment=PP_ALIGN.LEFT
        p.space_before=Pt(0);p.space_after=Pt(17 if j+1<len(lines) else 0)
        prop=p._p.get_or_add_pPr()
        prop.set('marL','0');prop.set('indent','0')
        prop.insert_element_before(OxmlElement('a:buNone'),'a:tabLst','a:defRPr','a:extLst')

def layout(book,two):
    fits=[]
    for candidate in book.slide_layouts:
        title=[x for x in candidate.placeholders if x.placeholder_format.type==Role.TITLE]
        objects=sorted([x for x in candidate.placeholders if x.placeholder_format.type in (Role.OBJECT,Role.BODY)],key=lambda x:x.left)
        if len(title)!=1 or len(objects)!=(2 if two else 1) or title[0].width<book.slide_width*.72:continue
        if any(o.top<title[0].top+title[0].height or o.height<Pt(180) or o.top+o.height>book.slide_height-Pt(38) for o in objects):continue
        if two and objects[0].left+objects[0].width>objects[1].left:continue
        fits.append((sum(o.width*o.height for o in objects),candidate,[x.placeholder_format.idx for x in objects]))
    require(fits,'no safe body layout')
    _,selected,ids=max(fits,key=lambda a:a[0]);s=book.slides.add_slide(selected)
    return s,[s.placeholders[idx] for idx in ids]
def point_table(slide,ph,plan):
    rows=[plan['columns']]+[[r['group'],r['n'],r['estimate'],f"[{r['low']}, {r['high']}]"] for r in plan['rows']]
    h=Pt(min(55*len(rows),ph.height/12700-69))
    require(h>Pt(35*len(rows)),'inspect table size')
    l=ph.left;w=ph.width;y=ph.top
    frame=slide.shapes.add_table(len(rows),4,l,y,w,h)
    tab=frame.table
    for col,frac in enumerate([.28,.15,.26,.31]):tab.columns[col].width=int(w*frac)
    for j,row in enumerate(rows):
        for i,v in enumerate(row):
            c=tab.cell(j,i);c.text=v;c.vertical_anchor=MSO_ANCHOR.MIDDLE
            c.fill.solid()
            c.fill.fore_color.theme_color=Color.ACCENT_1 if j<2 else Color.LIGHT_1
            if j==1:c.fill.fore_color.brightness=.85
            p=c.text_frame.paragraphs[0];p.alignment=PP_ALIGN.LEFT if not i else PP_ALIGN.CENTER
            p.font.size=Pt(17 if j==0 else 19);p.font.bold=j<=1
            p.font.color.theme_color=Color.LIGHT_1 if j==0 else Color.DARK_2
            c.margin_left=c.margin_right=Pt(6)
    ph._replace_placeholder_with(frame.element)
    line=slide.shapes.add_textbox(l,y+h+Pt(10),w,Pt(55))
    style(line,[plan['contrast']],18)
    return rows

def make(pdf,template,work,p,blocks,dest):
    book=Presentation(template)
    if len(book.slides):
        require(work.get('replace_template_demo') is True,'template sample not authorized')
        for node in list(book.slides._sldIdLst):
            book.part.drop_rel(node.rId);book.slides._sldIdLst.remove(node)
    maps=[];audit=[]
    for j,row in enumerate(p['slides'],1):
        kind=row['role'];s,slots=layout(book,kind=='figure')
        title=s.shapes.title
        title.left,title.top,title.width,title.height=slots[0].left,title.top,title.width,title.height
        tsize=28 if book.slide_width<Pt(820) else 32
        if len(row['title'])>42:tsize-=3
        style(title,[row['title']],tsize,Color.ACCENT_1,True)
        refs=list(dict.fromkeys(f"{pdf.name} p. {blocks[c['block']]['page']} block {c['block']}" for c in row['claims']))
        trail=notes.verify(row,blocks);refs+=notes.labels(pdf,trail)
        locations=sorted(set(blocks[c['block']]['page'] for c in row['claims']))
        label='   /   '.join([pdf.name,'pp. '+', '.join(map(str,locations)) if len(locations)>1 else 'p. '+str(locations[0])])
        proof=dict(page=j,role=kind,layout=s.slide_layout.name,oral=trail)
        if kind=='results':
            proof['table']=point_table(s,slots[0],p);label=f"{p['label']}   pp. {p['table_pages'][0]}–{p['table_pages'][1]}    /    {label}"
            refs.append(p['label']+' | '+p['contrast'])
        else:
            if kind=='figure':
                spec=dict(page=p['figure_page'],caption=p['caption'],label=p['figure_label'],slot=slots[0].placeholder_format.idx,clip=p['clip'])
                proof['figure']=talk.add_figure(pdf,blocks,s,spec)
                label=f"{p['figure_label']}   p. {p['figure_page']}    /    {label}"
                refs.append(p['figure_label']+' | '+str(p['figure_page'])+' | '+proof['figure']['image_sha256'])
                box=slots[-1]
                box.left,box.top,box.width,box.height=box.left+Pt(12),box.top,box.width-Pt(12),box.height
                style(slots[-1],row['body'],18 if book.slide_width<Pt(845) or len(row['body'])>2 else 21)
            else:
                style(slots[-1],row['body'],22 if book.slide_width<Pt(835) else 25)
                first=slots[-1].text_frame.paragraphs[0]
                first.font.size=Pt(25 if book.slide_width<Pt(835) else 29)
                first.space_after=Pt(30)
                first.font.bold=True
        footer=s.shapes.add_textbox(title.left,book.slide_height-Pt(40),book.slide_width-2*title.left,Pt(28))
        style(footer,[label],14,Color.ACCENT_1)
        s.notes_slide.notes_text_frame.text=row['notes']
        audit.append(proof)
        maps.append(dict(page=j,claim=row['title'],notes=row['notes'],sources=refs,seconds=row['seconds'],changes=[dict(section=kind,layout=s.slide_layout.name)],uncertainty='Read the uncertainty intervals in context. No extrapolation beyond the study.'))
    book.save(dest)
    return maps,audit

def run(I,O):
    from mandate import stage
    stage(I,O,lambda work:_build_brief(I,work))

def _build_brief(I,O):
    def path(v):
        f=(I/v).resolve();require(I in f.parents and f.is_file(),'source path');return f
    deck.check_destination(O)
    d=O/'evidence';d.mkdir()
    spec=parse(path('case.json'));work=parse(path('artifacts/slide-workorder.json'));mat=parse(path('material.json'))
    require(not spec.get("table_requirements"), "assigned native tables require compact.py")
    from mandate import preflight,validate
    partial=preflight(I,spec,work,'brief')
    require(work['mode']=='create','wrong mode')
    for f in spec.get('input_files',[]):require(f.get('sha256',digest(path(f['path'])))==digest(path(f['path'])),'input digest')
    pdf=path(mat['primary']);template=path(work['template'])
    blocks=paper.extract(pdf,d/'blocks.json')
    if parse(d/'blocks.json')['pages_without_text']:
        paper.extract(pdf,d/'ocr-blocks.json',scans=d/'ocr')
        raise ValueError('scan requires inspection of original, OCR and table signs')
    require('figure' in work.get('instruction','').lower() or '图' in work.get('instruction',''),'confirm figure policy')
    require(not work.get('layouts'),'use reviewed layout plan for assigned page layouts')
    plan=reading.select(pdf,blocks,work)
    file=store(d/'reading.json',plan)
    paper.validate(plan,blocks)
    tmp=d/'presentation.pptx'
    mapping,audit=make(pdf,template,work,plan,blocks,tmp)
    store(d/'audit.json',audit)
    real=Presentation(tmp)
    report=deck.review(tmp,O/'proof');issues=[]
    template_check=deck.check_template(template,report)
    for j,(slide,m,a,visual) in enumerate(zip(real.slides,mapping,audit,report['slides'],strict=True),1):
        require(m['notes']==visual['notes'] and slide.shapes.title.text==m['claim'],'title or notes changed')
        if 'table' in a:
            tab=next(x.table for x in slide.shapes if x.has_table)
            require([[c.text for c in r.cells] for r in tab.rows]==a['table'],'table readback')
            printed=flat(visual['pdf_text']).replace('−','-')
            for row in a['table']:
                for val in row:
                    require(flat(val).replace('−','-') in printed,'missing rendered cell')
        if 'figure' in a:
            pic=next(x for x in slide.shapes if x.element.tag.endswith('}pic'))
            require(hashlib.sha256(pic.image.blob).hexdigest()==a['figure']['image_sha256'],'image readback')
        require(flat(work.get('brand','')) in flat(visual['pdf_text']),'missing brand')
        if visual['review'] or visual['edge_words']:issues.append(dict(page=j,review=visual['review'],edge=visual['edge_words']))
    source=O/'presentation.pptx';export=O/'presentation.pdf'
    pair=deck.pair(tmp,O/'proof/presentation.pdf')
    checks=dict(template=template_check,input_sha256={pdf.name:digest(pdf),template.name:digest(template)},source_sha256=digest(tmp),pdf_sha256=digest(O/'proof/presentation.pdf'),pair=pair,seconds=sum(work['durations']))
    contract=store(d/'result.json',dict(case_id=spec['case_id'],status='partial' if issues else 'complete',editable_source=source.name,export_artifact=export.name,content_map=mapping,compliance_checks=checks,exceptions=issues))
    validate(spec,'brief',parse(contract),partial=partial)
    store(d/'notes-audit.json',notes.audit(pdf,file,tmp,contract))
    shutil.copy2(tmp,source);shutil.copy2(O/'proof/presentation.pdf',export);shutil.copy2(contract,O/'result.json')
if __name__=='__main__':run(*[Path(v).resolve() for v in (sys.argv[1:] or ['/input','/app/output'])])
