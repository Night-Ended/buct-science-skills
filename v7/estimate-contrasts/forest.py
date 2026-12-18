"""Editable effect plot with a single physical axis, including zero and all marginal CIs."""
from html import escape
from math import isfinite, log10, floor, ceil
from unicodedata import east_asian_width
from xml.etree import ElementTree as ET
from pathlib import PurePosixPath
import re
def render(out,summary,filename='forest.svg'):
    fp=PurePosixPath(filename)
    if fp.is_absolute() or '..' in fp.parts or str(fp)!=filename or not re.fullmatch(r'[\w./-]+\.svg',filename) or fp.parts[0]=='replay':
        raise ValueError('choose a relative SVG name outside replay/')
    dest=out/fp
    if dest.exists():raise ValueError('figure collision')
    rows=summary['rows'];unit=summary['unit']
    def label(r):
        e=r['estimate']
        return f"{r['left']} − {r['right']}   (n={e['A']['n']}, n={e['B']['n']})"
    def fmt(v):return f'{v:.6g}'
    title=f"{summary['metric']} ({unit})     •     {100*(1-summary['alpha']):g}% marginal CI"
    def span(value):
        return sum(18 if east_asian_width(t) in ('W','F') else 13 if t in 'WwMm@#%&' else 10 for t in value)
    width=max(274,max([span(label(r)) for r in rows]+[0])+54)
    left=width;right=width+452;w=right+390
    title_lines=[];line=''
    for char in title:
        if line and span(line+char)*1.34>w-58:
            idx=line.rfind(' ')
            if idx>len(line)//2:
                title_lines.append(line[:idx]);line=line[idx+1:]
            else:title_lines.append(line);line=''
        line+=char
    title_lines.append(line)
    dy=30*(len(title_lines)-1)
    bottom=94+dy+max(1,len(rows))*65
    raw=[v for r in rows for v in r['estimate'].get('ci') or []]
    if not all(map(isfinite,raw)):raise ValueError('invalid interval')
    lo=min([0.0]+raw);hi=max([0.0]+raw);pad=(hi-lo)/14
    if raw and (not isfinite(pad) or not pad):raise ValueError('axis requires rescaling')
    if raw:
        # A readable tick grid with four equally spaced intervals that enclose zero.
        order=10.**floor(log10((hi-lo)/4))
        for scale in (1.,1.25,1.5,2.,2.5,3.,4.,5.,6.,7.5,8.,10.,12.5,15.,20.):
            step=order*scale
            if not step or not isfinite(step):continue
            a,b=min(-1,floor(lo/step)),max(1,ceil(hi/step))
            if b-a<=4:
                a-=max(0,(4-(b-a))//2)
                lo=a*step;hi=(a+4)*step
                break
        else:raise ValueError("rescale the measurement axis")
        if not isfinite(hi-lo) or hi<=lo:raise ValueError("check measurement scale")
    def pos(v):return left+(v-lo)/(hi-lo)*(right-left)
    xml=[f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {bottom+86}" width="{min(w,752)}" height="{min(w,752)*(bottom+86)/w:.5f}" font-family="sans-serif" fill="#153047">',
         '<title>'+escape(title)+'</title>',f'<rect x="0" y="0" width="{w}" height="{bottom+86}" fill="#ffffff"/>',
         f'<rect x="0" y="{48+dy}" width="{w}" height="37" fill="#eaf3f6"/>']
    def text(x,y,value,anchor='start',size=16):
        xml.append(f'<text x="{x:.7f}" y="{y}" font-size="{size}" text-anchor="{anchor}">{escape(str(value))}</text>')
    def line(a,b,c,d,style):
        xml.append(f'<line x1="{a:.7f}" y1="{b}" x2="{c:.7f}" y2="{d}" {style}/>')
    for i,t in enumerate(title_lines):text(25,34+30*i,t,size=21)
    text(25,72+dy,'Left − right • effective n')
    if raw:
        text(right+22,72+dy,'Mean difference [marginal interval]')
        line(left,bottom,right,bottom,'stroke="#375367"')
        for j in range(5):
            x=left+(right-left)*j/4;v=lo+(hi-lo)*j/4
            line(x,bottom,x,bottom+6,'stroke="#375367"')
            text(x,bottom+26,fmt((a+j)*step),'middle',14)
        z=pos(0);line(z,87+dy,z,bottom,'id="zero" stroke="#9d5239" stroke-width="1.8" stroke-dasharray="5 4"')
        text(z,72+dy,'0','middle',15)
        text((left+right)/2,bottom+60,'Mean difference ('+unit+')','middle',17)
    else:text(25,bottom+26,'Inference withheld. See report for the records requiring review.')
    for j,r in enumerate(rows):
        y=117+dy+j*65;e=r['estimate'];xml.append(f'<g id="contrast-{j+1}">')
        text(25,y+6,label(r))
        if e.get('ci') is None:text(right+20,y+6,'Inference withheld')
        else:
            a,b=e['ci'];v=e['effect'];assert a<=v<=b and lo<=a<=b<=hi
            line(pos(a),y,pos(b),y,'class="ci" stroke="#00736f" stroke-width="3"')
            for z in (pos(a),pos(b)):line(z,y-9,z,y+9,'stroke="#00736f" stroke-width="2"')
            xml.append(f'<circle class="estimate" cx="{pos(v):.7f}" cy="{y}" r="6" fill="#004844"/>')
            text(right+20,y+6,f'{fmt(v)} [{fmt(a)}, {fmt(b)}]')
        xml.append('</g>')
    if not rows:text(25,123+dy,'No estimates • resolve source identity first')
    xml.append('</svg>');body='\n'.join(xml)+'\n';ET.fromstring(body)
    dest.parent.mkdir(parents=True,exist_ok=True);dest.write_text(body,encoding='utf8')
    return filename
