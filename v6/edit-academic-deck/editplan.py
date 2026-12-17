"""Infer a bounded instrument correction. Explicit manifests still use patch.py."""
import csv,re
from decimal import Decimal
from openpyxl.utils import get_column_letter,range_boundaries
from bindings import need,cells,unpack_chart

def single(seq,why):
    items=list(seq)
    need(len(items)==1,why)
    return items[0]

def correction(src,order,path,article_axis=None):
    with path.open(encoding='utf-8-sig',newline='') as f:
        fact=single(csv.DictReader(f),'one signed correction required')
    name,cond,old,new,unit=[fact[k] for k in ('series','setting','old','new','unit')]
    need(fact['authority']=='signed correction' and all((name,cond,unit,fact['log'])),'unsigned or empty record')
    need(all(re.fullmatch(r'-?\d+(?:\.\d+)?',s) for s in (old,new)) and Decimal(old)!=Decimal(new),'invalid numeric change')
    scope=order.get('edit_pages')
    frozen=order.get('frozen',[])
    task=order.get('instruction','').casefold()
    if scope is None:
        # Only infer the simple "only on the second slide" form.
        m=re.search(r'only on (?:the )?(?:(first|second|third|fourth|fifth) slide|slide (\d+))\b',task)
        need(m,'specify authorized edit_pages')
        scope=[int(m[2]) if m[2] else 'first second third fourth fifth'.split().index(m[1])+1]
    page=single(scope,'one in-scope page per correction')
    need(type(page) is int and 1<=page<=len(src.slides) and page not in frozen,'invalid scope or frozen page')
    need(all(x in task for x in ('title','table','chart','caption','notes')) and ('workbook' in task or 'embedded source' in task),'check authorized object types')
    slide=src.slides[page-1]
    need(slide.has_notes_slide and slide.shapes.title is not None,'missing notes or title')
    graph=single((x for x in slide.shapes if x.has_chart),'chart ambiguous')
    chart=graph.chart
    data=unpack_chart(chart.part)
    conditions={str(value) for group in data for value in group['cat']['values']}
    need(cond in conditions and all(x.strip() for x in conditions),'missing category')
    if article_axis is not None:
        units=re.findall(r'[(（]([^()（）]+)[)）]',article_axis)
        need(units==[unit],'paper and correction units disagree')
    other=[s.name for x in slide.shapes if x.has_chart for s in x.chart.series if s.name!=name]
    token=lambda text,v:bool(re.search(r'(?<![\w-])'+re.escape(v)+r'(?![\w-])',text,re.I))
    changes=[]
    def add(**extra):
        changes.append(dict(page=page,before=old,after=new,fact=fact['log'],**extra))
    def locate(frame,role,shape=None):
        allowed=[]
        for ix,para in enumerate(frame.paragraphs):
            for m in re.finditer(r'(?<![\d.+−-])'+re.escape(old)+r'(?!\d|[.,]\d)\s*'+re.escape(unit)+r'\b',para.text):
                pre=re.split(r'(?<!\d)\.\s+|(?<=\w)\.\s+(?=[A-Z])|[;。；\n]',para.text[:m.start()])[-1]
                if not token(pre,name):continue
                need(not any(token(pre,x) for x in other),'multiple channels within one clause')
                tail=re.split(r'(?<!\d)\.\s+|(?<=\w)\.\s+(?=[A-Z])|[;。；\n]',para.text[m.end():],maxsplit=1)[0]
                clause=pre+' '+tail
                def names_condition(label):
                    return re.search(r"(?<!\w)"+re.escape(label)+r"(?!\w)",clause,re.I)
                if role=='notes' and not names_condition(cond):
                    # Ellipsis is safe only for a plain reading with no modifiers.
                    need(re.fullmatch(re.escape(name)+r'\s+measured',pre.strip(),re.I)
                         and not tail.strip(' \t.'),'qualify the notes with the intended condition')
                need(not any(names_condition(c) for c in conditions if c!=cond),
                     'conflicting category in '+role)
                if role!='notes' and not token(pre,cond):continue
                if role=='caption' and not re.search(r'\bfig(?:ure)?\b|图',para.text,re.I):continue
                allowed.append(dict(paragraph=ix,start=m.start()))
        if role in ('title','notes'):need(len(allowed)==1,'missing or ambiguous '+role)
        for row in allowed:
            if shape is None:add(kind='notes',**row)
            else:add(kind='text',shape=shape,**row)
        return len(allowed)
    title=slide.shapes.title
    locate(title.text_frame,'title',title.shape_id)
    need(sum(locate(x.text_frame,'caption',x.shape_id) for x in slide.shapes if x.has_text_frame and x.shape_id!=title.shape_id)==1,'missing or ambiguous caption')
    locate(slide.notes_slide.notes_text_frame,'notes')
    anchors=order.get('authorized_shapes')
    tab=single((x for x in slide.shapes if x.has_table),'table ambiguous')
    grid=cells(tab)
    need(token(grid[0][0],cond) and len(grid[0])==2 and re.search(r'(?<!\w)'+re.escape(unit)+r'(?!\w)',grid[0][1]),'table condition or units')
    ri=single((j for j,v in enumerate(grid[1:],1) if v[0]==name),'table series')
    need(grid[ri][1]==old,'wrong table value')
    add(kind='cell',shape=tab.shape_id,cell=[ri,1],paragraph=0)
    axis=chart.value_axis
    need(axis.has_title and re.search(r'(?<!\w)'+re.escape(unit)+r'(?!\w)',axis.axis_title.text_frame.text),'axis unit')
    need(not chart._chartSpace.xpath('.//c:dLbl/c:tx|.//c:trendline|.//c:errBars|.//*[local-name()="datalabelsRange"]'),'custom labels, fits or errors')
    si=single((j for j,v in enumerate(data) if v['tx']['values']==[name]),'chart series')
    series=data[si]
    pi=single((j for j,v in enumerate(series['cat']['values']) if v==cond),'chart category')
    need(Decimal(str(series['val']['values'][pi]))==Decimal(old),'unexpected chart value')
    need((axis.minimum_scale is None or float(new)>=axis.minimum_scale) and (axis.maximum_scale is None or float(new)<=axis.maximum_scale),'new point outside fixed axis')
    sheet,span=series['val']['range'].rsplit('!',1)
    x,y,X,Y=range_boundaries(span)
    addr=get_column_letter(x+(pi if x!=X else 0))+str(y+(pi if y!=Y else 0))
    add(kind='chart',shape=graph.shape_id,series=si,point=pi,sheet=sheet.strip("'").replace("''","'"),cell=addr)
    if anchors is not None:
        need({c['shape'] for c in changes if 'shape' in c}<=set(anchors),'unauthorized shape')
    need(not set(order.get('protected_shapes',[])).intersection(c.get('shape') for c in changes),'protected object')
    return changes
