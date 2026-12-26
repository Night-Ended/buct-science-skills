"""Read a ruled PDF table into an editable slide with a trace for each cell."""
import re
import unicodedata
import fitz
from pptx.enum.dml import MSO_THEME_COLOR as Color
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.util import Pt


def need(ok, message):
    if not ok:
        raise ValueError('table: ' + message)


def text(s):
    return ' '.join(unicodedata.normalize('NFC', s).replace('ﬁ','fi').replace('ﬂ','fl').split())


def assign(case,plan):
    assigned=case.get('table_requirements',[])
    need(isinstance(assigned,list),'expected a list of assignments')
    seen=set()
    for item in assigned:
        pos=item.get('slide')
        need(type(pos) is int and 1<=pos<=len(plan['slides']) and pos not in seen, 'duplicate or invalid slide')
        target=plan['slides'][pos-1]
        expected={k:v for k,v in item.items() if k!='slide'}
        need(target.get('table',expected)==expected, f'slide {pos} disagrees with case')
        target['table']=expected
        seen.add(pos)
    if 'table_requirements' in case:
        need(seen=={i for i,x in enumerate(plan['slides'],1) if 'table' in x}, 'unexpected table')


def boundaries(page):
    sets={}
    for path in page.get_drawings():
        r=path['rect']
        if r.width<65 or r.height>2:
            continue
        pair=(round(r.x0,1),round(r.x1,1))
        rule=(r.y0+r.y1)/2
        sets.setdefault(pair,[]).append(rule)
    for pair,ys in sets.items():
        cuts=[]
        for y in sorted(ys):
            if not cuts or y-cuts[-1]>3:
                cuts.append(y)
        if len(cuts)>=3:
            yield pair,cuts


def align_headers(grid, captions, rule):
    """Rejoin an unambiguous wrapped label before the header rule, never wrapping data."""
    n=len(captions)
    heads=[r for r in grid if all(v['y']<rule for v in r)]
    need(len(heads) in (1,2) and heads==grid[:len(heads)],'check header rows')
    data=grid[len(heads):]
    need(len(data)>=2 and all(len(r)==n and min(v['y']for v in r)>rule for r in data),'inspect incomplete measurement rows')
    for row in heads:
        need(max(v['y']for v in row)-min(v['y']for v in row)<2,'staggered header')
    if len(heads)==1 and captions[0]:
        return grid
    # Data define disjoint column bands, excluding ambiguous or merged labels.
    spans=[(min(r[i]['rect'][0]for r in data),max(r[i]['rect'][2]for r in data))for i in range(n)]
    need(all(a[1]<b[0] for a,b in zip(spans,spans[1:])),'ambiguous data columns')
    buckets=[[] for _ in spans]
    for line in heads:
        used=set()
        for v in line:
            a,_,b,_=v['rect']
            matches=[i for i,(lo,hi) in enumerate(spans)if min(b,hi)-max(a,lo)>0]
            need(len(matches)==1 and matches[0] not in used,'overlapping header or ambiguous band')
            slot=matches[0]
            buckets[slot].append(v)
            used.add(slot)
    combined=[]
    for i,parts in enumerate(buckets):
        if not parts:
            need(i==0 and not captions[0] and len(heads)==1,'only an explicitly blank row label can lack a heading')
            # An empty heading has no glyphs. The rectangle marks the inspected area.
            left,right=spans[0]
            parts=[dict(text='',flat=True,rect=[left,min(x['rect'][1] for x in heads[0]),right,rule-.1])]
        need(len(parts)==1 or parts[0]['rect'][3]<parts[1]['rect'][1]+1,'overprinted header')
        label=' '.join(x['text']for x in parts)
        need(label==captions[i],'label differs from PDF')
        if len(parts)>1:
            need(not re.fullmatch(r'[+−-]?[0-9.,]+%?',parts[-1]['text']),'ambiguous numeric subheading')
        rect=[fun(v['rect'][j]for v in parts)for j,fun in enumerate([min,min,max,max])]
        combined.append(dict(text=label,rect=rect,flat=all(v['flat']for v in parts),parts=parts))
    return [combined]+data


