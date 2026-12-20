"""Extract short structured reports with native text. Keep line and page evidence."""
import fitz,re,csv,math
from decimal import Decimal
from bindings import need,unpack_chart
from pptx.util import Pt
from pptx.enum.shapes import PP_PLACEHOLDER as PH
from pptx.enum.text import MSO_AUTO_SIZE
from pptx.enum.chart import XL_CHART_TYPE,XL_LABEL_POSITION,XL_LEGEND_POSITION
from pptx.chart.data import CategoryChartData
from pptx.enum.dml import MSO_THEME_COLOR
from pptx.oxml.xmlchemy import OxmlElement

def compact(text):return ''.join(text.split())
from conflict import conflicts,notice
import extrema
def article(path,data,allow=False,permission=None):
    with data.open(newline='',encoding='utf-8-sig') as f:
        table=list(csv.reader(f))
    need(3<=len(table)<=8 and 2<=len(table[0])<=4 and all(len(v)==len(table[0]) for v in table),'inspect table dimensions')
    missing=any(val in extrema.MISSING for row in table[1:] for val in row[1:])
    need(not missing or (allow and len(table[0])==2),'missing measurements require explicit partial review')
    need(all(val in extrema.MISSING or math.isfinite(float(val)) for row in table[1:] for val in row[1:]),'nonfinite measurement')
    need(len(set(table[0]))==len(table[0]) and len({r[0] for r in table})==len(table),'ambiguous labels')
    tags={'methods':('methods','method','方法','研究方法'),'results':('results','findings','结果','主要结果'),'limits':('limitations','limitations and scope','局限','局限性','研究局限')}
    sections={k:[] for k in tags};active=None;seen=set();lines=[]
    with fitz.open(path) as doc:
        for page in doc:
            text=page.get_text(sort=True)
            need(text.strip(),'scan or missing text layer')
            for no,row in enumerate(text.splitlines(),1):
                text=' '.join(row.split())
                if not text:continue
                here=dict(file=path.name,page=page.number+1,line=no,quote=text)
                lines.append(here)
                title=re.sub(r'^\d+[.)]?\s*','',text.lower()).rstrip(':：')
                section=next((k for k,v in tags.items() if title in v),None)
                if section:
                    need(section not in seen,'multiple sections with same heading')
                    seen.add(section);active=section;continue
                if re.match(r'^(?:table\s*\d|figure\s*\d|references|appendix|supplement|参考文献|附录|表\s*\d|图\s*\d)',text,re.I):active=None
                if active:sections[active].append(here)
    matched=[]
    for j,row in enumerate(lines):
        m=re.match(r'^((?:Table|表)\s*\d+)[. ：:]\s*(.+)',row['quote'],re.I)
        if not m:continue
        block=lines[j+1:j+1+len(table)]
        if len(block)==len(table) and all(a['quote'].split()==b for a,b in zip(block,table)):
            matched.append(dict(label=m[1],axis=m[2],refs=[row]+block))
    need(len(matched)==1,'CSV must align with a unique printed table including labels and units')
    info=dict(sections=sections,table=table,data=data.name,**matched[0])
    readings,claims=extrema.separate(sections['results'],table) if permission else (sections['results'],[])
    if missing:
        need(claims,'missing reading without ranking evidence')
        info['omit_plot']=True
        for label,value in table[1:]:
            if value in extrema.MISSING:
                need(not any(re.search(r'(?<!\w)'+re.escape(label)+r'(?!\w)',t['quote'],re.I) and re.search(r'\d',t['quote']) for t in readings),
                     'missing table cell conflicts with numerical prose')
    errors=[]
    if allow:
        need(permission and permission[1].get('allow_partial') is True and
             permission[1].get('instruction','').strip()==(permission[0]/'task.md').read_text(encoding='utf-8-sig').strip(),
             'manual authorization required for disclosure')
        from paired import extract
        observations=extract(readings,info,check_results,permission)
        if observations:
            info['readings']=observations
            errors=[q for q in observations if not q['agrees']]
        else:errors=conflicts(readings,table,matched[0],check_results)
    else:
        from conflict import caution
        prose=' '.join(r['quote'] for r in sections['results'])
        need(not caution(prose) and not re.search(
            r'\b(?:withdrawn|retracted|unverified|provisional|revoked|void|invalidated)\b|撤回|作废|未核实',
            prose,re.I),'check negation or disputed statements in Results')
        check_results(readings,table,matched[0]['axis'])
    errors+=extrema.verify(info,claims,allow,permission,errors)
    if errors:info['disputed']=errors
    return info

