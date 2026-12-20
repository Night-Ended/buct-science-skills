"""Verify a chart/table observation against a register PDF and a keyed release CSV."""
import csv
import re
import fitz
from permission import require_roles,locate_page,page_scope
from openpyxl.utils import get_column_letter, range_boundaries
from bindings import cells, need, unpack_chart
from editplan import single
from opc import number


class Conflict(ValueError):
    def __init__(self, evidence, problem):
        self.evidence=evidence
        super().__init__(problem)


def has(text, label):
    # Latin labels must not match substrings. Han names may be adjacent.
    key=re.escape(label)
    if re.match(r'[a-zA-Z0-9]',label):
        key=r'(?<![a-zA-Z0-9_-])'+key
    if re.search(r'[a-zA-Z0-9]$',label):
        key+=r'(?![a-zA-Z0-9_-])'
    return bool(re.search(key,text,re.I))


def compact(text):
    return re.sub(r'\s+','',text.replace('（','(').replace('）',')'))


def unique(text, keys, role):
    need(len(keys)==len(set(k.casefold() for k in keys)),'duplicate '+role)
    return single((k for k in keys if has(text,k)),'ambiguous '+role)


def read_log(file):
    required=set('receipt release run metric series category unit before after'.split())
    rows=[]
    with file.open(encoding='utf-8-sig',newline='') as stream:
        csvdata=csv.reader(stream,strict=True)
        fields=next(csvdata,[])
        need(len(fields)==len(required) and set(fields)==required,'review amendment columns')
        for line,values in enumerate(csvdata,2):
            need(csvdata.line_num==line and len(values)==len(fields) and
                 all(s and s==s.strip() for s in values),f'bad amendment row {line}')
            row=dict(zip(fields,values),row=line)
            for k in ['before','after']:
                need(re.fullmatch(r'-?[0-9]+(?:[.][0-9]+)?',row[k]) and
                     number(row[k])==number(float(row[k])), f'unsafe number at row {line}')
            rows.append(row)
    need(rows and len(rows)==len({r['receipt'].casefold() for r in rows}),'missing or duplicate receipts')
    return rows


def authorize(src, order, task, register, log):
    need(task.strip()==order['instruction'].strip() and order['allow_notes'] is True and
         order.get('protect_notes',False) is False, 'confirm complete task and note permissions')
    page=single(order['edit_pages'],'require one authorized page')
    need(set(order['frozen'])==set(range(1,len(src.slides)+1))-{page},'check frozen pages')
    need('authorized_shapes' in order and 'source_sha256' in order and
         register.name in task and log.name in task,'confirm source references and allowed shapes')
    slide_text=re.sub(re.escape(register.name)+r'\s*(?:第\s*\d+\s*页|p[.]?\s*\d+)', '', task,flags=re.I)
    page_ids=re.findall(r'\bslide\s*#?\s*([1-9]\d*)\b|第\s*([1-9]\d*)\s*页',slide_text,re.I)
    need(page_ids and {int(a or b) for a,b in page_ids}=={page},'check referenced slide')
    need(not re.search(r'\b(?:disregard|ignore|reject\w*|hold\s+(?:this|the)|suspend\w*|provisional|invalidate\w*|cancel\w*|revoke\w*|withdraw\w*|pending|except|unless|freeze|prohibit\w*|denied|supersede\w*)\b|撤回|暂停|取消|除外|待批|禁止|不许|不准|暂缓|作废|失效|以此为准|忽略',task,re.I),
         'review exceptions to authorization')
    page_scope(task,page)
    require_roles(task)
    need(not re.search(r"\b(?:do not|don't|never)\s+(?:make|change|update|edit|alter|revise|correct|apply)\b(?![^.\n]{0,24}\b(?:axis|axes|scale|layout|styles|formula|non-target|other)\b)|(?:不再|不应|勿|不可|不得|不要)(?:修改|更正|改动|处理)(?:该|本|此)",task,re.I),
         'additional limits require review')
    return page