def read_cells(page,spec):
    need(page.rotation==0,'inspect rotated page separately')
    lines=[]
    for number,block in enumerate(page.get_text('dict',flags=0)['blocks']):
        for line in block.get('lines',[]):
            value=text(''.join(x['text'] for x in line['spans']))
            if value:
                box=fitz.Rect(line['bbox'])
                lines.append(dict(block=number,rect=list(box),text=value,x=(box.x0+box.x1)/2,y=(box.y0+box.y1)/2,
                                  flat=tuple(line['dir'])==(1,0) and not any(s['flags']&1 for s in line['spans'])))
    # Reconstruct the spatial extent of each caption before associating it with a grid.
    rules=list(boundaries(page))
    def caption(item):
        stack=[item]
        while True:
            last=stack[-1]
            close=[v for v in lines if 1.7<v['y']-last['y']<=18 and min(item['rect'][2],v['rect'][2])>max(item['rect'][0],v['rect'][0])]
            if not close:break
            extra=min(close,key=lambda v:v['y'])
            if re.match(r'^(?:Table|Fig(?:ure)?\.?)\s*\d',extra['text']):break
            if any(l<item['x']<r and any(last['y']<b<extra['y'] for b in ys) for (l,r),ys in rules):break
            if any(other is not extra and abs(other['y']-extra['y'])<1.7 and
                   item['rect'][0]<other['x']<item['rect'][2] for other in lines):break
            stack.append(extra)
        return dict(item,rects=[v['rect']for v in stack],text=' '.join(v['text']for v in stack),
                    top=item['rect'][1],bottom=stack[-1]['rect'][3])
    captions=[]
    for item in lines:
        m=re.match(r'^Table\s+([A-Za-z]?\d+[a-z]?)[.:](?:\s|$)', item['text'],re.I)
        if m:
            captions.append((m.group(1),caption(item)))
    anchors=[a for n,a in captions if n==str(spec['number'])]
    need(len(anchors)==1,'caption absent or repeated')
    cap=anchors[0]
    header=spec['headers']
    need(isinstance(header,list) and 2<=len(header)<=5 and len(set(header))==len(header)
         and all(isinstance(x,str)and x==text(x)and (x or idx==0) for idx,x in enumerate(header)),'use complete and distinct column labels')
    # Determine grid geometry and assign captions before looking at the requested header or rows.
    header_rule=[]
    grids=[]
    for (left,right),ys in rules:
        def band(lo,hi):
            return [v for v in lines if left<v['x']<right and lo<v['y']<hi]
        chunks=[[ys[0]]]
        for lo,hi in zip(ys,ys[1:]):
            if (any(left<c['x']<right and lo<c['y']<hi for _,c in captions) or
                (hi-lo>3 and not band(lo,hi))):
                chunks.append([hi])
            else:
                chunks[-1].append(hi)
        for cuts in chunks:
            if len(cuts)<3:
                continue
            top,mid,end=cuts[0],cuts[1],cuts[-1]
            rows=[]
            for v in sorted(band(top,end),key=lambda e:(e['y'],e['x'])):
                if not rows or v['y']-rows[-1][0]['y']>1.6:
                    rows.append([])
                rows[-1].append(v)
            if len(rows)>=2:
                header_rule.append(mid)
                grids.append(([left,top,right,end],[sorted(r,key=lambda x:x['x'])for r in rows]))
    def adjacent(c,rect):
        x0,y0,x1,y1=rect
        if not x0<c['x']<x1:return False
        # Typeset captions may touch a double rule. A descender can extend
        # below the first stroke even though the caption body lies above it.
        last=c['rects'][-1]
        allowance=min(1.4,(last[3]-last[1])*.16)
        if -max(.7,allowance)<y0-c['bottom']<=29:edge=y0
        elif -.7<c['top']-y1<=24:edge=y1
        else:return False
        return not any(x0<b['x']<x1 and min(edge,c['y'])<b['y']<max(edge,c['y']) for _,b in captions)
    choices={i:{j for j,(rect,_) in enumerate(grids)if adjacent(c,rect)}for i,(_,c) in enumerate(captions)}
    focus=next(i for i,(_,c)in enumerate(captions) if c is cap)
    # A solitary wide table may have a full header-height blank above it.
    # Only extend beyond the normal gap if the whole corridor is structurally empty.
    if not choices[focus] and len(captions)==len(grids)==len(rules)==1:
        (left,top,right,end),_=grids[0]
        gap=top-cap['bottom']
        paths=page.get_drawings()
        width=right-left
        if (29 < gap <= header_rule[0]-top and width >= .7*page.rect.width
            and len(rules[0][1])==3 and len(paths)==3
            and all(len(path['items'])==1 and path['items'][0][0]=='l' for path in paths)
            and all(left-.5<=r[0]<r[2]<=right+.5 for r in cap['rects'])
            and all(not (line['rect'][1]<top and line['rect'][3]>cap['bottom']
                         and line['rect'][0]<right and line['rect'][2]>left) for line in lines)
            and not page.get_image_info() and not list(page.annots())
            and not any(re.match(r'^(?:fig(?:ure)?[.]?|table)\s*[A-Za-z]?\d',line['text'],re.I)
                        and line['rect'] not in cap['rects'] for line in lines)):
            choices[focus].add(0)
            cap['association']=dict(method='unique clear strip',gap_pt=gap,header_pt=header_rule[0]-top)
    need(choices[focus],'no matching table near caption')
    relevant={focus}
    while True:
        linked=set().union(*(choices[i]for i in relevant))
        nxt={i for i,c in choices.items() if c&linked}
        if relevant==nxt:break
        relevant=nxt
    # In a column of neighbouring tables, missing one caption cannot authorize a guessed match.
    for j in linked:
        x0,y0,x1,y1=grids[j][0]
        for i,(_,other) in enumerate(captions):
            if x0<other['x']<x1 and not choices[i]:
                raise ValueError('table: unresolved caption in same column, confirm boundaries')
    assigned={}
    while relevant:
        unique=[i for i in relevant if len(choices[i])==1]
        need(unique,'ambiguous table above or below caption')
        for i in unique:
            need(len(choices[i])==1,'competing captions')
            j=next(iter(choices[i]))
            assigned[i]=j
            relevant.remove(i)
            for k in relevant:choices[k].discard(j)
    rect,grid=grids[assigned[focus]]
    # If an incomplete grid sits across the caption, an apparent unique
    # match could belong to a different table. Do not look at values to decide.
    left,top,right,bottom=rect
    for v in lines:
        if not left<v['x']<right:continue
        if re.match(r'^Table\s+[A-Za-z]?\d+[a-z]?\s*(?:[-–—]|[|)])',v['text'],re.I):
            need(v['rect'][1]>bottom+28 or v['rect'][3]<top-32,
                 'another possible table caption at this grid')
    for path in page.get_drawings():
        r=path['rect']
        if r.height>2 or r.width<65 or not r.x0<cap['x']<r.x1:continue
        yy=(r.y0+r.y1)/2
        opposite=(top>cap['y'] and -1.4<cap['top']-yy<=24) or (bottom<cap['y'] and -1.4<yy-cap['bottom']<=29)
        if opposite:
            need(any(g[0]<cap['x']<g[2] and g[1]-3<=yy<=g[3]+3
                     for idx,(g,_) in enumerate(grids) if idx in assigned.values()),'unresolved rule on the far side of caption')
    grid=align_headers(grid,header,header_rule[assigned[focus]])
    need([v['text']for v in grid[0]]==header,'wrong header on the table tied to this caption')
    for row in grid:
        need(len(row)==len(header),'missing, wrapped or merged cell')
        if row is not grid[0]:
            need(max(v['y'] for v in row)-min(v['y']for v in row)<2,'multi-line row')
    for j in range(len(header)-1):
        need(max(row[j]['rect'][2] for row in grid)<min(row[j+1]['rect'][0] for row in grid),
             'ambiguous column boundary')
    return rect,cap,grid


