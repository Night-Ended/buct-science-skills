"""Source-bound briefing for structured short reports with a raw measurements CSV."""
from pathlib import Path
from decimal import Decimal
from fractions import Fraction
from collections import defaultdict
import re, csv, json, tempfile, shutil, sys, fitz
from pptx import Presentation
from pptx.util import Pt
from lxml import etree as ET
from contract import digest, parse
from research import choose, put, chart, verify_chart, compact
from bindings import need
from citations import place, inspect as read_footer
from opc import Package
import deck

def save(path,data):
    path.open('x').write(json.dumps(data,indent=2,ensure_ascii=False,allow_nan=False)+'\n')

class SourceReview(ValueError):
    """A located source conflict, not an exception handler for arbitrary failures."""
    def __init__(self,reason,**fields):
        self.evidence=dict(problem=reason,**fields)
        super().__init__(reason)


def records(path):
    with path.open(encoding='utf-8-sig',newline='') as f:
        rows=list(csv.reader(f,strict=True))
    need(len(rows)>2 and len(rows[0])>1,'empty measurement file')
    names=rows[0]
    need(len(set(names))==len(names) and all(x.strip()==x and x for x in names),'ambiguous header')
    groups=defaultdict(list)
    for i,r in enumerate(rows[1:],2):
        need(len(r)==len(names) and r[0].strip()==r[0] and r[0] and r[0][0] not in '=@+-','malformed record '+str(i))
        groups[r[0]].append((i,r))
    need(2<=len(groups)<=6,'check group count and readability')
    return names,groups

def lines(path):
    with fitz.open(path) as doc:
        for page in doc:
            n=0
            for block in page.get_text('dict',flags=0,sort=True)['blocks']:
                for line in block.get('lines',[]):
                    spans=line['spans']
                    text=''.join(t['text'] for t in spans).strip()
                    if not text:continue
                    n+=1
                    yield dict(page=page.number+1,line=n,quote=text,box=[round(x,3) for x in line['bbox']],size=round(max(t['size'] for t in spans),2))

def sections(report):
    seq=[];omitted=[];head=None
    keys={'research question':'question','methods':'methods','limitations':'limitations'}
    for row in lines(report):
        t=row['quote']
        hit=re.fullmatch(r'Table\s+(\d+)[.:]\s*(.+?)\s*\(([^()]+)\)',t,re.I)
        role=keys.get(t.casefold())
        if role or hit:
            head=dict(kind=role or 'table',head=row,body=[])
            if hit:head.update(label='Table '+hit[1],name=hit[2],scale=hit[3])
            seq.append(head)
        elif row['size']<=11 and (row['box'][3]<80 or row['box'][1]>700):
            omitted.append(row)
        else:
            if head is None:
                raise SourceReview(
                    'unclassified source text: inspect the original outline before creating slides',
                    source=report.name, first_unclassified=row, required=[
                        'locate the question, methods, table definitions and limitations',
                        'verify group definitions and denominators directly from the data'],
                    disposition='No slides produced. The paper has not been interpreted.')
            head['body'].append(row)
    kinds=[s['kind'] for s in seq]
    need(len(seq)>=4 and kinds==['question','methods']+['table']*(len(seq)-3)+['limitations'],'inspect headings or document order')
    need(len({int(s['label'].split()[1]) for s in seq[2:-1]})==len(seq)-3,'ambiguous table number')
    return seq,omitted

