"""Conservative, line-cited figure-label changes. No inference from slide prose."""
import re
from pathlib import Path
from lxml import etree as ET
from pptx.enum.shapes import MSO_SHAPE_TYPE as T
from bindings import need
from contract import digest

LABEL = r'(?:Fig\. |Figure |图 ?)([1-9][0-9]*)'
HEADING = re.compile(
    r'(?:#{1,6}\s+)?(?:(?:(?:journal|editorial|production|house|figure|caption) )?'
    r'style(?: (?:guide|decision|rules?))?(?: for (?:the )?(?:current |next )?(?:issue|edition))?'
    r'|figure labels?|(?:本期)?(?:图注|图号)(?:格式|样式|规范))[:：]?', re.I)
EN = re.compile(r'On slide ([1-9][0-9]*) only, replace “([^”\r\n]+)” with “([^”\r\n]+)”\. Keep all other text and notes unchanged\.')
ZH = re.compile(r'仅将第([1-9][0-9]*)页的“([^”\r\n]+)”改为“([^”\r\n]+)”，其余内容和备注不变。')
PROSE = re.compile(r'On slide ([1-9][0-9]*), (expand|shorten|change) the figure caption from “([^”\r\n]+)” to “([^”\r\n]+)”\. Preserve everything else, including the notes\.')

def index(label):
    m=re.fullmatch(LABEL,label)
    need(m,'expected a complete numbered figure')
    return m[1]

def evidence(file,name,old,new,page):
    lines=[(i,t)for i,t in enumerate(file.read_text(encoding='utf-8-sig').splitlines(),1)if t.strip()]
    if len(lines)==2 and HEADING.fullmatch(lines[0][1].strip()):
        lines=lines[1:]
    rule=f'Use {new} instead of {old}'
    reverse=f'Use {old} instead of {new}'
    if len(lines)!=1 or lines[0][1]!=rule:
        # Refer to physical lines. Do not quote unrelated source text.
        refs=', '.join(str(i) for i,_ in lines[:12]) or 'none'
        if len(lines)>12:
            refs+=f' (+{len(lines)-12} more)'
        direct=[i for i,t in lines if t.strip()==rule]
        opposite=[i for i,t in lines if t.strip()==reverse]
        reason='expected one consistent rule, with at most one neutral heading'
        if direct and opposite:
            reason=f'conflicting directions (requested at line {direct[0]}, reverse at line {opposite[0]})'
        elif opposite:
            reason=f'reverse direction at line {opposite[0]}'
        need(False,f'slide {page}, {old} to {new}, {name}, lines {refs}: {reason}. '
                   'Confirm the authoritative style decision before editing.')
    line,quote=lines[0]
    return dict(file=name,line=line,quote=quote)

def walk(shapes,parents=()):
    for o in shapes:
        yield o,parents
        if o.shape_type==T.GROUP:
            yield from walk(o.shapes,parents+(o,))

def identity_group(o):
    t=o.element.xpath('./p:grpSpPr/a:xfrm')
    if len(t)!=1:return False
    t=t[0]
    if any(t.get(k,'0') not in ('0','false') for k in ('flipH','flipV','rot')):return False
    for a,b in [('off','chOff'),('ext','chExt')]:
        u,v=t.find('{*}'+a),t.find('{*}'+b)
        if u is None or v is None or u.attrib!=v.attrib:return False
    return True

def boundary(t):
    if not t:return True
    # Require words after a dash. A number, panel or second label may be a range.
    if re.match(r'[:：](?=\s*\S)',t):return True
    if re.match(r'[。　](?=\s*[\u3400-\u9fff])',t):return True
    if re.match(r'\s+—\s+(?!(?:fig(?:ure)?[. ]|图|[A-Za-z]\b))[A-Za-z\u3400-\u9fff]',t,re.I):return True
    return False

def other_caption(text,old):
    """Recognize aliases only to flag a second possible caption, never to authorize editing."""
    import unicodedata
    visible=unicodedata.normalize('NFKC',text).lstrip()
    m=re.match(r'(?:fig(?:ure)?[.]?|图)\s*([0-9]+)(.*)\Z',visible,re.I|re.S)
    if not m or m[1].lstrip('0')!=index(old):
        return False
    # Compatibility normalization turns the ideographic caption separator
    # into an ordinary space. Preserve that boundary when checking aliases.
    # A match here can only stop a change, never authorize one.
    if re.match(r'\s+[\u3400-\u9fff]', m[2]):
        return True
    tail=m[2].lstrip()
    return not tail or tail[0] in ':.,。;、-–—()[]' or bool(re.match(r'[A-Za-z](?:\b|:)',tail))


