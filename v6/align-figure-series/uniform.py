"""Role-wide integer size search with actual SVG ink and locked prior styles."""
from copy import deepcopy
import re
import subprocess
from pathlib import Path
import tempfile

from fontTools.ttLib import TTFont
from lxml import etree as E
from PIL import Image, ImageChops

from contract import digest
from evidence import SVG, lookup, static, xy


def require(ok, why):
    if not ok:
        raise ValueError(why)


def raster(doc, render):
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp)/'layout.svg'
        doc.write(str(p),encoding='utf-8')
        render(p,p.with_suffix('.png'))
        with Image.open(p.with_suffix('.png')) as im:
            return im.convert('RGBA')


def rows(text, policy):
    yield [text]
    if policy['lines']==1:
        return
    locked=set()
    for word in policy.get('keep',[]):
        for match in re.finditer('(?='+re.escape(word)+')',text):
            locked.update(range(match.start()+1,match.start()+len(word)))
    # Extra protection for simple numeric units. Declare scientific phrases in keep.
    for m in re.finditer(r'[−+-]?\d+(?:[.,]\d+)?(?: ± \d+(?:\.\d+)?)? [\w%°μµ·⁺⁻/²³.-]+',text):
        locked.update(range(m.start()+1,m.end()))
    cuts=[]
    for i in range(1,len(text)):
        left=text[:i].rstrip()
        right=text[i:]
        if i in locked or not left or right[0].isspace():
            continue
        if left[-1] in '（【([−+±<>≤≥=×÷/^-' or right[0] in '、，。；：,;:./)]）】−+±<>≤≥=×÷^':
            continue
        if text[i-1]==' ' or re.match('[\u3400-\u9fff]{2}',text[i-1:i+1]):
            cuts.append(i)
    for i in sorted(cuts,key=lambda k:abs(len(text[:k].rstrip())-len(text[k:]))):
        yield [text[:i],text[i:]]


def arrange(label, parts, px):
    require(not len(label) and label.text==''.join(parts), 'source text drift')
    if label.get('font-size','').removesuffix('px')!=str(px):
        label.set('font-size',str(px))
    if len(parts)==1:
        return
    x,y=xy(label,('x','y'))
    label.text=None
    for i,line in enumerate(parts):
        span=E.SubElement(label,SVG+'tspan',x=str(int(x)),y=str(int(y)+i*round(px*1.25)))
        span.text=line


def measure(obj, px, lines, limit, render):
    # Isolate each line, while retaining the text chunk and anchor used in the output.
    x,y=xy(obj,('x','y'))
    w,h=xy(obj.getparent(),('width','height'))
    margin=max(64,px*2)
    width,height=int(w)+2*margin,int(h)+2*margin
    root=E.Element(SVG+'svg',nsmap={None:SVG[1:-1]},width=str(width),height=str(height),
                   viewBox=f'{-margin} {-margin} {width} {height}')
    copy=deepcopy(obj)
    root.append(copy)
    arrange(copy,lines,px)
    alpha=raster(E.ElementTree(root),render).getchannel('A')
    ink=alpha.getbbox()
    require(ink,'empty label')
    l,t,r,b=[z-margin for z in ink]
    a,c,d,f=limit
    if not (a+2<=l<r<=d-2 and c+2<=t<b<=f-2):
        return
    # Baseline split is only for measuring. Require a real gap between rows.
    boxes=[]
    split=round(y+px*.35)
    for top,bottom in ([(t,b)] if len(lines)==1 else [(t,split),(split,b)]):
        if top>=bottom:
            return
        part=alpha.crop((l+margin,top+margin,r+margin,bottom+margin)).getbbox()
        if not part:
            return
        box=[part[0]+l,part[1]+top,part[2]+l,part[3]+top]
        if abs((box[0]+box[2])/2-x)>max(3,px*.20):
            return
        boxes.append(box)
    if len(boxes)>1 and boxes[1][1]-boxes[0][3]<2:
        return
    return dict(px=px,lines=lines,ink=[l,t,r,b],rows=boxes,allowed=limit)


def confirm_face(attrs, corpus):
    family=attrs['font-family']
    path,index=subprocess.check_output(['fc-match','-f','%{file}|%{index}','--',family],text=True,timeout=5).split('|')
    with TTFont(path,fontNumber=int(index),lazy=True) as font:
        require(family.casefold() in {n.toUnicode().casefold() for n in font['name'].names if n.nameID in (1,16)}
                and font['OS/2'].usWeightClass==400 and not font['head'].macStyle&3,'regular font unavailable')
        cmap=font.getBestCmap() or {}
        require(all(cmap.get(ord(ch),'.notdef')!='.notdef' for ch in corpus),'missing authorized glyph')
    return dict(family=family,face=int(index),file=Path(path).name,sha256=digest(Path(path)))