def unit_key(token):
    """Provisional equality for an isolated unit slot. Never rewrite prose,
    a measurement name, condition, cell text, prefix, ratio or lowercase n.
    All N bindings must independently pass check_force_units before use.
    """
    return 'N' if token.casefold() in ('newton','newtons') else token


def locate(doc,s):
    spec=s['table']
    need('figure' not in s and set(spec)-{'companion'}=={'headers','rows','number','page','column','unit'},'one table only, check fields')
    need(type(spec['number']) in (int,str) and re.fullmatch(r'[A-Za-z]?\d+[a-z]?',str(spec['number'])), 'invalid table number')
    page=spec['page']
    need(type(page)is int and 1<=page<=len(doc),'invalid PDF page')
    rect,cap,grid=read_cells(doc[page-1],spec)
    header=spec['headers'];keys=spec['rows']
    need(spec['column'] in header,'requested measurement missing')
    col=header.index(spec['column'])
    need(1<=col and isinstance(keys,list) and 2<=len(keys)<=5,'select two to five rows')
    for cells in grid[1:]:
        val=cells[col]['text']
        possible=bool(re.match(r'^[+−-]?(?:[0-9]|[.,]\d)',val))or val.lower() in ('-','–','—','na','n/a')
        need(possible and cells[0]['text']!=header[0], 'possible second table header in grid')
    selected=[0]
    for key in keys:
        need(isinstance(key,list) and 0<len(key)<=col and all(isinstance(x,str) and x.strip() for x in key),'use a nonempty row key')
        hits=[j for j,r in enumerate(grid[1:],1) if [v['text'] for v in r[:len(key)]]==key]
        need(len(hits)==1 and hits[0] not in selected, 'missing or ambiguous row, include training conditions: '+str(key))
        selected.append(hits[0])
    marked=[i for i,row in enumerate(grid) if any(not v['flat'] or re.search(r'[†‡*]',v['text']) for v in row)]
    need(not set(marked).intersection(selected), 'selected cells contain markers or superscripts, verify footnotes before use')
    rows=[[v['text'] for v in grid[j]]for j in selected]
    unit=spec['unit']
    need(isinstance(unit,str) and len(unit)<=24 and unit==text(unit),'invalid unit')
    need(len({len(q) for q in keys})==1,'use the same key columns for all rows')
    bindings=column_evidence(rows,len(keys[0]),cap['text'],page,spec['number'])
    check_force_units(doc[page-1],rect,cap,bindings,page,spec['number'])
    # Only compare the request after validating the printed forms.
    unit=unit_key(unit)
    key_count=len(keys[0])
    for key_header in header[:key_count]:
        need(not qualified_heading(key_header,header),'a repeated measurement cannot be used as a row key')
    declared=bindings[col-key_count]['declared']
    if declared is not None:
        need(declared==unit,'unit conflicts with selected column')
    context=qualifier(header[col])
    if context:
        need(unit=='%'and all(re.search(r'[0-9]\s*%$',q[col])for q in rows[1:]),'qualifier needs a printed percentage')
    readings=[]
    for row in rows[1:]:
        raw=row[col]
        match=re.fullmatch(r'([+−-]?\d+(?:\.\d+)?)\s*([A-Za-zµμ%°‰]*)',raw)
        need(match is not None,'missing or complex reading: '+raw)
        suffix=match[2]
        if suffix:
            need(unit_key(suffix)==unit,'suffix or unit mismatch')
        else:
            need(unit==(declared or ''),'unit not tied to this measurement')
        readings.append(raw+(('' if unit=='%' else ' ')+unit if unit and not suffix else ''))
    def spoken(j):
        return ', '.join(keys[j])+' recorded '+readings[j]
    addition='For '+spec['column'].rstrip('.')+', '+spoken(0)+', and '+spoken(-1)+'.'
    if bindings[col-key_count].get('condition'):
        addition='For '+spec['column'].rstrip('.')+', '+spoken(0)+'. In the same setting, '+spoken(-1)+'.'
    pair={}
    if 'companion' in spec:
        other=spec['companion']
        need(other in header and other!=spec['column'],'select a distinct comparison column by its complete header')
        second=header.index(other)
        need(second>=key_count,'comparison cannot use an identifier')
        left,right=bindings[second-key_count],bindings[col-key_count]
        need(left.get('condition') and right.get('condition') and unit and left['unit']==right['unit']==unit,
             'compare only measured conditions of a named quantity in the same unit')
        measure=lambda head:re.split(r'\s*[(\[]',head)[0].rstrip('.')
        need(measure(other)==measure(spec['column']) and left['condition']!=right['condition'],
             'do not mix results of different quantities')
        other_readings=[]
        for row,suffix in zip(rows[1:],left['suffixes']):
            other_readings.append(row[second]+('' if suffix else ('' if unit=='%' else ' ')+unit))
        paired=[]
        for ix in (0,len(keys)-1):
            origin=selected[ix+1]
            paired.append(dict(row=origin,key=keys[ix],prior=other_readings[ix],selected=readings[ix],
                               cells=[grid[origin][j]['rect'] for j in (second,col)]))
        addition=' '.join('For '+', '.join(t['key'])+', '+measure(other)+' was '+t['prior']+
                          ' ('+left['condition']+') and '+t['selected']+' ('+right['condition']+').' for t in paired)
        pair=dict(companion=other,companion_readings=other_readings,matched=paired)
    return dict(**pair,page=page,number=spec['number'],caption=cap['text'],caption_lines=cap['rects'],omitted_marked_rows=marked,table_rect=rect,
                scope='Review the caption extent and detached footnotes against the physical page before presenting.',
                rows=rows,row_indices=selected,rects=[[v['rect']for v in grid[j]]for j in selected],
                column_units=bindings,key_length=len(keys[0]),column=spec['column'],unit=unit,readings=readings,spoken=addition)


