"""Infer a bounded instrument correction. Explicit manifests still use patch.py."""
import re
from scope import record_restrictions,require_identity
from signed import signed_record, legacy_order
from decimal import Decimal
from openpyxl.utils import get_column_letter,range_boundaries
from bindings import need,cells,unpack_chart

def single(seq,why):
    items=list(seq)
    need(len(items)==1,why)
    return items[0]

def check_edit_scope(order, page, request):
    """Automatic, atomic chart correction only. Other wording requires review."""
    need(order.get('allow_notes') is True and order.get('protect_notes', False) is False,
         'require explicit permission for speaker notes')
    line = order['instruction'].strip()
    first, _, rest = request.strip().partition('\n')
    need(first.strip() == line, 'review conflicting instructions')
    # An affirmative list must cover each operation, with a single page binding.
    match = re.fullmatch(
        r'(?:please\s+)?(?:update|correct|amend|revise|edit|change)\s+(.+?)\s+'
        r'(?:only\s+)?on\s+(?:the\s+)?slide\s+([1-9]\d*)(?:\s+only)?[.]?',
        line.casefold())
    need(match and int(match[2]) == page, 'review authorization and slide scope')
    fields = [re.sub(r'^the\s+', '', v.strip()) for v in
              re.split(r',\s*(?:and\s+)?|\s+and\s+', match[1])]
    alias = {'speaker notes':'notes','embedded workbook':'workbook',
             'embedded source':'workbook','figure caption':'caption'}
    need(len(fields) == 6 and {alias.get(v,v) for v in fields} ==
         {'title','table','chart','caption','workbook','notes'},
         'require unqualified authorization for every linked change')


def correction(src,order,path,article_axis=None,request=None,material=None):
    legacy = order['mode']=='mixed' or order['instruction'].casefold().startswith('apply the single signed erratum ')
    if legacy:
        log = legacy_order(src,order,request,material)
        fact, source_row = signed_record(path,None,dict(order,mode='single'))
        need(log is None or log == fact['log'],'material and correction IDs disagree')
    else:
        fact, source_row = signed_record(path, request, order)
    require_identity(fact,order,material)
    name,cond,old,new,unit=[fact[k] for k in ('series','setting','old','new','unit')]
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
    if not legacy:
        check_edit_scope(order,page,request or '')
        record_restrictions(request.strip().partition('\n')[2],fact['log'])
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
            for m in re.finditer(r'(?<![\w.,/+−-])'+re.escape(old)+r'(?!\d|[.,]\d)\s*'+re.escape(unit)+r'(?=$|[\s\[\],;:!?]|\.(?!\d))',para.text):
                if not legacy and role in ('notes','caption'):
                    from point_review import archived
                    if archived(request,para.text,m,fact):
                        continue
                pre=re.split(r'(?<!\d)\.\s+|(?<=\w)\.\s+(?=[A-Z])|[;。；\n]',para.text[:m.start()])[-1]
                if not token(pre,name):continue
                need(not re.search(r'\b(?:limit|reference|target|threshold|not|never|predicted|expected|below|above|less|more|ratio|versus)\b|[/<>≤≥±≈]\s*$',pre,re.I),
                     'ambiguous number or reference in '+role)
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
                if not legacy:
                    # Bind the citation to this reading, not a linked but different fact.
                    citation = re.match(r'\s*[.,;:]?\s*\[([^\[\]\r\n]+)\]', para.text[m.end():])
                    need(citation and citation[1] == fact['log'],
                         'source reference missing or conflicting in '+role)
                elif '[' in para.text[m.end():].lstrip(' .,;:')[:1]:
                    need(para.text[m.end():].lstrip(' .,;:').startswith('['+fact['log']+']'),
                         'inconsistent instrument record citation')
                if re.match(r'\s*[.,;:]?\s*\[',para.text[m.end():]):
                    cite = re.match(r'\s*[.,;:]?\s*\[([^\[\]\r\n]+)\]',para.text[m.end():])
                    need(cite and cite[1]==fact['log'] and not re.match(r'[\s.,;:]*\[',para.text[m.end()+cite.end():]),
                         'ambiguous adjacent reference')
                allowed.append(dict(paragraph=ix,start=m.start()))
        if role in ('title','notes'):need(len(allowed)==1,'missing or ambiguous '+role)
        for row in allowed:
            if shape is None:add(kind='notes',**row)
            else:add(kind='text',shape=shape,role=role,**row)
        return len(allowed)
    title=slide.shapes.title
    locate(title.text_frame,'title',title.shape_id)
    need(sum(locate(x.text_frame,'caption',x.shape_id) for x in slide.shapes if x.has_text_frame and x.shape_id!=title.shape_id)==1,'missing or ambiguous caption')
    locate(slide.notes_slide.notes_text_frame,'notes')
    anchors=order.get('authorized_shapes')
    tab=single((x for x in slide.shapes if x.has_table),'table ambiguous')
    grid=cells(tab)
    def exact_unit(text):
        clean=text.strip()
        return (unit==clean or
            re.fullmatch(r'[^()（）/]*[(（]\s*'+re.escape(unit)+r'\s*[)）]',clean))
    need(len(grid[0])==2 and token(grid[0][0],cond) and not any(
         token(grid[0][0],other) for other in conditions if other!=cond)
         and not re.search(r'[/|,;]',grid[0][0]) and exact_unit(grid[0][1]),
         'table condition or units')
    ri=single((j for j,v in enumerate(grid[1:],1) if v[0]==name),'table series')
    need(grid[ri][1]==old,'wrong table value')
    add(kind='cell',shape=tab.shape_id,cell=[ri,1],paragraph=0)
    axis=chart.value_axis
    need(axis.has_title and exact_unit(axis.axis_title.text_frame.text),'axis unit')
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
    if not legacy:
        from point_review import context,table_source
        table_source(chart,grid,fact,data)
        context(src, changes, fact, data, request)
    return changes,source_row
