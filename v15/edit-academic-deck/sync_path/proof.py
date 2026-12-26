"""Independent inspection via python-pptx and local PDF renderings."""
from collections import Counter
from decimal import Decimal
from hashlib import sha256
import io,re
import fitz
from pptx import Presentation
from sync import must,norm

def digest(data):
    return sha256(data).hexdigest()

def inputs(w,source,material):
    files={k:w[k] for k in ('starting','template') if w.get(k)}
    if material.get('corrections'): files['corrections']=material['corrections']
    raw={k:source(p).read_bytes() for k,p in files.items()}
    actual={k:digest(v) for k,v in raw.items()}
    required=w.get('source_sha256')
    if 'source_sha256' in w:
        required=required if isinstance(required,dict) else {'starting':required}
        must(required,'source_sha256 未指明文件')
        for key,v in required.items():
            k=next((name for name,p in files.items() if key in (name,p)),None)
            must(k and isinstance(v,str) and v.lower()==actual[k],f'source_sha256 不匹配或文件范围不明 {key}')
    return raw,dict(inputs=files,sha256=actual,verified=required or {})

def layout_check(raw,presentation):
    template=Presentation(io.BytesIO(raw['template']))
    def dimensions(doc): return [doc.slide_width,doc.slide_height]
    def style(layout):
        m=layout.slide_master
        themes=[]
        for rel in m.part.rels:
            r=m.part.rels[rel] if isinstance(rel,str) else rel
            if r.reltype.endswith('/theme') and not r.is_external:
                themes.append(digest(r.target_part.blob))
        return (digest(layout.part.blob),digest(m.part.blob),tuple(sorted(themes)))
    must(all(abs(x-y)<=max(x,y)*.001 for x,y in zip(dimensions(template),dimensions(presentation))),
         '模板画布与交付稿尺寸不一致，需人工确定迁移方式')
    pool={}
    for m in template.slide_masters:
        for layout in m.slide_layouts:
            pool.setdefault(layout.name,[]).append(style(layout))
    matches=[]
    for i,s in enumerate(presentation.slides,1):
        layout=s.slide_layout
        must(style(layout) in pool.get(layout.name,[]),f'P{i} 模板中的布局、母版或主题不匹配 {layout.name}')
        matches.append(layout.name)
    return dict(size_emu=dimensions(template),layouts=matches,master_layout_theme='与模板对应部件哈希一致')

def region(doc,page,shape,event=None):
    sx,sy=page.rect.width/doc.slide_width,page.rect.height/doc.slide_height
    x,y,w,h=shape.left,shape.top,shape.width,shape.height
    if None in (x,y,w,h): return None
    if event and event['kind']=='table':
        t=shape.table
        col,row=event['column']-1,event['row']-1
        x+=sum(t.columns[j].width for j in range(col))
        y+=sum(t.rows[j].height for j in range(row))
        w,h=t.columns[col].width,t.rows[row].height
    return fitz.Rect(x*sx,y*sy,(x+w)*sx,(y+h)*sy)&page.rect

def title_evidence(index,page_height):
    # Read the page from top to bottom. A later large callout cannot win by size.
    page_number=r'(?:page|p\.?|第)?\s*\d+(?:\s*(?:/|of|共)\s*\d+)?\s*页?'
    for item in index:
        excluded=None
        if not item['native_title']:
            if item['repeated']: excluded='跨页重复'
            elif re.fullmatch(page_number,item['text'],re.I): excluded='疑似页码'
            elif item['y_fraction']>=.38: excluded='不在上部'
            elif item['font_pt']<15: excluded='小字或字号未知'
            elif len(item['text'])>160: excluded='长段落'
        item['title_exclusion']=excluded
    rows=sorted((e for e in index if not e['title_exclusion']),
                key=lambda e:(not e['native_title'],e['y_fraction'],e['shape_id']))
    result=dict(title=None,title_basis='未识别到独立标题行',
                title_candidates=[e['shape_id'] for e in rows])
    if not rows: return result
    lead=rows[0]
    if lead['native_title']:
        result.update(title=lead['text'],title_basis='原生标题占位符')
        return result
    top=lead['y_fraction']
    gap=round(rows[1]['y_fraction']-top,4) if len(rows)>1 else None
    # Compare top-edge separation to a line of type, not the full text box,
    # which can contain blank space or extend behind a second object.
    line=round(lead['font_pt']/page_height,4)
    result['title_geometry']=dict(first_id=lead['shape_id'],top_fraction=top,
                                  next_top_gap=gap,font_fraction=line)
    if gap is not None and gap<max(.055,1.15*line):
        result['title_basis']='上方候选同排或行距过密，待确认'
    elif top>.235 or lead['font_pt']<16 or len(lead['text'].splitlines())>1:
        result['title_basis']='首行高度、字号或独立成行证据不足，待确认'
    else:
        result.update(title=lead['text'],title_basis='排除重复文字与页码后的上部独立首行')
    return result