def check_force_units(page, rect, cap, bindings, page_no, number):
    """Resolve uppercase N as a physical unit only in a supported force column.
    Require evidence from a verified PDF heading and its own local context.
    A row key, request, unlabelled number or mention of N elsewhere is not evidence.
    """
    marked=[b for b in bindings if b.get('unit')=='N']
    if not marked:
        return
    left,_,right,bottom=rect
    foot=[]
    for block in page.get_text('dict',flags=0)['blocks']:
        for line in block.get('lines',[]):
            x,y,xx,yy=line['bbox']
            if bottom<y<bottom+48 and left-2<=x and xx<=right+2:
                label=text(''.join(s['text']for s in line['spans']))
                if label:
                    foot.append(dict(text=label,box=[x,y,xx,yy]))
    local=[]
    for entry in sorted(foot,key=lambda e:(e['box'][1],e['box'][0])):
        if re.match(r'^(?:Table|Fig(?:ure)?\.?)\s+[A-Za-z]?\d',entry['text'],re.I):
            break
        local.append(entry)
    evidence=' '.join([cap['text']]+[e['text']for e in local])
    # Ignore a separate numeric sample annotation like N = 15. An explicit
    # non-force definition of the symbol or an inconsistent scale needs review.
    definition=re.search(r'(?<![\w])N\s+(?i:means|denotes|indicates|refers to|stands for|is|represents)\s+(?!(?i:(?:the unit |a |the )?newtons?\b))|\bN\s*[:=]\s*(?!\s|[+\-\d]|(?i:newtons?\b))[A-Za-z]',evidence)
    conflict=re.search(r'\b(?:not (?:in )?newtons?|non[- ]?dimensional|dimensionless|unitless|no force (?:values|measurements|magnitudes))\b',evidence,re.I)
    scaled=re.search(r'(?<!\w)(?:[pnumkMGµμ]N|(?i:(?:milli|micro|kilo|nano)newtons?))\b',evidence)
    # The word boundary in "newtons per metre" or "newton metres"
    # is not a unit boundary. Reject operator joins and unfamiliar tails.
    compound=False
    for part in [cap['text']]+[e['text'] for e in local]:
        for token in re.finditer(r'(?<![\w-])(?:N|(?i:newtons?))(?!\w)',part):
            tail=part[token.end():].lstrip()
            if not tail or re.match(r'[.,;:)\]](?:\s|$)|^(?i:at|in|by|on|for|from|under|with|across|between|and|of|during)\b',tail):
                continue
            if token[0]=='N' and re.match(r'(?:=\s*\d|(?i:means|denotes|indicates|refers to|stands for|is|represents)\b)',tail):
                continue
            compound=True
    physical=r'(?:(?:axial|normal|contact|peak|mean|maximum|minimum|pull|push|tensile|compressive|clamping|shear|applied|net|measured|reaction|radial|friction|restoring|drag|resultant|static|dynamic|breakaway|holding|impact) ){0,3}force'
    for b in marked:
        heading=b['heading']
        stem=re.split(r'\s*[\[(]',heading)[0].strip().rstrip('.').casefold()
        loc=f"PDF p. {page_no}, Table {number}, column {b['index']+1} ({heading})"
        def confirm(ok,why):
            need(ok,f'{loc}: check N before reading as newtons: {why}. Source: {evidence}')
        confirm(not definition and not conflict,'conflicting or non-force definition')
        confirm(not scaled,'different force scale in caption or adjacent note')
        confirm(not compound,'compound or unresolved unit expression')
        direct=bool(re.fullmatch(physical,stem))
        secondary=bool(re.fullmatch(r'(?:(?:applied|normal|peak|axial|tensile|maximum|measured) )?(?:load|tension|thrust|weight|drag|traction)',stem))
        # Secondary labels can denote non-mechanical quantities. Require
        # the same named quantity, locally and explicitly in newtons.
        linked=re.search(r'(?<![\w-])'+re.escape(stem)+r's?\s+(?:(?:is |are |was |were )?(?:given |expressed |measured |reported |recorded )?in newtons?\b)',evidence,re.I)
        confirm(direct or (secondary and linked),'a force quantity is not established for this column')
        b['unit_evidence']=dict(symbol='N',meaning='newton',quantity=stem,
             basis='force heading' if direct else 'named quantity in newtons',
             local_note=local,caption=cap['text'],printed_heading=heading,
             printed_suffixes=list(b['suffixes']))


