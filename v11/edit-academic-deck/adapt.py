"""Adapt verified short research briefs, using a reviewed translation memory.
The template, manuscript, raw table and starting slides are independent inputs.
Treat the notes as replaceable only when the job explicitly says so.
"""
from decimal import Decimal
from pathlib import Path
import re, shutil, fitz
from pptx import Presentation
from pptx.enum.chart import XL_CHART_TYPE
from bindings import need, cells
from contract import parse, digest
from creation_intake import local, files, Review
from research import put, choose, chart, verify_chart, compact
from briefing import records, sections, align, summary_table, preserved, save
from citations import place, inspect
import deck, chart_cue, adapt_checks, adapt_fonts

def scope(task,w):
    """Affirmative, bounded vocabulary. Unparsed clauses need review."""
    need(w['instruction'].strip()==task.strip(),'the task does not match the approved order')
    from adapt_intake import require_task
    require_task(task)
    required=set('mode count seconds durations layouts brand template starting language audience instruction source_sha256 allow_notes replace_template_demo max_chars_per_minute'.split())
    need(required<=set(w) and not set(w)-required-{'order'},'check unsupported or missing directives '+str(sorted(set(w)^required)))
    n=w['count']
    need(w['allow_notes'] is True and type(w['replace_template_demo']) is bool and w['language'] in ('zh-CN','中文','Chinese') and
         w['audience'] in ('课题组','组会','课题组组会') and compact(w['brand']),'check audience, language, notes or branding')
    order=w.get('order',list(range(1,n+1)))
    need(order==list(range(1,n+1)) and all(type(x)is int for x in order),'order must follow the source')
    times=w['durations']
    need(isinstance(times,list) and len(times)==n==len(w['layouts']) and type(w['seconds'])is int and
         all(type(x)is int and x>0 for x in times) and sum(times)<=w['seconds'],'review page durations')
    need(type(w['max_chars_per_minute'])is int and w['max_chars_per_minute']>0,'missing speech rate bound')

def content(grid):
    return [[p['group'],str(p['count']),p['mean']]for p in grid['points']]

def data(s,header,label):
    return [[header,label]]+[[p['group'],p['mean']]for p in s['points']]

def one(items,name):
    need(len(items)==1,'expected one '+name)
    return items[0]

def native(slide,rows,axis,table):
    table_obj=one([o for o in slide.shapes if o.has_table],'editable table')
    need(cells(table_obj)==table,'native table differs from verified rows')
    g=one([o.chart for o in slide.shapes if o.has_chart],'native chart')
    need(g.chart_type==XL_CHART_TYPE.COLUMN_CLUSTERED and g.value_axis.has_title and
         g.value_axis.axis_title.text_frame.text==axis,'wrong chart type, unit or scale')
    adapt_checks.native_scale(g,rows)
    return verify_chart(g,rows)

def check_original(slide,s,header,citation):
    result=s['kind']=='table'
    need(slide._element.get('show','1')in ('true','1') and len(slide.shapes)==(5 if result else 3),
         'inspect hidden slide, annotations or unclassified elements')
    title=slide.shapes.title
    need(title is not None and compact(title.text)==compact(s['title']),'original claim conflicts with report')
    private=[x for x in slide.shapes if x.has_text_frame and x.shape_id!=title.shape_id]
    need(len(private)==2 and all(not x._element.xpath(".//p:cNvPr[@hidden='1' or @hidden='true']") for x in slide.shapes),
         'unclassified or hidden text')
    need(sum(x.text==citation for x in private)==1,'missing original citation or table label')
    body=s['head']['quote']if result else '\n'.join(s['display'])
    need(one([x.text for x in private if x.text!=citation],'body')==body,'original text or caption differs')
    if result:
        native(slide,data(s,header,s['name']),'Mean ('+s['scale']+')',[['Group','Count','Mean']]+content(s))
    return dict(title=title.text,layout=slide.slide_layout.name,objects=[o.shape_id for o in slide.shapes],
                citation=citation,notes_sha256=adapt_checks.notes_digest(slide))

def translate(s,terms):
    keys=[s['name']] if s['kind']=='table' else [x['quote']for x in s['body']]
    for key in keys:
        value=terms.get(key)
        if s["kind"]=="table" and isinstance(value,str):adapt_checks.metric_name(value)
        need(isinstance(value,str) and value.strip()==value and re.search('[一-龥]',value)and
             not re.search(r'[\x00-\x1f]',value) and re.findall(r'\d+',key)==re.findall(r'\d+',value),
             'missing translation, control or changed digits for '+key)
    return {key:terms[key] for key in keys}