def solve(cfg, allowed, tree, render):
    rules=cfg['uniform']
    require(cfg.get('strict') is True and isinstance(rules,dict) and rules, 'need strict declared roles')
    groups={k:[] for k in rules}
    underlays={}
    for page in cfg['figures']:
        src=allowed(page['input'])
        require(digest(src)==page['source_sha256'],'changed prepared source')
        doc=tree(src)
        static(doc)
        root=doc.getroot()
        require(set(root.attrib)<={'id','version','width','height','viewBox'},'review inherited styles first')
        w,h=xy(root,('width','height'))
        require(w.is_integer() and h.is_integer() and 0<w<=8192 and 0<h<=8192 and
                list(map(float,root.get('viewBox',f'0 0 {w} {h}').replace(',',' ').split()))==[0,0,w,h],
                'uniform captions need 1:1 pages')
        plain=deepcopy(doc)
        for key,role in page['map'].items():
            if role not in rules:
                continue
            obj=lookup(doc,key)
            require(obj.tag==SVG+'text' and obj.getparent()==root and not len(obj)
                    and set(obj.attrib)<={'id','x','y','text-anchor','font-size','font-family','font-weight','fill'}
                    and obj.get('text-anchor')=='middle' and obj.get('font-weight','normal') in ('normal','400')
                    and obj.text and obj.text==obj.text.strip() and len(obj.text)<=180
                    and not re.search(r'\s{2}|[^\S ]',obj.text) and all(x.is_integer() for x in xy(obj,('x','y'))),
                    'review styled, rotated, nested or non-centered label '+key)
            limit=page.get('limits',{}).get(key)
            require(isinstance(limit,list) and len(limit)==4 and all(type(a) is int for a in limit)
                    and 0<=limit[0]<limit[2]<=w and 0<=limit[1]<limit[3]<=h,'approved frame required '+key)
            groups[role].append((page,key,obj,limit))
            removed=lookup(plain,key)
            removed.getparent().remove(removed)
        underlays[page['name']]=raster(plain,render)
    solved={}
    for role,items in groups.items():
        spec=cfg['roles'][role]
        attrs=spec['attrs']
        rule=rules[role]
        require(items and set(rule)<={'lines','keep'} and type(rule.get('lines')) is int and rule['lines'] in (1,2)
                and isinstance(rule.get('keep',[]),list),'declare 1 or 2 lines for a used role')
        require(set(attrs)=={'font-size','font-family','fill'} and re.fullmatch('#[0-9a-fA-F]{6}',attrs['fill']),
                'regular face, size and solid color required')
        require(set(spec)<={'attrs','fit'} and ('fit' not in spec or set(spec['fit'])=={'min_px'}),'fit fields')
        require(role not in cfg.get('retain',[]) or 'fit' not in spec,'verify previous fixed size before reuse')
        cap=str(attrs['font-size']).removesuffix('px')
        require(cap.isdecimal(),'integer font size')
        high=int(cap)
        low=spec.get('fit',{}).get('min_px',high)
        require(type(low) is int and 1<=low<=high<=256,'invalid approved size range')
        for lock in rule.get('keep',[]):
            require(isinstance(lock,str) and lock.strip() and any(lock in z.text for _,_,z,_ in items),
                    'keep phrase missing in selected role')
        face=confirm_face(attrs,{ch for _,_,z,_ in items for ch in z.text})
        for page,key,obj,limit in items:
            for k,v in attrs.items():
                obj.set(k,str(v))
        for px in range(high,low-1,-1):
            trial={}
            for page,key,obj,limit in items:
                options=[]
                for parts in rows(obj.text,rule):
                    result=measure(obj,px,parts,limit,render)
                    if result:
                        x,y,u,v=result['ink']
                        colors=underlays[page['name']].crop((x-2,y-2,u+2,v+2)).getcolors(1)
                        if not colors or colors[0][1][3]!=255:
                            continue
                        weight=[b[2]-b[0] for b in result['rows']]
                        options.append((max(weight)-min(weight),result))
                        if len(parts)==1:
                            break
                if not options:
                    print('No fit',role,px,page['name'],key)
                    break
                best=min(options,key=lambda x:x[0])[1]
                trial[page['name'],key]=dict(best,face=face,minimum=low,ceiling=high)
            else:
                solved.update(trial)
                if 'fit' in spec:
                    attrs['font-size']=px
                    del spec['fit']
                print('Uniform',role,px,len(items))
                break
        else:
            raise ValueError('no common authorized size for '+role+'; review boxes or line permission')
    return solved


def verify(doc,png,hits,render):
    with Image.open(png) as im:
        visible=im.convert('RGBA')
    for item in hits:
        if 'uniform' not in item:
            continue
        record=item['uniform']
        without=deepcopy(doc)
        obj=lookup(without,item['id'])
        require(''.join(obj.itertext())==''.join(record['lines']),'caption serialization changed')
        obj.getparent().remove(obj)
        background=raster(without,render)
        l,t,r,b=record['ink']
        region=(l-2,t-2,r+2,b+2)
        colors=background.crop(region).getcolors(1)
        require(colors and colors[0][1][3]==255,'review non-flat background or collision '+item['id'])
        diff=ImageChops.difference(visible.convert('RGB'),background.convert('RGB'))
        box=diff.getbbox()
        require(box and all(abs(x-y)<=1 for x,y in zip(box,record['ink'])) and
                max(v for _,v in diff.getextrema())>=48,'caption contrast or visibility '+item['id'])
        record['actual']=box
