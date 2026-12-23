"""Cross-check a signed single-point edit in native context and in exported columns."""
import re
from decimal import Decimal
from bindings import need

def protected(request):
    return set(re.findall(r'(?i)\bkeep (?:the )?reference channel and ([\w-]+(?: [\w-]+)?) intact\b',request))

def archived(request,text,match,fact):
    # Only skip a self-contained sentence with a different, explicitly protected ID.
    suffix=re.match(r'\.?\s*\[([^\[\]]+)\](?=$|\s)',text[match.end():])
    if not suffix or suffix[1]==fact['log'] or suffix[1] not in protected(request):
        return False
    prior=text[:match.start()]
    clause=re.split(r'\]\s+|[;\n]',prior)[-1]
    return (re.fullmatch(re.escape(fact['series'])+r' at '+re.escape(fact['setting'])+
                         r' measured\s+',clause.strip(' \n')+' ') is not None and
            not text[match.end()+suffix.end():].strip().startswith('['))

def context(src,changes,fact,series,request):
    """A second reading can survive a correct patch. Only examine it, never edit it."""
    name,cond,log,unit=[fact[k]for k in ('series','setting','log','unit')]
    def token(t,v):
        return re.search(r'(?<![\w-])'+re.escape(v)+r'(?![\w-])',t,re.I)
    labels={s['tx']['values'][0] for s in series}
    conditions={c for s in series for c in s['cat']['values']}
    key=changes[0]['page']
    anchors={(e['page'],e.get('shape'),e['paragraph']):e for e in changes if e['kind'] in ('text','notes')}
    linked=re.compile(r'\[\s*'+re.escape(log)+r'\s*\]',re.I)
    compare=re.compile(r'\b(?:tied?|ties|same|equal\w*|match\w*|lead\w*|rank\w*|lowest|highest|largest|smallest|greater|more|less|higher|lower|above|below|difference|exceed\w*|increase\w*|decline\w*|maximum|minimum|identical|equivalent|differ\w*|unchanged|indistinguishable)\b|[<>=≈≤≥]',re.I)
    def refs_in(t):
        return re.findall(r'\[([^\[\]]+)\]',t)
    def examine(page,sid,ix,text):
        loc=f'page {page} '+('speaker notes' if sid is None else f'object {sid}')
        e=anchors.get((page,sid,ix))
        if e is not None:
            i=e['start']
            end=i+len(e['before'])
            tail=re.match(r'\s*'+re.escape(unit)+r'\s*[.,;:]?\s*\['+re.escape(log)+r'\]',text[end:])
            need(tail and text[i:end]==e['before'],loc+' has an unbound replacement')
            prefix=text[:i]
            # Require a direct observation, not an error bar or a different
            # statistic referring to the same condition. A figure number is metadata.
            clause=re.split(r'\]\s+|[;\n]|(?<=\.)(?<!\bfig\.)(?<!\bfigure\.)\s+',prefix,flags=re.I)[-1]
            lead=re.sub(r'^(?:fig(?:ure)?\.?\s*\d+[.:]?\s*)','',clause.strip(),flags=re.I)
            who_name=re.escape(name)
            where_cond=re.escape(cond)
            direct=(r'(?:'+who_name+r'\s+at\s+'+where_cond+
                    r'|at\s+'+where_cond+r',\s+'+who_name+r')'+
                    r'(?:\s+(?:measured|was|is|recorded|reads)|\s*[:=])')
            need(re.fullmatch(direct,lead,re.I),loc+' needs a direct, unqualified reading')
            after=text[end+tail.end():]
            # A parenthesis, uncertainty or sign can still modify the replaced fact.
            extension=after.lstrip()
            extension=re.sub(r'^\((?:verified|confirmed|checked|validated)\)\.\s*','',extension,flags=re.I)
            if extension and extension[0] not in '.;':
                need(any(re.match(re.escape(q)+r'\b',extension,re.I) for q in labels-{name}),
                     loc+' check wording attached to the corrected reading')
                first=re.split(r'\s*\[|[;\n]|(?<=\.)\s+',extension)[0]
                need(not compare.search(first),loc+' verify comparison with another series')
            text=prefix[:-len(clause)]+';'+extension
        # Resolve the citation within its own assertion. Never drop a paragraph
        # merely because it also cites an independently protected record.
        for piece in re.split(r';|(?<=\])[ \t]+(?=[^\[(])',text):
            piece=piece.strip()
            if not piece:continue
            refs=refs_in(piece)
            cited=bool(linked.search(piece))
            if not cited and page!=key:continue
            raw=re.sub(r'\[[^\[\]]*\]','',piece)
            who={v for v in labels if token(raw,v)}
            where={v for v in conditions if token(raw,v)}
            question=loc+' may retain a second reading or dependent claim for '+log
            if not cited and len(refs)==1 and refs[0] in protected(request) and (
                    piece.endswith('['+refs[0]+']') or
                    re.fullmatch(r'[^\d\[\]\n]*\['+re.escape(refs[0])+r'\]\s*\n[^\n\[\]]+',piece)):
                continue
            if cited and len(refs)!=1:
                need(False,question)
            value=re.search(r'\d\s*'+re.escape(unit)+r'(?!\w)',raw)
            comparative=compare.search(raw)
            if comparative and page==key and (e is not None or re.search(
                    r'\b(?:both|two|channels?|readings?|series|pair|groups?|values?)\b',raw,re.I)):
                need(False,question)
            if (who and name not in who or where and cond not in where) and not comparative:
                continue
            if cited or name in who and (cond in where or not where) or (page==key and cond in where and comparative):
                need(not (comparative or value or (name in who and re.search(r'\d',raw))),question)
    def scan(seq,num):
        for obj in seq:
            if hasattr(obj,'shapes'):scan(obj.shapes,num)
            if obj.has_text_frame:
                for j,q in enumerate(obj.text_frame.paragraphs):
                    examine(num,obj.shape_id,j,q.text)
            if obj.has_table:
                for row in obj.table.rows:
                    text=' '.join(c.text for c in row.cells)
                    if linked.search(text):examine(num,obj.shape_id,-1,text)
    for i,s in enumerate(src.slides,1):
        scan(s.shapes,i)
        if s.has_notes_slide and s.notes_slide.notes_text_frame is not None:
            for j,q in enumerate(s.notes_slide.notes_text_frame.paragraphs):
                examine(i,None,j,q.text)