def align(s,names,groups):
    parts=s['body']
    if s['kind']!='table':
        need(2<=len(parts)<=5,'review section length')
        s.update(title=parts[0]['quote'],display=[x['quote'] for x in parts[1:]])
        return
    need(s['name'] in names[1:],'cannot tie column to '+s['label'])
    col=names.index(s['name'])
    need(len(parts)==len(groups)+2 and parts[0]['quote'].split()==['Group','Count','Mean'],'unsupported table header or row count')
    points=[];seen=set()
    for row in parts[1:-1]:
        fields=row['quote'].rsplit(None,2)
        need(len(fields)==3,'ambiguous printed data row')
        key,n,val=fields
        need(key in groups and key not in seen,'group not unique')
        seen.add(key)
        observed=groups[key]
        numbers=[]
        for i,r in observed:
            need(re.fullmatch(r'[+]?(?:[0-9]+(?:[.][0-9]*)?|[.][0-9]+)(?:[eE][-+]?[0-9]{1,3})?',r[col]), 'invalid reading')
            num=Decimal(r[col])
            need(num.is_finite() and num>=0 and num.adjusted()<12,'unsupported measurement')
            numbers.append(num)
        # Round the exact mean only once. Decimal division under a finite
        # context can cross a half-cent boundary before quantization.
        scaled=sum(map(Fraction,numbers))*100/len(numbers)
        hundredths=(2*scaled.numerator+scaled.denominator)//(2*scaled.denominator)
        mu=Decimal(hundredths)/100
        if str(len(numbers)) != n or format(mu,'.2f') != val:
            raise SourceReview(
                f"{s['label']}, {key}, PDF page {row['page']}, line {row['line']}: count or mean differs from raw records",
                table=s['label'],group=key,metric=s['name'],unit=s['scale'],
                printed=dict(count=n,mean=val,location=row),
                records=[i for i,r in observed],column=col+1,
                computed=dict(count=len(numbers),mean=format(mu,'.2f'),
                              method="unweighted arithmetic mean with final round-half-up to two decimals"),
                disposition="Verify source and scope. Do not silently correct the slide.")
        points.append(dict(group=key,count=len(numbers),mean=val,column=col+1,records=[i for i,r in observed],pdf=row))
    values=[Decimal(x['mean']) for x in points]
    need(values.count(max(values))==1 and max(values)>0,'largest rounded mean tied')
    winner=points[values.index(max(values))]['group']
    statement=parts[-1]['quote']
    need(statement==winner+' has the largest displayed mean.',s['label']+' conclusion is unsupported or contradicts the readings')
    s.update(title=s['name']+'   /   '+statement,points=points,display=[s['head']['quote']]+[f"{x['group']}    {x['mean']}    (n = {x['count']})" for x in points])

def summary_table(slide,slot,section):
    # Keep the actual table cells, rather than imitating columns with spaces.
    from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
    from pptx.enum.dml import MSO_THEME_COLOR as Color
    w,h=slot.width,slot.height
    data=[['Group','Count','Mean']]+[[x['group'],str(x['count']),x['mean']] for x in section['points']]
    need(w>=Pt(265) and h>Pt(55+35*len(data)),'table area needs review')
    left,top=slot.left,slot.top
    # Set the full transform. Assigning just height zeros the inherited width.
    slot.left,slot.top,slot.width,slot.height=left,top,w,Pt(51)
    need(slot.width==w and slot.left==left,'caption lost original width or position')
    put(slot,section['head']['quote'],18)
    frame=slide.shapes.add_table(len(data),3,left,top+Pt(56),w,Pt(35*len(data)))
    grid=frame.table
    grid.first_row=True;grid.horz_banding=False
    for i,f in enumerate((.45,.245,.305)):grid.columns[i].width=int(w*f)
    for i,row in enumerate(data):
        for j,txt in enumerate(row):
            cell=grid.cell(i,j);cell.text=txt;cell.vertical_anchor=MSO_ANCHOR.MIDDLE
            cell.margin_left=cell.margin_right=Pt(6)
            cell.fill.solid();cell.fill.fore_color.theme_color=Color.ACCENT_1 if not i else Color.LIGHT_1
            para=cell.text_frame.paragraphs[0]
            para.alignment=PP_ALIGN.RIGHT if j else PP_ALIGN.LEFT
            r=para.runs[0];r.font.size=Pt(15 if w<Pt(320) else 17)
            r.font.bold=not i
            r.font.color.theme_color=Color.LIGHT_1 if not i else Color.DARK_1
    return data

def preserved(template,output):
    src=Package(template.read_bytes());end=Package(output.read_bytes())
    for key in src.files:
        if key.startswith(('ppt/slideMasters/','ppt/slideLayouts/','ppt/theme/')) and key.endswith('.xml'):
            need(key in end.files and ET.tostring(src.xml(key),method='c14n')==ET.tostring(end.xml(key),method='c14n'),'changed template '+key)