def localized(s,terms,cap):
    if s['kind']!='table':
        first,*body=terms.values()
        speech=''.join(x if x.endswith(('。','？','！')) else x+'。' for x in terms.values())
        return first,'\n'.join(body),speech
    pts=sorted(s['points'],key=lambda x:Decimal(x['mean']),reverse=True)
    metric=terms[s['name']]
    unit='原标度' if s['scale']=='source scale' else s['scale']
    number='表 '+s['label'].split()[-1]
    claim=pts[0]['group']+' 组的'+metric+'均值最高'
    caption=number+'  '+metric+'（'+unit+'）'
    def reading(p):
        return p['group']+' 组 '+p['mean']+'（'+str(p['count'])+' 条）'
    # Report all groups. If needed, share the unit and shorten the link
    # words. Never change an interval, drop precision or count a row twice.
    intro=number+'比较'+metric+'均值，'+('沿用原标度' if unit=='原标度' else '单位为 '+unit)+'。'
    contrast=reading(pts[0])+'，均值最高。'+reading(pts[-1])+'，均值最低。'
    rest='，'.join(map(reading,pts[1:-1]))
    speech=intro+contrast+(('另外，'+rest+'。')if rest else '')
    if len(compact(speech))>cap:
        speech=caption+'。最高为 '+reading(pts[0])+'，最低为 '+reading(pts[-1])+'。'
        if rest:speech+=rest+'。'
    return claim,caption,speech