def inventory(doc,plan,pdf=None):
    repeat=Counter()
    for slide in doc.slides:
        repeat.update({norm(s.text) for s in slide.shapes if s.has_text_frame and s.text.strip()})
    for i,(slide,p) in enumerate(zip(doc.slides,plan)):
        page=pdf[i] if pdf is not None else None
        header=slide.shapes.title
        native=header.shape_id if header is not None else None
        index=[]
        for s in slide.shapes:
            if not s.has_text_frame or not s.text.strip(): continue
            box=region(doc,page,s) if page is not None else None
            y=box.y0/page.rect.height if box else (s.top/doc.slide_height if s.top is not None else 1.)
            sz=[run.font.size.pt for para in s.text_frame.paragraphs for run in para.runs
                if run.font.size is not None and run.text.strip()]
            if not sz and box:
                sz=[span['size'] for block in page.get_text('dict',clip=box,flags=0)['blocks']
                    for line in block.get('lines',[]) for span in line['spans']
                    if norm(span['text']) and norm(span['text']) in norm(s.text)]
            item=dict(shape_id=s.shape_id,shape=s.name,text=s.text.strip(),native_title=s.shape_id==native,
                      y_fraction=round(y,4),font_pt=round(max(sz,default=0),1),
                      repeated=repeat[norm(s.text)]>1)
            index.append(item)
        p.update(title_evidence(index,page.rect.height if page is not None else doc.slide_height/12700))
        p.update(text_evidence=index,
                 slide_id=slide.slide_id,layout=slide.slide_layout.name,
                 notes=slide.notes_slide.notes_text_frame.text if slide.has_notes_slide and
                 slide.notes_slide.notes_text_frame is not None else None)
        for e in p['claims']:
            e['slide_id']=slide.slide_id

def pixels(page,region):
    return digest(page.get_pixmap(clip=region,matrix=fitz.Matrix(1.5,1.5)).samples)

def render_proof(doc,plan,pdf,base):
    must(base is None or len(base)==len(pdf),'原稿 PDF 页数与交付稿不一致')
    inventory(doc,plan,pdf)
    frozen_ok=[]
    for j,p in enumerate(plan):
        page,old=pdf[j],base[j] if base is not None else None
        if old is not None and not p['editable']:
            must(pixels(page,page.rect)==pixels(old,old.rect),f'P{j+1} 未授权页渲染发生变化')
            frozen_ok.append(j+1)
        shapes={s.shape_id:s for s in doc.slides[j].shapes}
        for e in p['claims']:
            kind=e['kind']
            if kind not in ('body','chart','table'): continue
            label=f"P{j+1} {kind} {e['location']}"
            shape=shapes.get(e['shape_id'])
            must(shape is not None,label+' 需确认组合对象坐标')
            rect=region(doc,page,shape,e)
            must(rect and not rect.is_empty,label+' 缺少可见区域')
            # Small margin accounts for font ascenders and renderer rounding.
            bounds=(rect+(-2,-2,2,2))&page.rect
            text=page.get_text('text',clip=bounds)
            changed=None if old is None else pixels(page,rect)!=pixels(old,rect)
            proof=dict(pdf_page=j+1,bounds_pt=[round(x,2) for x in rect],pixels_changed=changed)
            if kind=='chart':
                if e['show_value']:
                    if e.get('linked_series'):
                        # Only accept a single centered data label over the
                        # specified category. No borrowing another group's number.
                        words=page.get_text('words',clip=bounds)
                        cats=e['categories']
                        centers=[]
                        for name in cats:
                            coords=[((q[0]+q[2])/2,(q[1]+q[3])/2)for q in words if norm(q[4])==norm(name)]
                            must(len(coords)==1,label+' 需复核分类轴位置 '+name)
                            centers.append(coords[0])
                        xs=sorted(c[0] for c in centers)
                        must(len(xs)>1 and max(c[1] for c in centers)-min(c[1] for c in centers)<5,
                             label+' 需复核分类轴方向')
                        center,baseline=centers[cats.index(e['condition'])] if e['condition'] in cats else (None,None)
                        must(center is not None,label+' 类别原文需确认')
                        dx=min(b-a for a,b in zip(xs,xs[1:]))*.32
                        labels=[q[4].replace('−','-')for q in words if re.fullmatch(r'[-+−]?\d+(?:[.,]\d+)?',q[4])
                                and q[3]<baseline and abs((q[0]+q[2])/2-center)<dx]
                        must(len(labels)==1,label+' 同源数据标签可能重叠或缺失，需复核')
                        text=labels[0]
                        proof.update(category_label=e['condition'],category_center_pt=round(center,2),observed=text)
                    values=re.findall(r'(?<![\d.])[-+]?\d+(?:[.,]\d+)?(?![\d.])',text.replace('−','-'))
                    hits=[v for v in values if Decimal(v.replace(',','.'))==Decimal(e['new'])]
                    must(hits,label+' 图表数值标签未检出或发生舍入 '+e['new'])
                    must(any(v.replace(',','.')==e['new'] for v in hits),label+' 图表标签未按签发精度显示，需检查格式')
                    proof.update(label_candidates=hits,exact_precision=True)
                else: proof['label_check']='无显式数值标签，需核图形与坐标轴'
            else:
                must(e['after'] in ''.join(text.split()),label+' PDF 对象区域未检出 '+e['after'])
                proof.update(exact_text=e['after'],exact_precision=e['new']==e['after'])
            if old is not None and Decimal(e['before'])!=Decimal(e['new']):
                must(changed,label+' 数据已变但渲染区域未变')
            e['render']=proof
    return frozen_ok