def bind(order,task,src,original,material,path):
    need(set(material)=={'primary'},'review additional material constraints')
    name=material['primary']
    need(name.endswith(('.txt','.md')),'verify the style source')
    need(task.strip()==order['instruction'].strip(),'request mismatch')
    legacy='changes' in order
    if legacy:
        need(len(order['changes'])==1,'only one caption per transaction')
        c=order['changes'][0]
        need(not set(c)-{'kind','page','shape','paragraph','before','after','evidence'},'ambiguous caption span')
        page,old,new=c['page'],c['before'],c['after']
        need(c.get('kind','text')=='text' and type(c['shape']) is int and type(c['paragraph']) is int,'invalid caption selector')
    else:
        m=ZH.fullmatch(task.strip()) or EN.fullmatch(task.strip())
        if m:
            page,old,new=int(m[1]),m[2],m[3]
        else:
            m=PROSE.fullmatch(task.strip())
            need(m,'review caption authorization')
            page,old,new=int(m[1]),m[3],m[4]
            need(m[2]=='change' or (m[2]=='expand' and len(new)>len(old)) or
                 (m[2]=='shorten' and len(new)<len(old)), 'contradictory direction')
    need(old!=new and index(old)==index(new),'figure identity changed')
    ev=evidence(path(name),name,old,new,page)
    if legacy:need(c['evidence']==ev,'evidence line or wording mismatch')
    need(type(page) is int and 1<=page<=len(src.slides) and order['edit_pages']==[page]
         and page not in order.get('frozen',[]),'not the authorized page')
    need(order.get('source_sha256')==digest(original),'unbound starting version')
    objects=list(walk(src.slides[page-1].shapes))
    need(len(set(obj.shape_id for obj,_ in objects))==len(objects),'duplicate object ID')
    matches=[]
    for obj,parents in objects:
        if obj.has_table:
            for cell in obj.table.iter_cells():
                for p in cell.text_frame.paragraphs:
                    text=p.text.lstrip()
                    same=text.startswith(old) and not text[len(old):len(old)+1].isdigit()
                    need(not (same or other_caption(text,old)),
                         f'slide {page} shape {obj.shape_id}: possible table reference to the same figure')
        if not obj.has_text_frame:continue
        for j,p in enumerate(obj.text_frame.paragraphs):
            # The editable string must match exactly. A distinctly styled caption
            # with the same number on this page needs a human scope decision.
            if not p.text.lstrip().startswith(old):
                need(not other_caption(p.text,old),
                     f'slide {page} shape {obj.shape_id}: possible same-number caption in another format')
                continue
            tail=p.text.lstrip()[len(old):]
            if tail[:1].isdigit():continue
            need(p.text.startswith(old) and p.text.count(old)==1 and boundary(tail),
                 f'slide {page} shape {obj.shape_id}: ambiguous identifier, panel or range')
            need(not obj.is_placeholder and obj.shape_type==T.TEXT_BOX,
                 f'slide {page} shape {obj.shape_id}: not a standalone caption textbox')
            need(len(obj.text_frame.paragraphs)==1,'multi-paragraph text requires review')
            matches.append((obj,j,parents))
    need(len(matches)==1,f'slide {page}: need a unique caption, found {[x.shape_id for x,_,_ in matches]}')
    obj,j,parents=matches[0]
    if legacy:need((obj.shape_id,j)==(c['shape'],c['paragraph']),'selector is not the unique caption')
    for o in parents+(obj,):
        kind='object' if o is obj else 'parent group'
        need(o.shape_id not in order.get('protected_shapes',[]),
             f'slide {page} shape {obj.shape_id}: locked {kind} {o.shape_id} '
             f'(protected_shapes in slide-workorder.json). Keep unchanged unless authorized.')
        need(not o.element.xpath('.//*[local-name()="hlinkClick" or local-name()="hlinkMouseOver"]'),
             'linked captions require review')
    need(all(identity_group(o)for o in parents),'transformed group requires manual review')
    need(not obj.rotation,'rotated label requires manual review')
    return [dict(page=page,kind='text',shape=obj.shape_id,paragraph=j,before=old,after=new,evidence=ev)]

def minimal(old,new):
    # Keep the longest unchanged suffix, including every digit, in its original run.
    need(index(old)==index(new) and old!=new,'identifier changed')
    end=0
    while end<min(len(old),len(new)) and old[-end-1]==new[-end-1]:end+=1
    left=0
    while left<min(len(old),len(new))-end and old[left]==new[left]:left+=1
    return left,len(old)-end,new[left:len(new)-end]

def rewrite(runs,change):
    old,new=change['before'],change['after']
    start,end,insert=minimal(old,new)
    values=[r.text or '' for r in runs]
    text=''.join(values)
    need(text.startswith(old) and boundary(text[len(old):]),'caption changed before patch')
    owner=[i for i,t in enumerate(values)for _ in t]
    anchor=owner[start if start<end else max(start-1,0)]
    if insert and start<end:
        def prop(i):
            el=runs[i].getparent().find('{*}rPr')
            return ET.tostring(el,method='c14n',exclusive=True)if el is not None else b''
        need(len({prop(i)for i in owner[start:end]})==1,'ambiguous prefix formatting')
    seq=owner[:start]+[anchor]*len(insert)+owner[end:]
    need(seq==sorted(seq),'run order changed')
    output=['']*len(values)
    for i,char in zip(seq,new+text[len(old):],strict=True):output[i]+=char
    for i,r in enumerate(runs):
        if values[i]!=output[i]:r.text=output[i]