def table_source(chart,grid,fact,series):
    """Validate exactly the category shown, including the reference series."""
    unit=fact['unit']
    cond=fact['setting']
    record=fact['log']
    need(grid[0][0].strip() in (cond,cond+' ['+record+']'),
         'confirm table condition and source ID')
    def field(text):
        if text.strip()==unit:return ''
        m=re.fullmatch(r'([^()[\]（）]+?)\s*[(（]\s*'+re.escape(unit)+r'\s*[)）]',text.strip())
        need(m,'cannot verify table or axis quantity')
        return ' '.join(m[1].casefold().split())
    measure=field(chart.value_axis.axis_title.text_frame.text)
    heading=field(grid[0][1])
    need(not re.search(r'\b(?:s[.]?d|se|sem|stdev|std|stderr|confidence|ci|cv|mean|average|median|error|uncertainty|range|limit|difference|change|delta|variance|ratio|deviation|residual|normaliz\w*|offset|relative|percent\w*|sum|predicted|standard|target|reference|adjusted|forecast|model|expected)\b|[±δ∆σ%/]|均值|标准差|误差|方差|同比|增量|预测|比率',measure),
         'verify value-axis quantity against the signed observation')
    need(heading in ('','value','reading','measurement',measure),'table and axis must describe the same reading')
    values={}
    for row in series:
        title=row['tx']['values'][0]
        cats=row['cat']['values']
        need(title not in values and cats.count(cond)==1,'duplicate title or ambiguous chart category')
        values[title]=Decimal(str(row['val']['values'][cats.index(cond)]))
    seen=set()
    for row in grid[1:]:
        need(len(row)==2 and row[0] in values and row[0] not in seen,'unknown or duplicated row in data table')
        need(re.fullmatch(r'-?\d+(?:\.\d+)?',row[1]) and Decimal(row[1])==values[row[0]],
             'reference row conflicts with chart: '+row[0])
        seen.add(row[0])