def receipt_scope(rows,release,receipts,roster=None):
    """Only accept a single issued ledger section, with one clear release heading."""
    need(not re.search(r'\b(?:withdraw\w*|retract\w*|revok\w*|void\w*|supersed\w*|pending|expired|cancel\w*|invalid\w*|unapproved|draft|not\s+(?:yet\s+)?(?:approved|issued|signed|authorized|confirmed|valid|accepted)|no approval|rejected|provisional|unissued|unauthorized|unsigned|unconfirmed|tentative|unverified|on hold)\b|草稿|草案|待签发|待签|未批准|未核准|未生效|未通过|未发布|待确认|待批|尚未|暂定|未签|未授权|撤销|撤回|作废|未签发|待审|取消|失效|废止',
                       ' '.join(rows),re.I),'register has withdrawal or ambiguous status')
    indexes=[i for i,t in enumerate(rows) if has(t,release)]
    start=single(indexes,'release missing or ambiguous in register')
    heading=rows[start]
    need(re.search(r'[/：:]\s*'+re.escape(release)+r'\s*$',heading) and
         re.search(r'(?:\bsigned\b|release|register|amendment|revision|slips?|issued|correction|签发|订正|校订|校正|复核|更正|修订|勘误|版本|登记)',heading,re.I),
         'require one explicit release header')
    for receipt in receipts:
        line=single((i for i,t in enumerate(rows) if has(t,receipt)),
                    'unregistered or duplicate receipt '+receipt)
        need(line>start and len(re.findall(r'(?<![\w-])'+re.escape(receipt)+r'(?![\w-])',rows[line]))==1,
             'receipt not uniquely in requested release')
        # The short register format has one roster below the release heading.
        # Another release/approval line cannot be interpreted as its continuation.
        for entry in rows[start+1:line+1]:
            # An approval suffix after the receipt itself is not another
            # release. Another numbered heading still needs manual inspection.
            need(has(entry,receipt) or not re.search(r'[/：:]\s*[A-Z][A-Z_-]*\d+\s*$',entry,re.I),
                 'an intervening release heading needs review')
            scan=re.sub(r'(?<![\w-])'+re.escape(receipt)+r'(?![\w-])',' ',entry)
            need(not re.search(r'(?:release|revision|approved|issued|签发版本|批准|版次)\s*[:/：]?\s*[A-Z_-]*\d|\b[A-Z]+-?\d+\s+(?:approved|issued|rejected)\b',scan,re.I),
                 'multiple releases or inconsistent receipt attribution')
        original=rows[line]
        pattern=''.join(r'\d+' if i%2 else re.escape(v)
                        for i,v in enumerate(re.split(r'(\d+)',release)))
        codes=re.findall(r'(?<![A-Za-z0-9_-])'+pattern+r'(?![A-Za-z0-9_-])',
                         ' '.join(rows[start+1:line+1]),re.I)
        need(not codes,'other version in receipt section')
        record=original.rsplit('/',1)[-1].strip()
        need(has(record,receipt),'receipt not in issued roster')
        active=r'(?:approved|signed|issued|已签发|已批准)'
        record=re.sub(r'\s+(?:(?:status|状态)\s*[:：=]\s*)?[(（]?'+active+r'[)）]?$','',record,flags=re.I)
        family=''.join(r'\d+' if i%2 else re.escape(v)
                       for i,v in enumerate(re.split(r'(\d+)',receipt)))
        for code in re.split(r'[\s,，、]+',record):
            need(code in roster if roster is not None else re.fullmatch(family,code),
                 'unknown receipt status or attribution')

        if re.search(r'(?i)\b(?:status|condition)\s*[:=]|状态[：:]',original):
            need(re.fullmatch(r'(?:approved|issued|signed|已签发|已批准)',
                              re.split(r'(?i)\b(?:status|condition)\s*[:=]|状态[：:]',original)[-1].strip(),re.I),
                 'unrecognized receipt status')
    return start+1


def contextual_reference(fragment,run,rows,register,page,receipt):
    ids={v['run'] for v in rows}|{v['receipt'] for v in rows}
    need(not any(has(fragment,k) for k in ids if k not in {run,receipt}),
         'different explicit run or receipt in the linked reading')
    for expected in (run,receipt):
        pieces=re.split(r'(\d+)',expected)
        if len(pieces)>1:
            family=''.join(r'\d+' if i%2 else re.escape(v) for i,v in enumerate(pieces))
            unknown=re.findall(r'(?<![A-Za-z0-9_-])'+family+r'(?![A-Za-z0-9_-])',fragment,re.I)
            need(all(v==expected for v in unknown),'uncatalogued or conflicting run or receipt')
    for kind,code in re.findall(r'(run|batch|receipt|批次|批号|回执|登记号)\s*[:：#]?\s*([A-Za-z_-]*\d[A-Za-z0-9_-]*)',fragment,re.I):
        need(code==(receipt if kind.lower() in ('receipt','回执','登记号') else run),
             'explicit reference disagrees with record')
    for label in re.findall(r'\[([^\]]+)\]',fragment):
        need(label in (receipt,run) or re.fullmatch(re.escape(register.name)+r'\s+p[.]?\s*'+str(page),label),
             'unverified bracketed reference')
    links=re.findall(r'([\w.-]+[.]pdf)(?:\s+p[.]?\s*(\d+))?',fragment,re.I)
    need(all(name==register.name and p==str(page) for name,p in links),
         'unverified adjacent register citation')