def check_results(rows,table,axis):
    unit=re.search(r'[(（]([^()（）]+)[)）]',axis)
    need(unit,'table measurement unit required')
    # Numeric statements naming a category and series must agree in reading order.
    for r in rows:
        text=r['quote']
        token=r'(?<![A-Za-z0-9_.,+−/-])[+−-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?![0-9]|[.,][0-9])'
        values=list(re.finditer(token,text))
        need(not re.search(r'\d',re.sub(token,'',text)) and
             not re.search(r'[<>≥≤≈±]|[–—]\s*[.0-9]|[+−/-]\s+(?:[.0-9])|\b(?:less|more|fewer|below|above|approximately|under|over)\s+(?:than\s+)?[.0-9]',text,re.I),
             'ambiguous number, comparison, or separated sign in result')
        numbers=[m.group() for m in values]
        for val in values:
            need(re.match(r'\s*'+re.escape(unit[1])+r'(?=$|[ \t,;:!?。，、；：!?）)]|\.(?:\s|$))',text[val.end():]),
                 'check unit of each reported value')
        if not numbers:continue
        categories=[line for line in table[1:] if re.search(r'(?<!\w)'+re.escape(line[0])+r'(?!\w)',text,re.I)]
        names=sorted((text.index(label),j) for j,label in enumerate(table[0][1:],1) if label in text)
        need(len(categories)==1 and len(numbers)==len(names) and re.search(r'(?<![A-Za-z])'+re.escape(unit[1])+r'(?![A-Za-z])',text),'inspect numeric context in results')
        need(all(Decimal(n.replace('−','-'))==Decimal(categories[0][j]) for n,(_,j) in zip(numbers,names)),'printed statement vs table')
        r['matched_columns']=[j for _,j in names]

def choose(p,two,required=None):
    choices=[]
    for l in p.slide_layouts:
        if required and l.name!=required:continue
        indices=[x.placeholder_format.idx for x in l.placeholders]
        if len(set(indices))!=len(indices):continue
        heads=[x for x in l.placeholders if x.placeholder_format.type==PH.TITLE]
        body=sorted([x for x in l.placeholders if x.placeholder_format.type in (PH.BODY,PH.OBJECT)],key=lambda x:x.left)
        if len(heads)!=1 or len(body)!=(2 if two else 1):continue
        if heads[0].width<p.slide_width*.72 or heads[0].top+heads[0].height>min(b.top for b in body):continue
        if any(x.height<Pt(180) for x in body) or two and body[0].left+body[0].width>body[1].left:continue
        choices.append((sum(x.width*x.height for x in body),l,[x.placeholder_format.idx for x in body]))
    need(choices,'no suitable content layout')
    _,layout,ids=max(choices,key=lambda x:x[0])
    slide=p.slides.add_slide(layout)
    return slide,[slide.placeholders[i] for i in ids]

def put(shape,text,size,heading=False):
    frame=shape.text_frame
    frame.auto_size=MSO_AUTO_SIZE.NONE;frame.word_wrap=True
    frame.text=text
    for para in frame.paragraphs:
        para.font.size=Pt(size)
        if heading:
            para.font.bold=True
            para.font.color.theme_color=MSO_THEME_COLOR.ACCENT_1
        else:para.space_after=Pt(16)
        props=para._p.get_or_add_pPr()
        props.insert(0,OxmlElement('a:buNone'))