def series_colour(series,slide,chart):
    # Only accept a solid sRGB colour or an unmodified, master-bound accent.
    from pptx.opc.constants import RELATIONSHIP_TYPE as RT
    from pptx.oxml.ns import qn
    from lxml import etree
    fills=series.xpath('./c:spPr/a:solidFill')
    reason='verify the original series colour, theme and any local override'
    need(len(fills)==1 and len(fills[0])==1,reason)
    colour=fills[0][0]
    if colour.tag==qn('a:schemeClr'):
        accent=colour.get('val','')
        need(len(colour)==0 and re.fullmatch(r'accent[1-6]',accent),reason)
        layout=slide.slide_layout
        master=layout.slide_master
        for part in (slide.part,layout.part,master.part,chart.part):
            need(not any(r.reltype.endswith('/themeOverride') for r in part.rels.values()),reason)
        for elem in (slide._element,layout._element,chart._chartSpace):
            need(not elem.xpath('.//a:overrideClrMapping'),reason)
        maps=master._element.xpath('./p:clrMap')
        need(len(maps)==1 and maps[0].get(accent)==accent,reason)
        themes=[r for r in master.part.rels.values() if r.reltype==RT.THEME]
        need(len(themes)==1 and not themes[0].is_external,reason)
        theme=etree.fromstring(themes[0].target_part.blob,
                               etree.XMLParser(resolve_entities=False,no_network=True))
        shades=theme.findall('./'+qn('a:themeElements')+'/'+qn('a:clrScheme')+'/'+qn('a:'+accent))
        need(len(shades)==1 and len(shades[0])==1,reason)
        colour=shades[0][0]
    need(colour.tag==qn('a:srgbClr') and len(colour)==0 and
         re.fullmatch('[0-9A-Fa-f]{6}',colour.get('val','')),reason)
    return list(bytes.fromhex(colour.get('val')))

def chart_model(chart,rows,slide):
    xp=chart._chartSpace.xpath
    need(len(xp('.//c:plotArea/c:barChart'))==1 and xp('.//c:barChart/c:grouping/@val')==['clustered']
         and xp('.//c:barDir/@val')==['col'],'check ungrouped or non-column chart manually')
    need(not xp('.//c:dispUnits|.//c:logBase|.//c:dPt|.//c:dLbl|.//c:ser/c:dLbls|.//c:scaling/c:orientation[@val="maxMin"]'),
         'check chart display multiplier, inverted axis or local override')
    axis=chart.value_axis
    need(axis.minimum_scale in (0,None),'column baseline must be zero')
    tick=xp('.//c:dLbls/c:showVal/@val')
    need(len(tick)<=1 and (not tick or tick[0] in ('0','1','true','false')),'label visibility is ambiguous')
    show=tick in (['1'],['true'])
    if show:
        need(xp('.//c:dLbls/c:dLblPos/@val') in ([],['outEnd']),'check label position')
    for fmt in xp('.//c:valAx/c:numFmt/@formatCode|.//c:dLbls/c:numFmt/@formatCode'):
        need(re.fullmatch(r'General|0(?:\.[0#]+)?',fmt),'review precision or display format '+fmt)
    cats=rows[0]['cat']['values']
    need(len(set(cats))==len(cats) and all(s['cat']['values']==cats for s in rows),'inconsistent chart categories')
    out=[]
    for s,r in zip(xp('.//c:barChart/c:ser'),rows,strict=True):
        rgb=series_colour(s,slide,chart)
        vals=r['val']['values']
        need(all(x>0 and (axis.maximum_scale is None or x<=axis.maximum_scale) for x in vals),'review hidden or clipped bar')
        out.append(dict(rgb=rgb,name=r['tx']['values'][0],values=vals))
    need(len(set(tuple(s['rgb'])for s in out))==len(out),'indistinguishable series colours')
    return cats,out,show