def make(I,wd):
    def source(name):
        f=(I/name).resolve();need(f.is_file() and I in f.parents and not Path(name).is_absolute(),'invalid material path')
        return f
    z=parse(source('case.json'));w=parse(source('artifacts/slide-workorder.json'));m=parse(source('material.json'))
    for r in z.get('input_files',[]):
        file=source(r['path'])
        need(r.get('sha256',digest(file))==digest(file) and r.get('bytes',file.stat().st_size)==file.stat().st_size,'changed material')
    need(w['mode']=='create' and w['language']=='English' and bool(w['audience']),'requires an English creation order and audience')
    task=source('task.md').read_text(encoding='utf-8-sig').strip()
    need(task.startswith(w['instruction'].strip()) and
         re.search(r'\bhalf-up(?: rounding)? to (?:two|2) decimals?\b',task,re.I) and
         not re.search(r'\b(?:half-even|truncate|do not (?:apply|use|round)|cancel\w*|permission revoked)\b',task,re.I),
         'confirm task, work order and rounding rule')
    handoff=Path('/app/work/analysis-plan.json')
    derived=None
    if handoff.is_file():
        from annual import series
        need(not handoff.is_symlink(),'review planning file')
        seq,derived=series(handoff,source(m['data']),source(m['primary']),task,m,w,lines)
        skipped=[]
    else:
        seq,skipped=sections(source(m['primary']))
    n=w['count'];times=w['durations'];layouts=w['layouts']
    pace=w.get('max_words_per_minute')
    need(pace is None or (type(pace) is int and pace>0),'ambiguous speaking limit')
    caps=re.findall(r'\b(\d+) (?:words per minute|wpm)\b',task,re.I)
    need(all(int(c)==pace for c in caps),'verify speaker limits')
    units=m.get('units')
    for t in seq[2:-1]:
        if units is not None:
            need(isinstance(units,dict) and units.get(t['label'] if derived else t['name'])==t['scale'],t['label']+' unit differs from data dictionary')
        else:
            need(t['scale']=='source scale','check missing unit dictionary')
    need(len(set(s['name'] for s in seq[2:-1]))==len(seq)-3,'repeated metric needs a condition key')
    for item in skipped:
        repeated=sum(x['quote']==item['quote'] for x in skipped)>1
        if not repeated and not re.fullmatch(r'[A-Z ]+/\s*\d+',item['quote']):
            raise ValueError('verify isolated small print at p. '+str(item['page']))
    need(type(n) is int and n==len(seq)==len(times)==len(layouts),'count differs from verified source sections')
    need(all(type(x) is int and x>0 for x in times) and sum(times)<=w['seconds'],'time budget exceeded')
    template=source(w['template']);p=Presentation(template)
    if len(p.slides):
        need(w.get('replace_template_demo') is True,'no authorization to remove sample slides')
        for node in list(p.slides._sldIdLst):
            p.part.drop_rel(node.rId);p.slides._sldIdLst.remove(node)
    if derived:
        names=['Period']
    else:
        names,groups=records(source(m['data']))
    for s,l in zip(seq,layouts):
        need(l and sum(t.name==l for t in p.slide_layouts)==1,'missing or ambiguous layout '+str(l))
        if derived:continue
        try:
            align(s,names,groups)
        except SourceReview as exc:
            exc.evidence.update(source=m['primary'],data=m['data'],
                                source_sha256=digest(source(m['primary'])),
                                data_sha256=digest(source(m['data'])))
            raise
    mapping=[];plans=[];charts={};tables={}
    for i,(s,layout,sec) in enumerate(zip(seq,layouts,times),1):
        two=s['kind']=='table'
        slide,slots=choose(p,two,layout)
        put(slide.shapes.title,s['title'],25 if len(s['title'])>42 else 29,True)
        if two:
            tables[i]=summary_table(slide,slots[-1],s)
            s['display']=tables[i]
        else:
            put(slots[-1],'\n'.join(s['display']),23)
        if derived:
            sources=[m['primary']+' p. 1 (data description)','task.md (analysis instructions)',m['data']+' (annual records)']
            citation=m['primary']+' p. 1   /   '+m['data']
            if s['kind']=='limitations' and 'contrast' in derived:
                sources.extend(f"{m['data']} column {j}, records "+','.join(map(str,pt['records']))
                    for j in derived['contrast']['columns'] for pt in seq[2]['points'])
                sources.append('analysis.json (contrast of unrounded group means)')
        else:
            refs=[s['head']]+s['body'];pg=list(dict.fromkeys(q['page'] for q in refs))
            sources=[f"{m['primary']} p. {q['page']} line {q['line']}" for q in refs]
            citation='   /   '.join(f"{m['primary']} p. {idx}" for idx in pg)
        if two:
            data=[[names[0],s['name']]]+[[x['group'],x['mean']] for x in s['points']]
            chart(slide,slots[0],dict(table=data,axis='Mean ('+s['scale']+')'))
            g=next(x.chart for x in slide.shapes if x.has_chart)
            g.has_legend=False;g.value_axis.minimum_scale=0
            g.value_axis.maximum_scale=s['maximum'] if derived else float(max(Decimal(x['mean']) for x in s['points']))*1.35
            g.value_axis.has_major_gridlines=False
            g.value_axis.tick_labels.number_format='0.00'
            g.plots[0].data_labels.number_format='0.00'
            charts[i]=data
            if derived:
                sources.extend(f"{m['data']} column {pt['column']}, records "+','.join(map(str,pt['records'])) for pt in s['points'])
                citation+='   /   '+s['label']
                speech=s['words']
            else:
                sources.append(f"{m['data']} column {s['points'][0]['column']}, records 2-{1+sum(x['count'] for x in s['points'])}")
                citation+='   /   '+s['label']
                spoken=' '.join(f"{x['group']} averaged {x['mean']} across {x['count']} samples." for x in s['points'])
                speech=s['head']['quote']+'. '+spoken+' '+s['body'][-1]['quote']
        else:
            speech=s['words'] if derived else ' '.join(q['quote'] if q['quote'].endswith(('.','?','!')) else q['quote']+'.' for q in s['body'])
        words=len(speech.split())
        if pace is not None:
            need(words*60<=sec*pace,f'page {i}: {words} spoken words exceed {sec}s at {pace} wpm')
        need(place(p,slide,citation) is not None,f'page {i} has no clear citation position')
        notes=speech+'\n'+citation
        slide.notes_slide.notes_text_frame.text=notes
        mapping.append(dict(page=i,claim=s['title'],sources=sources,seconds=sec,notes=notes,changes=[dict(action='create',layout=layout,role=s['kind'])],uncertainty='Descriptive summary only. Check the original sampling scope.'))
        plans.append(dict(page=i,section=s,layout=layout,seconds=sec,citation=citation,spoken_words=words,wpm=words*60/sec))
    ppt=wd/'presentation.pptx';p.save(ppt)
    preserved(template,ppt)
    proof=wd/'proof';full=deck.review(ppt,proof)
    check=Presentation(ppt);need(len(check.slides)==n,'page count')
    with fitz.open(proof/'presentation.pdf') as doc:
        for i,slide in enumerate(check.slides,1):
            footer=read_footer(doc[i-1],slide)
            need(not footer.get('problem'),f"page {i} citation: {footer.get('problem')}")
            if i in tables:
                t,=[x.table for x in slide.shapes if x.has_table]
                need(tables[i]==[[c.text for c in r.cells] for r in t.rows],'table content changed')
    for i,(s,r,meta) in enumerate(zip(check.slides,full['slides'],mapping,strict=True),1):
        need(s.slide_layout.name==layouts[i-1] and s.notes_slide.notes_text_frame.text==meta['notes'],'note or layout mismatch')
        need(not r['review'] and not r['edge_words'],f"page {i} needs visual review: {r['review']!r}")
        need(compact(w['brand']) in compact(r['pdf_text']),'template mark missing')
        if i in charts:
            g,=[x.chart for x in s.shapes if x.has_chart];verify_chart(g,charts[i])
    shutil.copyfile(proof/'presentation.pdf',wd/'presentation.pdf')
    if derived:
        save(wd/'analysis.json',derived)
    save(wd/'evidence.json',dict(plan=plans,excluded_margins=skipped,source_hashes={k:digest(source(k)) for k in (m['primary'],m['data'],w['template'])},audience=w['audience'],credit=m.get('credit'),total_seconds=sum(times)))
    save(wd/'result.json',dict(case_id=z['case_id'],status='complete',editable_source='presentation.pptx',export_artifact='presentation.pdf',content_map=mapping,exceptions=[],compliance_checks=dict(native_charts=len(charts),slide_count=n,seconds=sum(times),layout_chain_unchanged=True,raw_mean_check=True,rendered=True)))
def main():
    I=Path('/input');out=Path('/app/output')
    need(not list(out.iterdir()),'fresh output directory required')
    with tempfile.TemporaryDirectory(dir='/app/work') as tmp:
        wd=Path(tmp)
        try:make(I,wd)
        except Exception as e:
            save(out/'result.json',dict(case_id=parse(I/'case.json')['case_id'],status='partial',editable_source='',export_artifact='',content_map=[],compliance_checks=dict(delivery=False),exceptions=[str(e)]))
            raise
        shutil.copytree(wd,out,dirs_exist_ok=True)
if __name__=='__main__':main()