def draw(slide,record,box):
    x,y,w,h=box
    rows=record['rows'];n=len(rows);m=len(rows[0])
    tight=h<Pt(33)*n
    need(h>=Pt(27)*n and w>=Pt(355),'insufficient space for editable table')
    # Give variable-length labels more space. Do not rasterize or shrink numbers.
    width=[max(len(row[i])for row in rows) for i in range(m)]
    weight=[min(38,max(11,a))for a in width]
    if tight or any(v.get('condition')for v in record.get('column_units',[])):
        # Reserve approximate one-line widths under the existing type sizes.
        # Keep the old wrapping behavior when these widths cannot fit.
        desired=[]
        for j in range(m):
            lengths=[fitz.get_text_length(row[j],fontname='hebo' if not i or j==rows[0].index(record['column']) else 'helv',
                                          fontsize=16 if not i else 17) for i,row in enumerate(rows)]
            desired.append(max(64,max(lengths)*1.04+15 + (6 if any(not row[j].isascii()for row in rows) else 0)))
        room=w/12700-sum(desired)
        need(room>=0 or not tight, 'short template needs single-line cells; choose a roomier layout')
        if room>=0:
            weight=[v+room/m for v in desired]
    capacity=min(h,Pt(57)*n)
    shape=slide.shapes.add_table(n,m,x,y+(h-capacity)//2,w,capacity)
    tab=shape.table;tab.first_row=True
    used=0
    for j,z in enumerate(weight):
        v=round(w*z/sum(weight))if j<m-1 else w-used
        tab.columns[j].width=v
        used+=v
    for i,row in enumerate(rows):
        for j,z in enumerate(row):
            cell=tab.cell(i,j);cell.text=z
            cell.margin_top=cell.margin_bottom=Pt(2)
            cell.margin_left=cell.margin_right=Pt(6)
            cell.fill.solid()
            paint=cell.fill.fore_color
            paint.theme_color=Color.ACCENT_1 if i==0 or (i%2==1) else Color.LIGHT_1
            if i%2==1:paint.brightness=.91
            cell.vertical_anchor=MSO_ANCHOR.MIDDLE
            frame=cell.text_frame;frame.auto_size=MSO_AUTO_SIZE.NONE;frame.word_wrap=True
            line=frame.paragraphs[0];line.alignment=PP_ALIGN.LEFT if j==0 else PP_ALIGN.CENTER
            line.space_after=line.space_before=Pt(0)
            line.font.size=Pt(16 if not i else 17)
            line.font.bold=not i or j==rows[0].index(record['column'])
            line.font.color.theme_color=Color.LIGHT_1 if not i else Color.DARK_2
    return shape


def check_frame(shape,ref,page,detail):
    need(shape.has_table and ref.has_table,'native table missing')
    tab=shape.table;tmp=ref.table
    for key in ['columns','rows']:
        dim='width'if key=='columns' else 'height'
        need([getattr(v,dim)for v in getattr(tab,key)]==[getattr(v,dim)for v in getattr(tmp,key)],'changed table geometry')
    y=shape.top;result=[]
    for i,row in enumerate(tab.rows):
        x=shape.left;item=[]
        for j,cell in enumerate(row.cells):
            expected=tmp.cell(i,j)
            need(not cell.is_merge_origin and not cell.is_spanned and cell.text==expected.text,'cell content or merging changed')
            need(cell.text_frame.paragraphs[0].font.size==expected.text_frame.paragraphs[0].font.size, 'changed cell font size')
            r=fitz.Rect(x/12700,y/12700,(x+tab.columns[j].width)/12700,(y+row.height)/12700)
            raw=page.get_text(clip=r+(-.6,-.6,.6,.6))
            need(''.join(text(raw).split())==''.join(text(expected.text).split()), f'cell {i+1},{j+1} clipped or wrong: {raw!r}')
            if ref.height<Pt(33)*len(tmp.rows):
                need(len([t for t in raw.splitlines()if t.strip()])<=1, 'short template wraps a table cell')
            item.append(dict(text=cell.text,box=list(r)))
            x+=tab.columns[j].width
        y+=row.height
        result.append(item)
    detail['cells']=result


def qualifier(column):
    return re.search(r'\((?:single|multi)[ -](?:crop|frame|view|pass|model|scale|run)s?\)$',column,re.I)


def qualified_heading(column, headers):
    """Resolve repeated measurements only when each heading carries its own
    explicit unit and a complete, distinct experimental condition."""
    def stem(s):
        return re.sub(r'\s*[\[(][^()\[\]]+[\])]','',s).strip().rstrip('.')
    name=stem(column)
    group=[h for h in headers if name and stem(h).casefold()==name.casefold()]
    if len(group)<2:
        return None
    # A newton-shaped token is provisional. Do not convert scales or
    # resolve its meaning without the paper evidence checked in locate.
    tags=[re.match(r'.+?\s+[([]([^,()\[\]\s]+)\s*,',h) for h in group]
    units={unit_key(m[1]) for m in tags if m}
    need('N' not in units or units=={'N'},'different units across settings: '+', '.join(sorted(units))+'; do not rescale')
    values={}
    seen=set()
    for h in group:
        m=re.fullmatch(r'(.+?)\s+([(\[])([^()\[\],\s]+)\s*,\s*([A-Za-z]+(?:[ -][A-Za-z]+){0,3})([)\]])',h)
        need(m and (m[2],m[5]) in [('(',')'),('[',']')] and m[1].rstrip('.')==name,
             'ambiguous measurement label; require the unit and setting on every repeated column')
        unit,condition=unit_key(m[3]),m[4]
        need(unit=='N' or re.fullmatch(r'%|‰|°[CF]|K|(?:p|n|µ|μ|m|k|M|G)?(?:s|m|V|A|W|Hz|Pa|J|g|F|Ω|L)',unit),
             'check the printed unit before using a repeated heading')
        tokens=tuple(re.split(r'[ -]+',condition.casefold()))
        need(tokens not in seen and not re.search(r'\b(?:and|or|per|instead|except|versus|vs|only|unknown|missing)\b',condition,re.I),
             'overlapping or ambiguous conditions on repeated columns')
        seen.add(tokens)
        values[h]=(unit,condition)
    need(len(set(x[0] for x in values.values()))==1,'different units across settings; review conversion before comparing')
    return values[column]


def measurement_unit(column,caption,headers):
    """A caption can label several quantities. Bind a marker to this column only."""
    tagged=re.findall(r'[\[(]([^()\[\]]+)[\])]',column)
    need(len(tagged)<=1,'manual review of compound header')
    def bare(name):
        return re.sub(r'\s*[\[(][^()\[\]]+[\])]','',name).strip().rstrip('.')
    label=bare(column)
    # Single-/multi-frame or crop qualifies an accuracy metric; it is not a unit.
    # Keep the full heading and require the % suffix in every displayed measurement.
    context=qualifier(column)
    if context:
        conditions=re.findall(r'(?<!\w)(?:single|multi)[ -](?:crop|frame|view|pass|model|scale|run)s?(?!\w)',caption,re.I)
        normalized=lambda cond:cond.lower().replace('-',' ').rstrip('s')
        need(all(normalized(x)==normalized(context.group()[1:-1])for x in conditions),
             'conflicting settings in heading and caption; inspect the protocol')
    named=qualified_heading(column,headers)
    hints={named[0]} if named else set() if context else set(tagged)
    if '%' in label:hints.add('%')
    names=[bare(name) for name in headers if bare(name)]
    need(label and (named or sum(x.casefold()==label.casefold()for x in names)==1), 'ambiguous measurement label')
    # Labels are matched together, from the left and longest first. A suffix cannot claim the same unit.
    alternatives='|'.join(re.escape(name) for name in sorted(names,key=len,reverse=True))
    pattern=r'(?<![\w-])('+alternatives+r')(?![\w-])'
    for m in re.finditer(pattern,caption,re.I):
        if m[1].casefold()!=label.casefold():continue
        tail=caption[m.end():]
        v=re.match(r'\.?\s*[\[(]\s*([^,\s)\]]+)\s*(?:[)\]]|,)',tail)
        if not v:v=re.match(r'\s+(?:(?:is|are|measured|reported|given)\s+)?in\s+([A-Za-z%µμ°]+)(?=[.,; ]|$)',tail)
        if v:
            prefix=caption[:m.start()].rstrip()
            need(not prefix or re.search(r'(?:[.:;,]|(?:^|\s)(?:and|or|vs))$',prefix,re.I),
                 'caption qualifier before unit label, check manually')
            hints.add(v[1])
    # A collective percentage is valid for a family of error columns, not every metric.
    if re.search(r'\berror\s+rates?\s*\(\s*%(?=\s*[,)])',caption,re.I) and re.fullmatch(r'(?:[\w-]+\s+)*error\s+rates?|top[- ]?\d+\s+err(?:or)?',label,re.I):
        hints.add('%')
    hints={unit_key(h) for h in hints}
    need(len(hints)<=1,'inconsistent unit declarations: '+', '.join(sorted(hints)))
    if not hints and '%' in caption and not any(
            re.search(r'(?<!\w)'+re.escape(h)+r'\s*[\[(]\s*%',caption,re.I) for h in headers if h):
        need('%' in column, 'ambiguous percentage in caption')
    return next(iter(hints),None)


def column_evidence(rows, key_count, caption, page, number):
    """Validate visible measurements independently. Never propagate a neighbouring unit."""
    headings=rows[0]
    trace=[]
    for j in range(key_count,len(headings)):
        label=headings[j]
        cells=[row[j] for row in rows[1:]]
        loc=f'PDF p. {page}, Table {number}, column {j+1} ({label})'
        try:
            declared=measurement_unit(label,caption,headings)
        except ValueError as error:
            raise ValueError(f'{loc}: {error}; caption: {caption}') from error
        values=[re.fullmatch(r'[+−-]?\d+(?:\.\d+)?\s*([A-Za-zµμ%°‰]*)',v) for v in cells]
        entry=dict(index=j,heading=label,declared=declared,footer=None)
        named=qualified_heading(label,headings)
        if named:
            entry['condition']=named[1]
            need(all(values),loc+': each qualified measurement needs a plain numeric reading')
        trace.append(entry)
        if not any(values) and not declared:
            entry['basis']='not parsed as readings; check original'
            continue
        need(all(values),loc+': inspect mixed or complex readings')
        tails=[m[1] for m in values]
        entry['suffixes']=tails
        explicit={unit_key(t) for t in tails if t}
        if qualifier(label):
            need(all(t=='%' for t in tails),loc+': qualifier needs a printed percentage')
        for row,t in zip(rows[1:],tails):
            if declared and t:
                need(unit_key(t)==declared,f'{loc}: {", ".join(row[:key_count])} reads {row[j]}, expected {declared}; caption: {caption}')
        need(len(explicit)<=1 and (declared or not explicit or all(tails)),
             loc+': inconsistent or incomplete cell suffixes '+repr(tails))
        unit=declared or next(iter(explicit),None)
        entry['unit']=unit
        if not unit:
            entry['basis']='no explicit unit identified; check original'
        elif all(tails):
            entry['basis']='cells'
        elif named or any(unit_key(u.strip())==unit for u in re.findall(r'[\[(]([^()\[\]]+)[)\]]',label)) or (unit=='%' and '%' in label):
            entry['basis']='header'
        else:
            entry['basis']='caption'
            entry['footer']=f'{label} ({unit})'
    return trace


def check_claims(table, fields, trace):
    """A number supported by a different paragraph must not override a table cell."""
    j=table['rows'][0].index(table['column'])
    choices=[]
    for i,row in enumerate(table['rows'][1:]):
        key=', '.join(row[:table['key_length']])
        value=table['readings'][i]
        heading=table['column'].rstrip('.')
        explicit=r'(?:'+re.escape(heading)+r'\s+(?:for\s+)?)'
        multi=len(row)-table['key_length']>1
        prefix=r'(?:In this table,\s+)?'+explicit+('' if multi else '?')
        verb=r'(?:recorded|measured|scored|was|had|=|:)'
        choices.append((i,re.compile(prefix+re.escape(key)+r'\s+'+verb+r'\s+'+re.escape(value)+r'[.!?]?')))
    for field,sentence in fields:
        for clause in re.split(r'(?<=[.!?])\s+|[;]\s*',sentence):
            if not re.search(r'\d',clause):continue
            hits=[i for i,pat in choices if pat.fullmatch(clause.strip())]
            need(len(hits)==1,'verify full row, measure and exact reading in '+field+' or let notes read the table')
            i=hits[0]
            trace.append(dict(field=field,verbatim=clause,row=table['row_indices'][i+1],column=j,
                              source=table['rects'][i+1][j]))
