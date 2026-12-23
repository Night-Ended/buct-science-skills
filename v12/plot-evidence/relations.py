"""Paired scatter and stratified descriptive coefficients. Use only for a confirmed mapping."""
import os,math,sys,io,csv,re,json,shutil,sqlite3,hashlib,tempfile,itertools
from pathlib import Path
from collections import Counter, defaultdict
from fractions import Fraction as F
from decimal import Decimal,localcontext
from contract import parse,digest
from source import load
ip=Path('/input')
op=Path('/app/output')
def need(ok,msg):
    if not ok:raise ValueError(msg)
def same(a,b):
    # Retain JSON type distinctions, e.g. true, 1 and 1.0.
    def canonical(v):
        return json.dumps(v,sort_keys=True,allow_nan=False,separators=(',',':'))
    return canonical(a)==canonical(b)
def save(p,obj):
    p.write_text(json.dumps(obj,ensure_ascii=False,allow_nan=False,indent=2)+'\n',encoding='utf8')
def word(s,context):
    need(type(s)is str and 0<len(s)<=150 and s.strip()==s and s.isprintable(),context)
    return s
def quoted(s):
    return '"'+word(s,'empty field').replace('"','""')+'"'
def number(v,where):
    need(type(v)in (str,int,float) and re.fullmatch(r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?',str(v),re.ASCII)and len(str(v))<70,where+' invalid number')
    d=Decimal(str(v));x=float(d)
    need(math.isfinite(x)and(d==0 or 1e-120<=abs(x)<=1e120),where+' numeric range')
    return F(d)
def pearson(rows):
    n=len(rows)
    q=dict(n=n,r=None,reason=None)
    if n<3:
        q['reason']='n < 3'
        return q
    x=sum(t['x'] for t in rows);y=sum(t['y'] for t in rows)
    a=n*sum(t['x']**2 for t in rows)-x*x
    b=n*sum(t['y']**2 for t in rows)-y*y
    ab=n*sum(t['x']*t['y']for t in rows)-x*y
    if not a or not b:
        q['reason']='constant'
        return q
    def dec(f):return Decimal(f.numerator)/Decimal(f.denominator)
    with localcontext()as ctx:
        ctx.prec=45
        q['r']=float(dec(ab)/(dec(a)*dec(b)).sqrt())
    return q
def analysis(p):
    for k in ('source','title','group_label'):word(p[k],k)
    fn=word(p['file'],'file')
    need(Path(fn).name==fn and (ip/fn).resolve().parent==ip,'file outside input')
    axes='xy'
    need(p.get('key_storage','either') in ('text','integer','either'),'key_storage must be text, integer or either')
    need(set(p)-{'key_storage'}==set('source file table key group levels group_label x y title width_mm height_mm point_pt dpi missing'.split()),'unknown or missing mapping field')
    for k in axes:
        need(p[k].get('scale','linear')=='linear' and not set(p[k])-set('scale field label unit limits'.split()),k+' invalid scale or field')
    for k in axes:
        for col in ('label','unit'):word(p[k][col],k+' '+col)
    names=[p['key'],p['group'],p['x']['field'],p['y']['field']]
    need(len({quoted(n).casefold()for n in names})==4,'four distinct columns required')
    groups=p['levels'];missing=p['missing']
    need(isinstance(groups,list)and 1<=len(groups)<=14 and len(set(word(g,'group')for g in groups))==len(groups),'invalid levels')
    need(not any(label.casefold()in ('all rows','pooled') for label in groups),'reserved group name')
    need(type(missing)is list and all(x is None or type(x)in (int,float,str)for x in missing),'missing codes')
    need(all(type(p[k]) in (int,float)for k in ('width_mm','height_mm','point_pt','dpi')),'numeric print dimensions required')
    need(170<=p['width_mm']<=190 and 115<=p['height_mm']<=130 and 300<=p['dpi']<=600 and type(p['dpi'])is int,'requires 170-190 x 115-130 mm and 300-600 dpi')
    need(3<=p['point_pt']<=4,'requires a disc diameter of 3 to 4 pt')
    for v in [p['group_label'],p['title'],p['source'],*groups,*(p[k][c] for k in axes for c in ('label','unit'))]:
        need('  'not in v and all(ch.isascii() or ch in '°³²µ−'for ch in v),'English label or unit with unsupported spacing or glyph '+v)
    # Read the real header first. SQLite may interpret an unrecognised double-quoted name as text.
    defs,_=load(ip/fn,'SELECT name, type, sql FROM sqlite_master WHERE name=?',(p['table'],))
    need(len(defs)==1 and defs[0]['type']=='table' and not re.search(r'CREATE\s+VIRTUAL',defs[0]['sql'],re.I),'not a source table')
    table=quoted(p['table'])
    _,preview=load(ip/fn,'SELECT * FROM '+table+' LIMIT 0')
    for n in names:need(n in preview['columns'],'missing column '+str(n))
    statement='SELECT '+', '.join(map(quoted,names))+' FROM '+table+' ORDER BY '+quoted(names[0])
    rows,info=load(ip/fn,statement)
    need(0<len(rows)<=5000,'supported range 1 to 5000 rows')
    lim={}
    seen=set();data=[];trace=[];floats={k:{}for k in axes};labels={}
    for k in axes:
        lo,hi=[number(v,k+' limit')for v in p[k]['limits']]
        need(float(hi)>float(lo),k+' limits')
        lim[k]=(lo,hi)
    def absent(z):
        return any(type(z)==type(v)and z==v or (type(v)in (int,float)and type(z)in(int,float)and z==v)for v in missing)
    def raw(z):
        return json.dumps(z,ensure_ascii=False,allow_nan=False)
    for row in rows:
        key,g,a,b=(row[n]for n in names)
        need(type(key)in(str,int)and type(g)in(str,int),'missing ID or stratum')
        typ=p.get('key_storage','either')
        need(typ=='either' or type(key) is (str if typ=='text' else int),
             f"{p['table']}.{p['key']} value {key!r}: expected {typ} ID before conversion")
        key=word(str(key),'invalid ID')
        need(key not in seen,'duplicate ID '+key)
        seen.add(key)
        label=str(g)
        kind,first=labels.setdefault(label,(type(g),key))
        need(kind is type(g),f'{first}, {key}: same display label {label!r} but inconsistent group types')
        g=label;need(g in groups,key+' unknown group '+g)
        t=dict(id=key,group=g,raw_x=raw(a),raw_y=raw(b),mark='',same=[],overlap=[])
        trace.append(t)
        vals={};lost=[]
        for k,v in zip(axes,(a,b)):
            if absent(v):
                lost.append(k)
                continue
            z=number(v,key+' '+k)
            lo,hi=lim[k];need(lo<=z<=hi,key+' '+k+' out of limits')
            need(floats[k].setdefault(float(z),z)==z,key+' '+k+' float collision')
            vals[k]=z
        if lost:
            t['status']='missing '+','.join(lost)
            continue
        t['status']='plotted';t['mark']=len(data)+1
        data.append(dict(**vals,row=t))
    need(data,'no complete pairs')
    stats=[dict(group=None,**pearson(data))]+[dict(group=g,**pearson([v for v in data if v['row']['group']==g]))for g in groups]
    return info,lim,data,trace,stats
def arrange(ax,data,d):
    cells=defaultdict(list);places=defaultdict(list);links=0
    for t in data:
        x,y=map(float,(t['x'],t['y']))
        a,b=map(float,ax.transData.transform((x,y)))
        row=t['row'];row['x_pt']=a;row['y_pt']=b
        need(ax.bbox.contains(a-d/2,b-d/2)and ax.bbox.contains(a+d/2,b+d/2),row['id']+' marker clipped by fixed limits')
        u,v=math.floor(a/d),math.floor(b/d)
        for du,dv in itertools.product((-1,0,1),repeat=2):
            for prev in cells[(u+du,v+dv)]:
                other=prev['row']
                if (prev['x'],prev['y'])==(t['x'],t['y']):key='same'
                elif math.hypot(other['x_pt']-a,other['y_pt']-b)<d:
                    need(math.hypot(other['x_pt']-a,other['y_pt']-b)>.001,row['id']+' indistinguishable printed centres vs '+other['id'])
                    key='overlap'
                else:continue
                links+=1
                need(links<=100000,row['id']+' too many overlaps for an explicit ledger')
                row[key].append(other['id']);other[key].append(row['id'])
        cells[(u,v)].append(t)
        places[t['x'],t['y']].append(row['group'])
    return dict(positions=len(places),shared=sum(len(gs)>1 for gs in places.values()),mixed=sum(len(set(gs))>1 for gs in places.values()),coincident_rows=sum(len(gs)for gs in places.values()if len(gs)>1),near_rows=sum(bool(t['row']['overlap'])for t in data),intersections=sum(len(t['row']['overlap'])for t in data)//2)
def rtext(t):
    if t['reason']:return t['reason']
    return format(t['r'],'.3f').replace('-0.000','0.000')

def signed(r):
    return 'undefined' if r is None else 'positive' if r>0 else 'negative' if r<0 else 'zero'
def frame(p):
    W,H=[p[k]*72/25.4 for k in ('width_mm','height_mm')]
    return W,H,(47,67,W-(180*72/25.4-268),H-(120*72/25.4-218))
def scale(ends,axis,span):
    # Decimal step sizes keep the endpoints explicit, including uneven last intervals.
    lo,hi=ends
    gap=hi-lo
    need(1e-8<=float(gap)<=1e9,'choose units suitable for direct numeric labels')
    def legible(values):
        widths=[(6*len(tick_label(z))+2 if axis=='x' else 12)for z in values]
        return all(span*float((b-a)/gap)>(wa+wb)/2+3 for a,b,wa,wb in zip(values,values[1:],widths,widths[1:]))
    unit=F(10)**math.floor(math.log10(float(gap/6)))
    # Prefer equally spaced, round ticks when the exact limits permit.
    for n in (6,5,8,4,7,9,10,11):
        w=gap/n
        if w/F(10)**math.floor(math.log10(float(w))) in (1,2,F(5,2),5)and not lo%w:
            best=[lo+k*w for k in range(n+1)]
            if legible(best):return best
    steps=[unit*x for x in (1,2,F(5,2),5,10,20)]
    for inc in steps:
        if 5*inc<gap*F(3,4):continue
        mid=[k*inc for k in range(math.floor(lo/inc)+1,math.ceil(hi/inc)) if min(hi-k*inc,k*inc-lo)>=inc*F(3,5)]
        if mid and legible([lo]+mid+[hi]):return [lo]+mid+[hi]
    backup=[lo,(lo+hi)/2,hi]
    need(legible(backup),'fixed tick labels would overlap at the specified width')
    return backup
def tick_label(x):
    s=format(Decimal(x.numerator)/Decimal(x.denominator),'f')
    if '.'in s:s=s.rstrip('0').rstrip('.')
    need(len(s)<=10 and F(s)==x,'tick label cannot show the exact value, please revise units')
    return s
def reference(p):
    contents=(ip/'dictionary.md').read_text(encoding='utf-8-sig')
    # A single explicit DOI is shown verbatim as a dictionary reference, not inferred from the file.
    refs=re.findall(r'\bDOI\s+10\.[0-9]{4,9}/[A-Za-z0-9_/-]+(?=\s|,|。|$)',contents)
    if len(refs)==1 and len(refs[0])<34 and len(re.findall(r'10\.[0-9]{4,9}/',contents))==1:
        return refs[0]
    return 'Record IDs in ledger.csv'
def overview(stats):
    labels=defaultdict(list)
    for t in stats[1:]:labels[signed(t['r'])].append(t['group'])
    return {k:labels[k]for k in ('positive','negative','zero','undefined')if labels[k]}
def prose(stats):
    def names(v):
        return v[0] if len(v)==1 else ', '.join(v[:-1])+' and '+v[-1]
    cats=overview(stats)
    parts=[]
    overall=signed(stats[0]['r'])
    def in_group(labels):
        return ('group ' if len(labels)==1 else 'groups ')+names(labels)
    same=cats.pop(overall,[])
    if same and overall!='undefined':
        parts.append('The correlation is '+overall+' overall and in '+in_group(same)+'.')
    else:
        parts.append('The pooled correlation is '+overall+'.')
        if same:cats['undefined']=same
    for label,v in cats.items():
        parts.append('It is '+label+' in '+in_group(v)+'.')
    return ' '.join(parts)
def plot(p,lim,data,stats,folder,total):
    os.environ['SOURCE_DATE_EPOCH']='946684800'
    import matplotlib as mpl
    mpl.use('Agg')
    from matplotlib import pyplot as plt
    from matplotlib.lines import Line2D
    import warnings
    warnings.filterwarnings('error',message='Glyph .*missing.*')
    mpl.rcParams.update({'svg.fonttype':'none','svg.hashsalt':'paired-geometry','pdf.fonttype':42,'text.parse_math':False,'font.family':'DejaVu Sans','axes.formatter.useoffset':False,'axes.unicode_minus':False})
    W,H,(x0,y0,dx,dy)=frame(p)
    ink,mid,light,blue='#192f40','#3c5665','#d5e0e5','#0c6588'
    fig=plt.figure(figsize=(W/72,H/72),dpi=72)
    ax=fig.add_axes([x0/W,y0/H,dx/W,dy/H])
    ax.set_axisbelow(True)
    ax.grid(lw=.42,color=light)
    for s,sp in ax.spines.items():
        sp.set_visible(s in ('bottom','left'));sp.set_linewidth(.65);sp.set_color(mid)
    for k,axis in zip('xy',(ax.xaxis,ax.yaxis)):
        ticks=scale(lim[k],k,dx if k=='x'else dy);axis.set_ticks([float(x)for x in ticks],labels=[tick_label(x)for x in ticks])
        axis.set_label_text(p[k]['label']+' ('+p[k]['unit']+')',fontsize=9,color=ink)
        axis.labelpad=6
    ax.set_xlim(*map(float,lim['x']));ax.set_ylim(*map(float,lim['y']))
    ax.tick_params(labelsize=8,colors=mid,width=.55,length=3)
    d=p['point_pt'];counts=arrange(ax,data,d)
    def dots(part):
        return ax.scatter([float(a['x'])for a in part],[float(a['y'])for a in part],s=d*d,marker='o',linewidths=0,color=blue,zorder=4)
    cloud=dots(data);cloud.set_gid('observation-marks')
    def text(x,y,label,size=9,color=ink,bold=False,right=False,serif=False):
        return fig.text(x/W,y/H,str(label),va='center',ha='right'if right else'left',fontsize=size,color=color,fontweight='bold'if bold else'normal',fontfamily='DejaVu Serif'if serif else'DejaVu Sans')
    def rule(a,b,y,color=light):
        fig.add_artist(Line2D([a/W,b/W],[y/H,y/H],transform=fig.transFigure,color=color,linewidth=.6))
    text(15,H-19,p['title'],14,ink,True,False,True)
    text(W-15,H-19,p['source'],8.6,blue,True,True)
    rule(15,W-15,H-36,ink)
    left,right,cnt=W-175,W-15,W-82
    top=H-65
    text(left,top+9,p['group_label'],8.4,mid,True)
    text(cnt,top+9,'n',8.4,mid,True,True)
    text(right,top+9,'Pearson r',8.4,mid,True,True)
    rule(left,right,top,mid)
    delta=min(17,(top-60)/len(stats))
    need(delta>=12.5,'too many rows at this page height')
    size=8.6 if delta>=15 else 8
    for i,t in enumerate(stats):
        y=top-(i+.5)*delta;col=blue if not i else ink
        text(left,y,t['group']if i else 'Pooled',size,col,not i)
        text(cnt,y,t['n'],size,col,not i,True)
        text(right,y,rtext(t),size,mid if t['reason']else col,not i,True)
        rule(left,right,top-(i+1)*delta,light if i+1<len(stats)else mid)
    y=top-delta*len(stats)-17
    def width(msg):
        from matplotlib.font_manager import FontProperties
        return fig.canvas.get_renderer().get_text_width_height_descent(msg,FontProperties(family='DejaVu Sans',size=8.4),False)[0]
    def wrap(msg):
        lines=[];s=''
        for word in msg.split():
            ext=(s+' '+word).strip()
            if s and width(ext)>right-left-5:lines.append(s);s=word
            else:s=ext
        if s:lines.append(s)
        return lines
    n=counts['intersections']
    shared=counts['shared']
    desc=('Each centre is distinct.' if not shared else
          f"{counts['coincident_rows']:,} records share "+('one centre.'if shared==1 else f"{shared:,} centres."))
    collisions=('No other dots overlap.' if not n else
                ('One pair overlaps' if n==1 else f'{n:,} pairs overlap')+' at distinct centres.')
    notes=[('Direction by group',prose(stats)),('Overlapping dots',desc+' '+collisions+' See ledger.csv for IDs.')]
    for label,note in notes:
        lines=wrap(note)
        if y-12*len(lines)-4<48:continue  # full text remains in the caption
        text(left,y,label,9.5,ink,True,False,True)
        for line in lines:
            y-=12;text(left,y,line,8.4)
        y-=20
    rule(15,W-15,31,ink)
    text(15,16,f"{len(data):,} of {total:,} complete   /   {counts['positions']:,} positions",8.2,mid)
    text(right,16,reference(p),8.2,mid,False,True)
    fig.canvas.draw()
    renderer=fig.canvas.get_renderer()
    boxes=[]
    for t in fig.texts+[ax.xaxis.label,ax.yaxis.label,*ax.get_xticklabels(),*ax.get_yticklabels()]:
        q=t.get_window_extent(renderer)
        need(2<=q.x0 and 2<=q.y0 and q.x1<=W-2 and q.y1<=H-2,'label exceeds canvas '+t.get_text())
        for z,a in boxes:need(not q.overlaps(z),'labels overlap '+a+' / '+t.get_text())
        boxes.append((q,t.get_text()))
    for ext in ('svg','png'):
        fig.savefig(folder/('plot.'+ext),dpi=p['dpi'])
    if len(data)>16:
        cloud.remove()
        for first in range(0,len(data),16):dots(data[first:first+16])
    fig.savefig(folder/'plot.pdf',dpi=p['dpi'])
    plt.close(fig)
    return counts

def read_labels(svg,page,p,stats,total,counts):
    texts=[''.join(e.itertext()) for e in svg.findall('.//{*}text')]
    W,H,(x,y,dx,dy)=frame(p)
    spans=[s for b in page.get_text('dict')['blocks']for l in b.get('lines',[])for s in l['spans']if s['text'].strip()]
    pts=[s['text'].strip()for s in spans]
    need(all(s['size']>=7.999 and 0<s['bbox'][0]<s['bbox'][2]<W and 0<s['bbox'][1]<s['bbox'][3]<H for s in spans),'PDF text outside page or too small')
    for a,b in itertools.combinations(spans,2):
        r,t=a['bbox'],b['bbox']
        need(min(r[2],t[2])-max(r[0],t[0])<.05 or min(r[3],t[3])-max(r[1],t[1])<.05,'PDF text collision '+a['text']+' / '+b['text'])
    # Compare literal printed strings as a multiset and verify the table positions separately.
    need(Counter(texts)==Counter(pts),'PDF/SVG text differs')
    for v in [p['title'],p['source'],reference(p),p['group_label'],'Pearson r',f"{stats[0]['n']:,} of {total:,} complete   /   {counts['positions']:,} positions"]:
        need(v in texts,'missing printed label '+v)
    nodes=[(float(t.get('x')),float(t.get('y')),''.join(t.itertext()))for t in svg.findall('.//{*}text') if t.get('x') is not None and t.get('y') is not None]
    note='Direction by group'
    if note in texts:
        need(prose(stats)in ' '.join(t for a,b,t in sorted(nodes,key=lambda u:u[1])if a>=W-176),'SVG group note')
        body=' '.join(s['text'].strip()for s in sorted(spans,key=lambda s:s['origin'][1])if s['bbox'][0]>=W-176)
        need(prose(stats)in body,'PDF group note')
    delta=min(17,(H-125)/len(stats))
    for j,t in enumerate(stats):
        center=65+(j+.5)*delta
        line=[s['text'].strip()for s in sorted(spans,key=lambda e:e['bbox'][0])if s['bbox'][0]>W-176 and abs(s['origin'][1]-center)<4.5]
        cells=[t['group']if j else 'Pooled',str(t['n']),rtext(t)]
        need(line==cells,'PDF row '+str(j)+' disagrees with statistics')
        svg_cells=sorted((a,v)for a,b,v in nodes if a>W-176 and abs(b-center)<4.5)
        need([v for a,v in svg_cells]==cells and all(abs(a-off)<.0001 for (a,_),off in zip(svg_cells,(W-175,W-82,W-15))),'SVG table position or value')

    steps={}
    for k in 'xy':
        label=p[k]['label']+' ('+p[k]['unit']+')'
        need(label in texts,'axis title or unit '+k)
        lo,hi=[number(v,k+' limit')for v in p[k]['limits']]
        nodes=[v for v in svg.iter()if re.fullmatch(k+'tick_[0-9]+',v.get('id',''))]
        ticks=[]
        for item in nodes:
            raw=item.find('.//{*}text').text
            v=number(raw,k+' tick');u=item.find('.//{*}use')
            pos=float(u.get(k))if k=='x'else H-float(u.get(k))
            want=(x if k=='x'else y)+float((v-lo)/(hi-lo))*(dx if k=='x'else dy)
            need(abs(pos-want)<.00001 and lo<=v<=hi,'tick label disagrees with position')
            label_node=item.find('.//{*}text')
            need(label_node.get(k) is not None and abs(float(label_node.get(k))-float(u.get(k)))<(0.01 if k=='x'else 4),'SVG tick baseline')
            # MuPDF uses a top-left coordinate system. Tick text is aligned to the physical scale.
            center=pos if k=='x'else H-pos
            def matches(s):
                a,b,c,e=s['bbox']
                return (s['text'].strip()==raw and ((abs((a+c)/2-center)<.7 and abs(b-(H-y))<12)
                        if k=='x' else (abs((b+e)/2-center)<1.6 and abs(c-x)<12)))
            need(any(matches(s)for s in spans),k+' PDF tick label or position '+raw)
            ticks.append(v)
        need(len(ticks)>=3 and lo==ticks[0]<ticks[-1]==hi and sorted(set(ticks))==ticks,'axis endpoints or order '+k)
        steps[k]=[str(t)for t in ticks]
    return dict(direction_visible=note in texts,ticks=steps,printed_rows=len(stats),min_font_pt=min(s['size']for s in spans),signs=overview(stats))

def check_graph(folder,data,p,stats,total,counts):
    import fitz,matplotlib,PIL,platform
    import xml.etree.ElementTree as xml
    from PIL import Image
    svg=xml.parse(folder/'plot.svg').getroot()
    marker=svg.find(".//{*}g[@id='observation-marks']")
    need(marker is not None,'no SVG point layer')
    pts=marker.findall('.//{*}use')
    need(len(pts)==len(data),'SVG point count')
    shape=marker.find('.//{*}path')
    need(shape is not None and all(u.get('{http://www.w3.org/1999/xlink}href')=='#'+shape.get('id')for u in pts),'incorrect point symbol')
    need(not any(u.get('transform')for u in marker.iter()),'transformed SVG point')
    radius=p['point_pt']/2
    vals=list(map(float,re.findall(r'[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?',shape.get('d'))))
    for arr in [vals[::2],vals[1::2]]:
        need(abs(max(arr)-radius)<1e-5 and abs(min(arr)+radius)<1e-5,'SVG diameter')
    width,height=[p[k]*72/25.4 for k in ('width_mm','height_mm')]
    with fitz.open(folder/'plot.pdf')as pdf,Image.open(folder/'plot.png')as png:
        need(len(pdf)==1 and abs(pdf[0].rect.width-width)<.001 and abs(pdf[0].rect.height-height)<.001,'PDF extent')
        lettering=read_labels(svg,pdf[0],p,stats,total,counts)
        fonts=pdf[0].get_fonts()
        need(fonts and all(pdf.extract_font(f[0])[-1]for f in fonts),'PDF font not embedded')
        dpi=p['dpi']
        need(all(abs(x-dpi)<.1 for x in png.info['dpi'])and abs(png.width-width*dpi/72)<1 and abs(png.height-height*dpi/72)<1,'PNG extent')
        marks=[g for g in pdf[0].get_drawings()if g.get('fill')and any(it[0]=='c'for it in g['items'])]
        need(len(marks)==len(data),'PDF point count')
        def style(v):
            return dict(item.strip().split(': ',1)for item in v.split(';')if ': 'in item)
        need(all(style(u.get('style','')).get('fill')=='#0c6588'and 'opacity'not in u.get('style','')for u in pts),'SVG disc ink')
        need(all(g['fill_opacity']==1 and max(abs(x-y/255)for x,y in zip(g['fill'],(12,101,136)))<1e-5 for g in marks),'PDF disc ink')
        dist=vector_error=0
        measured={t['row']['id']:(t['row']['x_pt'],t['row']['y_pt'])for t in data}
        isolated=hidden=0
        for t,u,g in zip(data,pts,marks):
            row=t['row'];label=row['id']
            a=row['x_pt'];b=height-row['y_pt']
            rc=g['rect']
            need(abs(rc.width-2*radius)<.0002 and abs(rc.height-2*radius)<.0002,label+' PDF diameter')
            # Chained PDF transforms lose precision in single-precision readers.
            # Keep SVG and PDF limits separate, each below half our minimum centre separation.
            svg_error=math.dist((a,b),(float(u.get('x')),float(u.get('y'))))
            err=math.dist((a,b),((rc.x0+rc.x1)/2,(rc.y0+rc.y1)/2))
            need(svg_error<.000002 and err<.0004,label+' inconsistent print or SVG centre')
            dist=max(dist,err);vector_error=max(vector_error,svg_error)
            if not row['same']and not row['overlap']:isolated+=1
            if row['same']or any(math.dist(measured[label],measured[other])<radius for other in row['overlap']):hidden+=1
            rgb=png.getpixel((round(a*dpi/72),round(b*dpi/72)))
            need(tuple(rgb[:3])==(12,101,136),label+' PNG centre ink not found')
    return dict(n=len(pts),max_error_pt=dist,max_svg_error_pt=vector_error,
                png={'centres_with_ink':len(data),'isolated':isolated,'centre_covered_by_another_disc':hidden,
                     'interpretation':'Pixels confirm ink coverage only. Repeated and overlapping marks are counted from SVG and PDF.'},
                labels=lettering,versions=dict(python=platform.python_version(),matplotlib=matplotlib.__version__,mupdf=fitz.VersionBind,pillow=PIL.__version__))

def approval(p):
    # Reuse an operator's explicit column selection only for the same instructions.
    c=parse(ip/'case.json')
    return dict(mapping=p,task_sha256=digest(ip/'task.md'),
                dictionary_sha256=digest(ip/'dictionary.md'),contract=c['output_contract'])

def read_mapping(arg):
    supplied=ip/'mapping.json'
    attached=Path(__file__).with_name('approved.json')
    need(not supplied.is_symlink() and not attached.is_symlink(),'mapping symlinks are not supported')
    # A change of scope requires a new review, never fallback to a stale sidecar.
    need(sum([supplied.exists(),attached.exists(),arg is not None])==1,
         'choose exactly one approved mapping: input mapping.json, --mapping or delivered approved.json')
    if arg is not None:
        need(not arg.is_symlink() and arg.is_file(),'expected a regular mapping file')
        return parse(arg)
    if supplied.exists():
        need(not supplied.is_symlink() and supplied.is_file(),'input mapping is not a regular file')
        return parse(supplied)
    need(not attached.is_symlink() and attached.is_file(),'invalid attached approval')
    checked=parse(attached)
    p=checked['mapping']
    need(same(checked,approval(p)),'task, dictionary or output contract changed; review the field mapping again')
    return p

def identity(p):
    original=['task.md','case.json','dictionary.md',p['file']]
    if (ip/'mapping.json').exists():original.append('mapping.json')
    return {k:digest(ip/k)for k in original}

def contrast(data):
    # Within and between cross-products on the same complete pairs; never
    # average group correlations. Units are the product of the axis units.
    groups=defaultdict(list)
    for t in data:
        groups[t['row']['group']].append(t)
    def means(items):
        return (sum(t[k] for t in items)/len(items) for k in 'xy')
    mx,my=means(data)
    total=sum((t['x']-mx)*(t['y']-my) for t in data)
    within=between=F(0)
    for samples in groups.values():
        ax,ay=means(samples)
        within+=sum((t['x']-ax)*(t['y']-ay) for t in samples)
        between+=len(samples)*(ax-mx)*(ay-my)
    need(total==within+between,'within and between cross-products do not reconcile')
    return dict(within=str(within),between=str(between),total=str(total),
                definition='Sums of centred cross-products on complete pairs in x units times y units. Between uses group sizes.')

def direction(stats,parts):
    overall=stats[0]['r']
    groups=[s['r'] for s in stats[1:] if s['r'] is not None]
    def sign(z):return 'positive' if z>0 else 'negative' if z<0 else 'zero'
    if overall is None or not groups:
        return 'There is no estimable comparison of pooled and within-group directions.'
    if all(z*overall<0 for z in groups):
        why=''
        within,between=F(parts['within']),F(parts['between'])
        if within*between<0 and abs(between)>abs(within):
            why=(' For the complete pairs, the between-group contribution to the pooled cross-product '
                 'outweighs the opposing within-group contribution. This is a descriptive decomposition.')
        return (f'The pooled correlation is {sign(overall)}. The overall sign is opposite to every '
                f'estimable within-group sign ({sign(groups[0])}). The pooled direction cannot represent these groups.'+why)
    if all(sign(z)==sign(overall) for z in groups):
        return (f'The pooled and all estimable within-group coefficients have the same sign ({sign(overall)}). '
                'Agreement in direction does not establish equal strength.')
    return (f'The pooled coefficient is {sign(overall)}. Its sign does not describe every estimable group. '
            'Compare the rows separately.')

paths=dict(figure='plot.png',vector='plot.svg',print_file='plot.pdf',trace='ledger.csv',caption='caption.txt',script='relations.py',qa='qa.json',statistics='statistics.json')
def compatible(c,p):
    spec=c['output_contract']
    need(set(identity(p))==set(f.name for f in ip.iterdir()),'inspect all additional input materials before proceeding')
    fields=set(paths)|set('case_id status sources change_log uncertainty'.split())
    need(isinstance(spec,(dict,list))and all(type(v)is str for v in spec)
         and len(spec)==len(set(spec)) and set(spec)in (fields,fields-{'statistics'}),
         'verify the complete output_contract list including unique file fields')
    need(type(c['case_id'])in (int,str)and str(c['case_id']).strip(),'case_id required')
    if 'input_files'in c:
        originals=c['input_files']
        need(isinstance(originals,list)and all(type(t)is str for t in originals)
             and len(originals)==len(set(originals))and set(originals)==set(identity(p))-{'case.json'},
             'input_files differs from the selected source files')
    if isinstance(spec,dict):
        types=dict(case_id='integer' if type(c['case_id'])is int else 'string',
                   status='string',sources='object',change_log='array',uncertainty='array')
        examples=dict(case_id=c['case_id'],status='complete',**paths)
        for k,v in spec.items():
            need(type(v)is dict and set(v)<={'type','required','enum','value'} and v.get('type')==types.get(k,'path')
                 and type(v.get('required',True))is bool,'unsupported specification for '+k)
            if 'value'in v:
                need(k in examples and type(v['value'])is type(examples[k]) and v['value']==examples[k],'incorrect required value '+k)
            if 'enum'in v:
                need(k in examples and isinstance(v['enum'],list)
                     and all(type(s)is type(examples[k])for s in v['enum']) and examples[k]in v['enum'],'unsupported choices '+k)

def check_all(folder,c,p,compare=None):
    rr=parse(folder/'result.json')
    need(same(rr['case_id'],c['case_id'])and rr['status']=='complete','not a complete result')
    need(set(c['output_contract'])==set(rr)and all(rr.get(k)==v for k,v in paths.items() if k in rr),'manifest fields')
    qa=parse(folder/'qa.json')
    need(rr['sources']==qa['input']==identity(p),'inputs changed')
    required=(set(paths.values())-{'qa.json'})|{'source.py','contract.py'}
    if not (ip/'mapping.json').exists():
        required.add('approved.json')
        need(same(parse(folder/'approved.json'),approval(p)),'mapping or approval mismatch')
    need(set(qa['sha256'])==required,'digest keys')
    need(all(f.is_file()and not f.is_symlink()for f in folder.iterdir()),'expected regular delivery files only')
    need({p.name for p in folder.iterdir()}==required|{'qa.json','result.json'},'unexpected output. Keep run logs separate from the deliverable')

    for name in required:
        f=folder/name
        need(not f.is_symlink()and f.is_file() and f.stat().st_size and digest(f)==qa['sha256'][name],name+' missing or changed')
    if compare is not None:
        need(qa['input']==compare['input']and qa['sha256']==compare['sha256'],'replay differs from supplied reference')
    info,lim,data,trace,stats=analysis(p)
    need(same(parse(folder/'statistics.json'),stats) and info['sql']==qa['read']['sql'],'statistics or query changed')
    need(rr['sources']==qa['input']and qa['read']['sha256']==info['sha256'],'database identity')
    need(qa['cross_products']==contrast(data),'group decomposition mismatch')
    need(qa['observations']==len(data)and qa['total']==len(trace),'record counts')
    with (folder/'ledger.csv').open()as handle:
        tab=list(csv.DictReader(handle))
    need(len(tab)==len(trace),'ledger length')
    for a,b in zip(trace,tab):
        need(all(str(a[k])==b[k]for k in ['id','group','status','raw_x','raw_y','mark']),'ledger record mismatch')
    from matplotlib.figure import Figure
    W,H,(x0,y0,dx,dy)=frame(p)
    fig=Figure(figsize=(W/72,H/72),dpi=72)
    ax=fig.add_axes([x0/W,y0/H,dx/W,dy/H])
    ax.set_xlim(*map(float,lim['x']));ax.set_ylim(*map(float,lim['y']))
    need(arrange(ax,data,p['point_pt'])==qa['summary'],'overlap summary')
    for a,b in zip(trace,tab):
        for k in ('same','overlap'):
            need(a[k]==json.loads(b[k]),'incorrect overlap list for '+a['id'])
        for k in ('x_pt','y_pt'):
            need(a.get(k,'')==('' if not b[k] else float(b[k])),'incorrect centre for '+a['id'])
    need(check_graph(folder,data,p,stats,len(trace),qa['summary'])==qa['check'],'artifact check changed')

def generate(p,c,dir):
    info,lim,data,trace,stats=analysis(p)
    ct=plot(p,lim,data,stats,dir,len(trace))
    seen=check_graph(dir,data,p,stats,len(trace),ct)
    legend='Each dot is one complete row at its original coordinates, with no jitter or fit. Both axes are linear. Identical positions overprint. Nearby dots can also overlap. Both conditions can affect the same record. Neither darkness nor the number of visible dots measures the sample size.'
    n=len(data)
    axes=' and '.join(p[k]['label']+' ('+p[k]['unit']+')' for k in 'xy')
    parts=contrast(data)
    report=(f"{p['title']}. {p['source']}. The axes show {axes}, respectively. "
            f"{n} of {len(trace)} rows have both measurements. Missing pairs are excluded throughout. "
            f"{ct['positions']} distinct positions, {ct['mixed']} shared across groups. "
            f"{ct['intersections']} overlapping pairs at different locations. {legend} "
            f"The table gives descriptive Pearson correlations by {p['group_label']} and pooled across rows. "
            "No independence, significance or causal inference is assumed. With fewer than three pairs "
            "or a constant variable the coefficient is omitted. The pooled estimate is not a within-group effect. "
            +direction(stats,parts))
    def item(t):
        name=t['group']if t['group'] is not None else 'Pooled'
        v=('r = '+rtext(t)+', '+signed(t['r']))if not t['reason']else ('r undefined, '+t['reason'])
        return f"{name} (n = {t['n']}, {v})"
    report+='\n\n'+'. '.join(map(item,stats))+'. Signs use unrounded values.'
    if any(t['r'] and abs(t['r'])<.0005 for t in stats):
        report+=' At least one nonzero coefficient rounds to 0.000.'

    report+=" The dots share one colour. Group membership is available by row ID in ledger.csv."
    if reference(p).startswith('DOI '):report+=' '+reference(p)+'.'

    if not (ip/'mapping.json').exists():
        save(dir/'approved.json',approval(p))
    (dir/'caption.txt').write_text(report+'\n')
    save(dir/'statistics.json',stats)
    keys=['id','group','raw_x','raw_y','status','mark','x_pt','y_pt','same','overlap']
    with (dir/'ledger.csv').open('w',newline='')as h:
        w=csv.DictWriter(h,fieldnames=keys);w.writeheader()
        for r in trace:w.writerow({k:json.dumps(v,ensure_ascii=False)if isinstance(v,list)else v for k,v in r.items()})
    for name in ('relations.py','source.py','contract.py'):
        shutil.copyfile(Path(__file__).with_name(name),dir/name)
    inputs=identity(p)
    save(dir/'qa.json',dict(cross_products=parts,observations=n,total=len(trace),input=inputs,check=seen,read=info,summary=ct,point_pt=p['point_pt'],coordinates='pt from lower left; mark in painting order starts at one',sha256={f.name:digest(f)for f in sorted(dir.iterdir())}))
    result=dict(case_id=c['case_id'],status='complete',sources=inputs,change_log=['Read specified columns, retained input IDs. Excluded incomplete pairs from the plot and correlations only.'],uncertainty=[legend,'Descriptive only. Independence not established.'],figure='plot.png',vector='plot.svg',print_file='plot.pdf',trace='ledger.csv',caption='caption.txt',script='relations.py',qa='qa.json',statistics='statistics.json')
    need(set(c['output_contract'])<=set(result),'unsupported output field')
    save(dir/'result.json',{k:v for k,v in result.items()if k in c['output_contract']})
def main():
    global ip,op
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument('--input',type=Path,default=ip)
    parser.add_argument('--output',type=Path,default=op)
    parser.add_argument('--against',type=Path)
    parser.add_argument('--mapping',type=Path,help='reviewed field assignment for sources without mapping.json')
    parser.add_argument('--check',action='store_true')
    args=parser.parse_args()
    ip,op=args.input.resolve(),args.output.resolve()
    need(ip!=op and ip not in op.parents,'source is read only')
    op.mkdir(exist_ok=True,parents=True)
    c={}; data_file=None
    if not args.check:need(not list(op.iterdir()),'use an empty output directory')
    try:
        casefile=ip/'case.json'
        need(not casefile.is_symlink() and casefile.is_file(),'case.json must be a regular local file')
        case=parse(casefile)
        need(type(case) is dict and 'case_id' in case,'invalid case.json')
        c=case
        need(all(not f.is_symlink() and f.is_file()for f in ip.iterdir()),'only a flat static input snapshot is supported')
        for name in ('task.md','dictionary.md'):
            f=ip/name
            need(not f.is_symlink() and f.is_file(),name+' must be a regular local file')
        p=read_mapping(args.mapping)
        need(type(p) is dict,'mapping must be an object')
        need(isinstance(p.get('file'),str) and p['file'] not in ('','.', '..'),'invalid database file name')
        need(Path(p['file']).name==p['file'],'outside input')
        db=ip/p['file']
        need(not db.is_symlink() and db.is_file(),'expected a regular database')
        need(db.resolve().parent==ip,'outside input')
        data_file=p['file']
        compatible(c,p)

        ref=parse(args.against)if args.against else None
        if args.against is not None:
            need(type(ref)is dict and type(ref.get('input'))is dict and type(ref.get('sha256'))is dict and bool(ref['sha256']),'invalid replay reference')
            need(identity(p)==ref['input'],'replay source changed')
        if args.check:
            check_all(op,c,p,ref)
            # Supplied hashes alone cannot prove that styling or table labels survived.
            # Repeat from source in a separate workspace with this installation.
            with tempfile.TemporaryDirectory()as wd:
                replay=Path(wd)
                generate(p,c,replay)
                need(same(parse(replay/'result.json'),parse(op/'result.json')),'different result on replay')
                # Compare metadata as objects. Insignificant whitespace in the
                # manifest is allowed, while every delivered artifact must match.
                for item in sorted(replay.iterdir()):
                    if item.name not in ('qa.json','result.json'):
                        need(digest(item)==digest(op/item.name),'different on clean replay: '+item.name)
                need(same(parse(replay/'qa.json'),parse(op/'qa.json')),'verification metadata changed')
            print('files, inputs, plotted marks and clean replay verified')
            return
        with tempfile.TemporaryDirectory()as wd:
            d=Path(wd);generate(p,c,d)
            check_all(d,c,p,ref)
            need(same(parse(ip/'case.json'),c) and same(read_mapping(args.mapping),p),'input or mapping changed during work')
            for f in d.iterdir():
                if f.name!='result.json':shutil.copyfile(f,op/f.name)
            shutil.copyfile(d/'result.json',op/'result.json')
    except (ValueError,KeyError,TypeError,sqlite3.Error,ArithmeticError,OSError,UserWarning,AttributeError)as exc:
        if args.check:raise SystemExit('verification failed: '+str(exc))
        hashes={}
        if not data_file:
            candidates=[t.name for t in ip.iterdir()if not t.is_symlink()and t.is_file()and t.suffix.lower()in ('.db','.sqlite','.sqlite3')]
            if len(candidates)==1:data_file=candidates[0]
        for name in ('task.md','dictionary.md','case.json','mapping.json',data_file):
            if name:
                try:
                    f=ip/name
                    if not f.is_symlink() and f.is_file():
                        hashes[name]=digest(f)
                except OSError:
                    pass
        result=dict(case_id=c.get('case_id'),status='blocked',issues=[dict(location='mapping or source row',reason=str(exc))],sources=hashes,change_log=[],uncertainty=['No verified figure issued.'])
        missing=c.get('output_contract',[])
        result.update({k:None for k in paths if isinstance(missing,(list,dict))and k in missing})
        save(op/'result.json',result)
        raise SystemExit(2)
if __name__=='__main__':main()