def assemble(root,out):
    def src(name):return root/local(root,name)
    c=parse(src('case.json'));m=parse(src('material.json'));w=parse(src('artifacts/slide-workorder.json'))
    task=src('task.md').read_text(encoding='utf-8-sig')
    scope(task,w)
    need(set(m)<=set('primary data units credit translations'.split()),'check extra sources or restrictions')
    required=[m['primary'],m['data'],m['translations'],w['starting'],w['template']]
    refs=[local(root,k)for k in required]
    need(len(set(refs))==len(required),'source roles overlap')
    m=dict(m,primary=refs[0],data=refs[1],translations=refs[2])
    w=dict(w,starting=refs[3],template=refs[4])
    required=refs
    manifest=files(root,c)
    need(not manifest or set(refs)<=set(manifest),'material absent from declared files')
    source=src(w['starting']);target=src(w['template'])
    need(digest(source)==w['source_sha256'],'stale starting slide deck')
    terms=parse(src(m['translations']))
    need(isinstance(terms,dict),'expected a reviewed translation glossary')
    need(isinstance(m.get('units',{}),dict),'invalid unit dictionary')
    seq,skipped=sections(src(m['primary']))
    pages={row['page']for part in seq for row in [part['head'],*part['body']]}
    adapt_checks.margins(skipped,pages)
    names,groups=records(src(m['data']))
    base=Presentation(source);p=Presentation(target)
    need(len(base.slides)==w['count']==len(seq),'source page count mismatch')
    need(len(p.slide_masters)==1,'multiple template masters need explicit binding')
    if len(p.slides):
        need(w['replace_template_demo'] is True,'not authorized to remove demo slides')
        for node in list(p.slides._sldIdLst):
            p.part.drop_rel(node.rId);p.slides._sldIdLst.remove(node)
    face=adapt_fonts.fonts(target)
    mapping=[];plans=[];metrics=set();labels=set()
    for i,(s,slide,layout,sec) in enumerate(zip(seq,base.slides,w['layouts'],w['durations'],strict=True),1):
        try:
            align(s,names,groups)
            both=s['kind']=='table'
            keys=translate(s,terms)
            if both:
                scale=m.get('units',{}).get(s['name'],'source scale')
                need(scale==s['scale'],'unit differs from dictionary')
                need(s['name']not in metrics and compact(keys[s['name']])not in labels,'repeated measurement or ambiguous translation')
                metrics.add(s['name']);labels.add(compact(keys[s['name']]))
            loc=[s['head']]+s['body']
            citation='   /   '.join(f"{m['primary']} p. {pg}" for pg in dict.fromkeys(q['page']for q in loc))
            if both:citation+='   /   '+s['label']
            before=check_original(slide,s,names[0],citation)
            title,body,speech=localized(s,keys,sec*w['max_chars_per_minute']//60)
            count=len(compact(speech))
            need(count*60<=sec*w['max_chars_per_minute'],f'need more time for {count} characters')
            need(layout and sum(x.name==layout for x in p.slide_layouts)==1,'target layout not unique')
            new,slots=choose(p,both,layout)
            put(new.shapes.title,title,28,True)
            current=dict(title=title,body=body,layout=layout)
            if both:
                grid=summary_table(new,slots[-1],dict(points=s['points'],head=dict(quote=body)))
                table=one([x.table for x in new.shapes if x.has_table],'table')
                grid[0]=['组别','记录数','均值']
                for j,value in enumerate(grid[0]):table.cell(0,j).text_frame.paragraphs[0].runs[0].text=value
                axis='均值（'+('原标度' if s['scale']=='source scale'else s['scale'])+'）'
                rows=data(s,names[0],keys[s['name']])
                chart(new,slots[0],dict(table=rows,axis=axis))
                g=one([x.chart for x in new.shapes if x.has_chart],'chart')
                g.has_legend=False;g.value_axis.minimum_scale=0
                g.value_axis.maximum_scale=max(float(q['mean'])for q in s['points'])*1.35
                g.value_axis.has_major_gridlines=False
                g.value_axis.tick_labels.number_format='0.00'
                g.plots[0].data_labels.number_format='0.00'
                current.update(axis=axis,rows=rows,grid=grid)
            else:put(slots[0],body,23)
            need(place(p,new,citation)is not None,'no room for the citation')
            refs_page=[f"{w['starting']} slide {i}",m['translations']]+[f"{m['primary']} p. {q['page']} line {q['line']}"for q in loc]
            if both:refs_page.append(f"{m['data']} column {s['points'][0]['column']}, records 2-{sum(x['count'] for x in s['points'])+1}")
            notes=speech+'\n'+citation
            new.notes_slide.notes_text_frame.text=notes
            adapt_fonts.use_language(new)
            plans.append(dict(page=i,section=s,translation=keys,before=before,after=current,spoken_chars=count,seconds=sec,citation=citation))
            caveat='仅比较显示均值，条数指原始记录数。' if both else (body if s['kind']=='limitations'else '适用范围以原文和末页局限为准。')
            mapping.append(dict(page=i,claim=title,sources=refs_page,seconds=sec,notes=notes,uncertainty=caveat+(' 当前环境缺少模板所列中文字体，详情见字体记录。'if face['unavailable']else ''),
                                changes=[dict(action='adapt',role=s['kind'],original=before['title'],layout=layout,reason='按组会要求改用审定译文和目标模板，重写讲稿。')]))
        except Exception as exc:
            raise Review(f'page {i}: {exc}') from exc
    ppt=out/'presentation.pptx';p.save(ppt)
    preserved(target,ppt)
    proof=out/'proof';audit=deck.review(ppt,proof);end=Presentation(ppt)
    with fitz.open(proof/'presentation.pdf')as doc:
        for i,(page,slide,plan,row,answer) in enumerate(zip(doc,end.slides,plans,audit['slides'],mapping,strict=True),1):
            now=plan['after']
            ink=[sp for b in page.get_text('dict',flags=0)['blocks'] for line in b.get('lines',[]) for sp in line['spans']if re.search('[一-龥]',sp['text'])]
            need(ink and all(fitz.Rect(x['bbox']) in page.rect for x in ink),f'page {i}: inspect Chinese glyph boundaries')
            plan['rendered_chinese_fonts']=sorted(set(x['font'] for x in ink))
            need(slide.slide_layout.name==now['layout'] and slide.notes_slide.notes_text_frame.text==answer['notes'] and
                 slide.shapes.title.text==answer['claim'],f'page {i}: layout, notes or claim mismatch')
            need(not row['review'] and not row['edge_words']and compact(w['brand'])in compact(row['pdf_text']),
                 f"page {i}: inspect brand, bounds and text {row['review']}")
            need(not inspect(page,slide).get('problem'),f'page {i}: citation unreadable')
            need('�' not in row['pdf_text'] and not re.search(r'[\x00-\x08]',row['pdf_text']),f'page {i}: unreadable glyphs')
            if 'rows' in now:
                frame=one([x for x in slide.shapes if x.has_chart],'chart')
                r=fitz.Rect(*(v/12700 for v in (frame.left,frame.top,frame.left+frame.width,frame.top+frame.height)))
                need(compact(now['axis'])in compact(page.get_text(clip=r+(-2,-2,2,2))),f'page {i}: missing axis or scale')
                plan['bindings']=native(slide,now['rows'],now['axis'],now['grid'])
                plan['bars']=chart_cue.inspect(page,slide,plan['section'],dict(from_left=[1,2],groups=[q[0]for q in now['grid'][1:3]]))
    shutil.copyfile(proof/'presentation.pdf',out/'presentation.pdf')
    save(out/'evidence.json',dict(plan=plans,font_review=face,excluded_margins=skipped,credit=m.get('credit'),audience=w['audience'],
         total_seconds=sum(w['durations']),source_hashes={k:digest(src(k)) for k in required+['task.md','artifacts/slide-workorder.json','material.json']},
         recovery='Use the untouched starting file with the recorded digest. Rebuild into a new directory.'))
    save(out/'result.json',dict(case_id=c['case_id'],status='complete',editable_source='presentation.pptx',
         export_artifact='presentation.pdf',content_map=mapping,exceptions=[],compliance_checks=dict(native_charts=len(metrics),
         slide_count=len(seq),seconds=sum(w['durations']),layout_chain_unchanged=True,verified_input_table=True,rendered=True)))

def make(src,out):
    try:assemble(src,out)
    except Review:raise
    except (KeyError,ValueError,TypeError,chart_cue.CueMismatch) as e:raise Review('review adaptation: '+str(e)) from e