def outside_figure(page,area):
    # Hash the same page twice. Only the original caption rectangle plus one
    # PDF point for edge antialiasing may differ. Never use the updated ink
    # extent to enlarge the permitted rectangle.
    import hashlib,math,fitz
    from PIL import Image
    need(not page.rotation,'check rotated page before comparing figure scope')
    raster=page.get_pixmap(matrix=fitz.Matrix(2,2),colorspace=fitz.csRGB,alpha=False)
    im=Image.frombytes('RGB',(raster.width,raster.height),raster.samples)
    bounds=(max(0,math.floor(area.x0*2)),max(0,math.floor(area.y0*2)),
            min(im.width,math.ceil(area.x1*2)),min(im.height,math.ceil(area.y1*2)))
    need(bounds[0]<bounds[2] and bounds[1]<bounds[3],'caption outside page')
    def pixel_hash(image):
        return hashlib.sha256(image.tobytes()).hexdigest()
    inside=pixel_hash(im.crop(bounds))
    im.paste((0,0,0),bounds)
    return dict(page_px=list(im.size),box_px=list(bounds),dpi=144,
                outside_sha256=pixel_hash(im),inside_sha256=inside)


def unchanged_objects(slide,change):
    # Compare the complete slide after excluding only the text in the
    # authorized paragraph. Preserve run boundaries, names and styling.
    from copy import deepcopy
    import hashlib
    root=deepcopy(slide.element)
    names={'p':'http://schemas.openxmlformats.org/presentationml/2006/main',
           'a':'http://schemas.openxmlformats.org/drawingml/2006/main'}
    matches=[sh for sh in root.findall('./p:cSld/p:spTree//p:sp',names)
             if sh.find('p:nvSpPr/p:cNvPr',names).get('id')==str(change['shape'])]
    need(len(matches)==1,'ambiguous target shape when reopening the slide')
    seq=matches[0].findall('./p:txBody/a:p',names)
    need(len(seq)==1 and change['paragraph']==0,'review caption paragraph identity')
    fields=seq[0].findall('./a:r/a:t',names)
    need(fields,'caption lacks editable text')
    for node in fields:
        node.text=None
    return hashlib.sha256(ET.tostring(root,method='c14n',with_comments=True)).hexdigest()


def snapshot(pr,ch,pdf,label):
    """Reopen editable and rendered text, binding each identifier character to its style."""
    import fitz
    slide=pr.slides[ch['page']-1]
    obj,=[x for x,_ in walk(slide.shapes)if x.shape_id==ch['shape']]
    para=obj.text_frame.paragraphs[ch['paragraph']]
    need(para.text.startswith(label),'reopened caption text mismatch')
    native=[]
    for i,run in enumerate(para.runs):
        prop=run._r.find('{*}rPr')
        value=ET.tostring(prop,method='c14n',exclusive=True).decode() if prop is not None else ''
        native.extend([c,i,value]for c in run.text)
    need(''.join(x[0]for x in native)==para.text,'complex caption runs')
    x,y,w,h=(v/12700 for v in (obj.left,obj.top,obj.width,obj.height))
    area=fitz.Rect(x-1,y-1,x+w+1,y+h+1)
    with fitz.open(pdf)as pages:
        page=pages[ch['page']-1]
        data=page.get_text('rawdict',clip=area,flags=0)
        pixels=outside_figure(page,area)
    chars=[[a['c'],s['font'],round(s['size'],2),s['color'],s['flags']]
           for b in data['blocks'] for line in b.get('lines',[]) for s in line['spans']
           for a in s['chars'] if not a['c'].isspace()]
    need(''.join(v[0] for v in chars)==''.join(para.text.split()),'incomplete visible caption')
    return dict(native=native,visible=chars,pixels=pixels,
                object_context_sha256=unchanged_objects(slide,ch))

def confirm(before,after,ch):
    old,new=ch['before'],ch['after']
    left,right,mid=minimal(old,new)
    need(before['object_context_sha256']==after['object_context_sha256'],
         'object context changed outside caption text on slide '+str(ch['page']))
    first=before['pixels'];last=after['pixels']
    need(all(first[k]==last[k] for k in ('page_px','box_px','dpi','outside_sha256')),
         'render changed outside the original caption on slide '+str(ch['page']))
    need(first['inside_sha256']!=last['inside_sha256'],'no visible change in caption')
    a=before['native'];b=after['native']
    need(a[:left]==b[:left] and a[right:]==b[left+len(mid):],'style moved on preserved characters')
    n=len(index(old))
    offset=lambda s:len(''.join(s.split()))-n
    need(before['visible'][offset(old):]==after['visible'][offset(new):],
         'rendered number or subsequent text changed style')
    return dict(page=ch['page'],shape=ch['shape'],digits=index(old),before=before,after=after)