def bind_register(path, task, headings, block, run, axis, release, receipts, sources, roster):
    with fitz.open(path) as pdf:
        p=locate_page(task,path.name)
        need(p<=len(pdf),'register page outside document')
        rows=[x.strip() for x in pdf[p-1].get_text().splitlines() if x.strip()]
    header=single((i for i,t in enumerate(rows) if has(t,run) and compact(axis) in compact(t)),
                  'require one register section for this run and measure')
    flattened=[v for row in [headings,*block] for v in row]
    # Use the complete matrix, including labels and units, not just a nearby number.
    actual=rows[header+1:header+1+len(flattened)]
    need(list(map(compact,flattened))==list(map(compact,actual)),'table and register matrix disagree')
    release_line=receipt_scope(rows,release,receipts,roster)
    sources.append(f'{path.name} p. {p} line {release_line} release {release}')
    sources.append(f'{path.name} p. {p} lines {header+1}-{header+1+len(flattened)} ({run}, {axis})')
    return p,header


def plan(src,w,task,register,log):
    page=single(w['edit_pages'],'require one authorized page')
    need(type(page) is int and 1<=page<=len(src.slides),'invalid requested page')
    # Resolve source data read-only even when speaker notes are locked.
    # No amendment is staged until all permissions have been verified.
    slide=src.slides[page-1]
    need(slide.has_notes_slide and slide.shapes.title is not None,'missing slide title or speaker notes')
    graph=single((ob for ob in slide.shapes if ob.has_chart),'ambiguous graph')
    table=single((ob for ob in slide.shapes if ob.has_table),'ambiguous native table')
    chart=graph.chart
    need(chart.value_axis.has_title and chart.plots[0].has_data_labels,'native labels and scale required')
    need(not chart._chartSpace.xpath('.//c:dLbl/c:tx|.//c:trendline|.//c:errBars|.//*[local-name()="datalabelsRange"]'),
         'manual handling required for static labels or fits')
    axis=chart.value_axis.axis_title.text_frame.text
    title=re.fullmatch(r'\s*([^()（）]+?)\s*[(（]([^()（）]+)[)）]\s*',axis)
    need(title,'axis must identify measure and unit')
    metric,unit=title[1],title[2]
    data=unpack_chart(chart.part)
    series=[r['tx']['values'][0] for r in data]
    cats=list(map(str,data[0]['cat']['values']))
    rows=read_log(log)
    category=unique(task,cats,'category')
    group=unique(task,series,'series')
    # Never treat adjacent releases as ordered or infer one by row position.
    release=unique(task,sorted(set(r['release'] for r in rows)),'release')
    identifiers=set(re.findall(r'(?<![a-z0-9_-])release\s*(?:[:=]\s*)?([A-Za-z0-9_-]*\d[A-Za-z0-9_-]*)',task,re.I))
    need(not identifiers or identifiers=={release},'conflicting requested release')
    names=sorted(set(r['metric'] for r in rows))
    if metric not in names:
        # A descriptive axis may qualify a shorter measure name. Require
        # support for exactly one such name in both request and printed axis.
        metric=single((v for v in names if has(task,v) and has(metric,v)),
                      'ambiguous measurement label on axis or in task')
    need(not any(v!=metric and has(task,v) for v in names),'conflicting measurement')
    need(not any(r['unit']!=unit and has(task,r['unit']) for r in rows),'conflicting unit')
    run=unique(task,sorted(set(r['run'] for r in rows)),'measurement run')
    for field,value in {'release':release,'run':run,'metric':metric,'unit':unit,'series':group,'category':category}.items():
        need(w.get(field,value)==value,'conflicting work order field: '+field)
    source=single((ob.text for ob in slide.shapes if ob.has_text_frame and
                   has(ob.text,run) and compact(axis) in compact(ob.text) and register.name in ob.text),
                  'bind requested run to a slide source')
    grid=cells(table)
    need(len(grid)==len(cats)+1 and len(grid[0])==len(series)+1,'table dimensions')
    for j,r in enumerate(data,1):
        need(list(map(str,r['cat']['values']))==cats and
             compact(grid[0][j])==compact(series[j-1]+'('+unit+')'),'series or unit conflict')
        for i,c in enumerate(cats,1):
            need(grid[i][0]==c and number(grid[i][j])==number(r['val']['values'][i-1]),
                 f'grid vs embedded series at row {i+1}, column {j+1}')
    need(all(str(r[k]).strip()==str(r[k]) for r in rows for k in r),'invalid record labels')
    sources=[source]
    key=dict(release=release,run=run,metric=metric,series=group,category=category,unit=unit)
    matched=[r for r in rows if all(r[field]==val for field,val in key.items())]
    p,head=bind_register(register,task,grid[0],grid[1:],run,axis,release,
                         [x['receipt'] for x in matched],sources,{r['receipt'] for r in rows})
    need(re.search(re.escape(register.name)+r'\s*p[.]?\s*'+str(p)+r'\b',source,re.I),'slide register page differs')
    j=series.index(group);i=cats.index(category)
    old=grid[i+1][j+1]
    source_line=head+2+(i+1)*len(grid[0])+j+1
    sources.append(f'{register.name} p. {p} line {source_line}: {old} {unit}')
    for row in matched:
        sources.append(f"{log.name} row {row['row']} {row['receipt']}: {row['before']} -> {row['after']} {unit}")
    evidence=dict(page=page,key=key,sources=sources,register_value=old,rows=matched,
                  changes=[],uncertainty='No choice between equally ranked or inconsistent readings.')
    if len(matched)!=1:
        raise Conflict(evidence,'Expected one matching amendment, found '+str(len(matched))+'. '+' | '.join(sources))
    row=matched[0]
    if number(row['before'])!=number(old):
        raise Conflict(evidence,'Original reading mismatch between CSV and register, slide, workbook and chart. '+' | '.join(sources))
    new=row['after']
    need(number(new)!=number(old),'unchanged amendment')
    try:
        authorize(src,w,task,register,log)
    except (ValueError,KeyError) as exc:
        evidence['uncertainty']='Permission insufficient for a consistent update.'
        evidence['objects']={'chart':graph.shape_id,'table':table.shape_id,
                             'title':slide.shapes.title.shape_id,'speaker_notes':True}
        evidence['notes_original']=slide.notes_slide.notes_text_frame.text
        raise Conflict(evidence,f'Page {page}, chart {graph.shape_id}: authorization conflict. '
                       f'Cannot synchronize the original {old} {unit} and proposed {new} {unit} '
                       f'across chart, title, table, caption and speaker notes. {exc}. '+' | '.join(sources)) from exc
    a=chart.value_axis
    need((a.minimum_scale is None or float(new)>=a.minimum_scale) and
         (a.maximum_scale is None or float(new)<=a.maximum_scale),'point outside original scale')
    addr=data[j]['val']['range']
    tab,span=addr.rsplit('!',1)
    left,top,right,bottom=range_boundaries(span)
    pos=get_column_letter(left+(i if left!=right else 0))+str(top+(i if top!=bottom else 0))
    changes=[]
    def add(**entry):
        changes.append(dict(page=page,before=old,after=new,fact=row['receipt'],**entry))
    add(kind='chart',shape=graph.shape_id,series=j,point=i,sheet=tab.strip("'").replace("''","'"),cell=pos)
    add(kind='cell',shape=table.shape_id,paragraph=0,cell=[i+1,j+1])
    figure=single(set(re.findall(r'(?:\bfig(?:ure)?[.]?|图)\s*([1-9]\d*)',task,re.I)), 'identify one figure')
    cap=single((ob for ob in slide.shapes if ob.has_text_frame and ob.shape_id in w['authorized_shapes'] and
                re.search(r'(?:\bfig(?:ure)?[.]?|图)\s*'+figure+r'(?!\d)',ob.text,re.I)),'identify one figure caption')
    def locate(frame):
        contextual_reference(frame.text,run,rows,register,p,row['receipt'])
        found=[]
        for ix,para in enumerate(frame.paragraphs):
            for m in re.finditer(r'(?<![\w.,/+−-])'+re.escape(old)+r'(?!\d|[.,]\d)\s*'+re.escape(unit)+r'(?=$|[\s。,，;；:]|\.(?!\d))',para.text):
                sep=r'(?<!\d)[.](?=\s|$)|[,;，；。\n]'
                fragment=re.split(sep,para.text[:m.start()])[-1]+' '+re.split(sep,para.text[m.end():])[0]
                if not (has(fragment,category) and has(fragment,group)):continue
                need(unique(fragment,series,'reading series')==group and unique(fragment,cats,'reading category')==category,
                     'conflicting measurement in a clause')
                need(not re.search(r'\b(?:no|not|limit|reference|predicted|never|target|control)\b|对照|未测|不是|预测|限值|旧批',fragment,re.I),
                     'review reading context')
                found.append(dict(paragraph=ix,start=m.start()))
        return single(found,'require one exact reading in '+str(frame.text[:110]))
    for ob in (slide.shapes.title,cap):
        add(kind='text',role='title' if ob.shape_id==slide.shapes.title.shape_id else 'caption',shape=ob.shape_id,**locate(ob.text_frame))
    add(kind='notes',**locate(slide.notes_slide.notes_text_frame))
    sources.append(f'{tab}!{pos} / {row["receipt"]} / {group} / {category}')
    return changes,sources