def rendered(prs,pdf,changes,data):
    import fitz
    change,=[q for q in changes if q['kind']=='chart']
    num=change['page']
    graph,=[x for x in prs.slides[num-1].shapes if x.shape_id==change['shape']]
    cats,series,show=chart_model(graph.chart,data[str(num)+'/'+str(graph.shape_id)],prs.slides[num-1])
    def mid(r):return (r[0]+r[2])/2
    def close(a,b):return len(a)==len(b) and max(abs(x-y)for x,y in zip(a,b))<=3
    with fitz.open(pdf)as doc:
        page=doc[num-1];x,y,w,h=[v/12700 for v in (graph.left,graph.top,graph.width,graph.height)]
        box=fitz.Rect(x,y,x+w,y+h)
        words=page.get_text('words',clip=box)
        dots=page.get_pixmap(matrix=fitz.Matrix(2,2),alpha=False)
        drawings=page.get_drawings()
        # A PDF can contain selectable text that disappears against its
        # background. Confirm contrast in the rendered glyphs themselves.
        letters=[c for b in page.get_text('rawdict',flags=0,clip=box)['blocks']
                 for ln in b.get('lines',[]) for span in ln['spans']
                 for c in span['chars'] if not c['c'].isspace()]
        def luminance(rgb):
            return sum(q*w for q,w in zip(rgb,(0.2126,0.7152,0.0722)))
        def visible(word,where):
            chars=[c for c in letters if word[0]-0.2<=mid(c['bbox'])<=word[2]+0.2
                   and abs(c['bbox'][1]-word[1])<0.7]
            need(''.join(c['c'] for c in chars)==word[4],where+' verify displayed glyphs')
            minimum=1.
            for c in chars:
                l,t,r,b=map(lambda x:round(x*2),c['bbox'])
                need(0<=l<r<=dots.width and 0<=t<b<=dots.height,where+' clipped label')
                levels=sorted(luminance(dots.pixel(a,h))for a in range(l,r)for h in range(t,b))
                background=levels[len(levels)//2]
                fraction=sum(abs(v-background)>=60 for v in levels)/len(levels)
                need(fraction>=0.012 and sum(abs(v-background)>=100 for v in levels)>=2,
                     where+' insufficient contrast in rendered glyph '+c['c'])
                minimum=min(minimum,fraction)
            return round(minimum,4)
        results=[]
        for row in series:
            bars=[d['rect'] for d in drawings if d['fill'] and box.contains(d['rect']) and
                  close([round(t*255)for t in d['fill']],row['rgb']) and d['rect'].width>1]
            # Locate the bottom legend by its text, excluding small legend markers.
            names=[v for v in words if v[4]==row['name']]
            need(len(names)==1,'review missing or ambiguous legend '+row['name'])
            legend=names[0]
            visible(legend,'legend '+row['name'])
            keys=[r for r in bars if -1<=legend[0]-r.x1<=12 and legend[1]<=((r.y0+r.y1)/2)<=legend[3]]
            need(len(keys)==1,'unverified legend and series colour')
            bars=sorted((r for r in bars if r not in keys),key=mid)
            need(len(bars)==len(cats),'some columns are not visible for '+row['name'])
            for j,(label,r,value)in enumerate(zip(cats,bars,row['values'],strict=True)):
                loc=f'page {num}, {row["name"]} / {label}'
                need(all(close(dots.pixel(round(2*mid(r)),round(2*(r.y0+f*r.height))),row['rgb']) for f in (.25,.5,.75)),loc+' is obscured')
                near=[v for v in words if abs(mid(v)-mid(r))<min(4,r.width/3) and -2<=r.y0-v[3]<13]
                ink=None
                if show:
                    need(len(near)==1,loc+' missing or ambiguous label')
                    text=near[0][4]
                    ink=visible(near[0],loc)
                    need(re.fullmatch(r'\d+(?:\.\d+)?',text) and Decimal(text)==Decimal(str(value)),
                         loc+' PDF label '+text+' does not match native value '+str(value))
                else:
                    need(not near,loc+' unexpected text at bar tip')
                background=[dots.pixel(round(2*mid(r)),round(2*r.y0)-i) for i in (3,4,5)]
                need(max(abs(luminance(bg)-luminance(row['rgb']))for bg in background)>45,loc+' poor bar contrast')
                results.append(dict(ink=ink,group=label,series=row['name'],value=value,rect=list(r),
                                    displayed=near[0][4]if near else None,colour=row['rgb']))
        # Numeric tick positions must support the physical height, including the
        # zero origin. Never infer a scale solely from the corrected data point.
        base=results[0]['rect'][3]
        left=min(q['rect'][0]for q in results)
        ticks=[(float(t[4]),(t[1]+t[3])/2)for t in words if t[2]<left and re.fullmatch(r'\d+(?:\.\d+)?',t[4])]
        for t in words:
            if t[2]<left and re.fullmatch(r'\d+(?:\.\d+)?',t[4]):
                visible(t,'axis tick '+t[4])
        ticks.sort()
        need(len(ticks)>=2 and ticks[0][0]==0 and ticks[-1][0]>0 and abs(ticks[0][1]-base)<2,
             'confirm visible zero and numeric tick labels')
        scale=(ticks[0][1]-ticks[-1][1])/ticks[-1][0]
        need(scale>0 and all(abs(y+v*scale-base)<2 for v,y in ticks),'inconsistent display scale')
        for r in results:
            rect=r['rect']
            need(abs(rect[3]-base)<1 and abs(base-rect[1]-r['value']*scale)<1.5,'column height differs from ticks')
        for group in cats:
            bars=[r['rect']for r in results if r['group']==group]
            center=(min(r[0]for r in bars)+max(r[2]for r in bars))/2
            found=[v for v in words if v[4]==group and abs(mid(v)-center)<=3 and base<v[1]<base+34]
            need(len(found)==1,'category position not confirmed: '+group)
            visible(found[0],group)
    return dict(page=num,chart=graph.shape_id,record=change['fact'],sheet=change['sheet'],
                cell=change['cell'],value_labels=show,ticks=ticks,columns=results)