def chart(slide,ph,info):
    rows=info['table'];data=CategoryChartData();data.categories=[r[0] for r in rows[1:]]
    for j,label in enumerate(rows[0][1:],1):data.add_series(label,[float(r[j]) for r in rows[1:]])
    frame=slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED,ph.left,ph.top,ph.width,ph.height,data)
    ph._replace_placeholder_with(frame.element)
    g=frame.chart;g.font.size=Pt(14);g.has_legend=True;g.legend.position=XL_LEGEND_POSITION.BOTTOM;g.legend.include_in_layout=False
    g.value_axis.has_title=True;g.value_axis.axis_title.text_frame.text=info['axis']
    plot=g.plots[0];plot.has_data_labels=True;plot.data_labels.position=XL_LABEL_POSITION.OUTSIDE_END;plot.data_labels.font.size=Pt(13)
    return frame.shape_id

def verify_chart(g,rows):
    actual=unpack_chart(g.part)
    need(len(actual)==len(rows[0])-1,'series count')
    for i,ser in enumerate(actual,1):
        need(ser['tx']['values']==[rows[0][i]] and ser['cat']['values']==[r[0] for r in rows[1:]] and ser['val']['values']==[float(r[i]) for r in rows[1:]],'chart vs evidence table mismatch')
    return actual

def add_page(p,kind,info,required=None,guard_footer=False):
    rows=info['sections'][kind]
    need(2<=len(rows)<=5,'inspect section segmentation and content length')
    two=kind=='results'
    slide,boxes=choose(p,two,required)
    headline=min(range(len(rows)),key=lambda i:(bool(re.search(r'\d',rows[i]['quote'])),len(rows[i]['quote']))) if two else 0
    peers=[r for r in info.get('readings',[]) if two and r['paired']]
    if peers:
        paired_line=peers[0]['statement']
        headline=min((i for i,r in enumerate(rows) if r!=paired_line),key=lambda i:len(rows[i]['quote']))
    title=rows[headline]['quote']
    body=[r['quote'] for j,r in enumerate(rows) if j!=headline]
    if peers and not info.get('disputed'):
        # Break only between validated clauses. Keep punctuation and the raw quote in notes.
        line=paired_line['quote']
        body[body.index(line)]=line[:peers[0]['end']+1]+'\n'+line[peers[1]['start']:]
    refs=rows[:];data=[]
    alert=two and info.get('disputed')
    if alert and info.get('rankings'):
        title,body,speech=extrema.disclose(info)
    elif alert:
        title,body,speech=notice(info)
        if info.get('readings'):
            from paired import supplement
            speech=supplement(body,speech,info['readings'],info['data'])
    if two:
        if info.get('omit_plot'):
            readings=[r[0]+'  '+('no reading' if r[1] in extrema.MISSING else r[1]) for r in info['table'][1:]]
            put(boxes[0],'\n'.join([info['axis']]+readings),20)
        else:chart(slide,boxes[0],info)
        refs+=info['refs']
        data=[f"{info['data']} rows 1-{len(info['table'])}"]
        body+=[info['label']+'. '+info['axis']]
        data+=[info['data']+' '+q['cell'] for q in info.get('readings',[])]
    cite=list(dict.fromkeys(f"{r['file']} p. {r['page']}" for r in refs))
    put(slide.shapes.title,title,25 if len(title)>42 else 29,True)
    put(boxes[-1],'\n'.join(body),20 if two else 23)
    if guard_footer:
        from citations import place
        place(p,slide,'   /   '.join(cite))
    else:
        strip=slide.shapes.add_textbox(Pt(34),p.slide_height-Pt(35),p.slide_width-Pt(68),Pt(28))
        put(strip,'   /   '.join(cite),12)
    notes=speech if alert else ' '.join(r['quote'] for r in rows)
    slide.notes_slide.notes_text_frame.text=notes
    return dict(claim=title,sources=[f"{r['file']} p. {r['page']} line {r['line']}" for r in refs]+data,notes=notes,
                changes=[dict(action='create',section=kind,layout=slide.slide_layout.name)],uncertainty='Source text retained. Check section context and interpretation.'),refs
