"""Optional supplementary group views, gated by a checked work order."""
import csv, json, math, statistics, tempfile, warnings, shutil
from pathlib import Path
from xml.etree import ElementTree as ET
import numpy as np
from contract import parse
from intervals import category_kind, measurement, DOT_PT, MODES, _pair_counts, plt, ticker, t, verify_svg
from pdftext import save_pdf
from PIL import Image

PITCH = 4.10

def read(p):
    return parse(p)

def table(p):
    with p.open(newline='',encoding='utf8') as f:
        return list(csv.reader(f))[1:]

def check(ok, message):
    if not ok: raise ValueError(message)

def axis(meta, value):
    low, high = meta['limits']
    f = math.log10 if meta['scale']=='log' else float
    return (f(high)-f(float(value)))/(f(high)-f(low))

def positions(values, meta):
    """Even lanes for simultaneous ties. Never change a vertical coordinate."""
    width, height = meta['box_pt'][2:]
    y = [axis(meta,v)*height for v in values]
    order = sorted(range(len(y)),key=y.__getitem__)
    first=peak=0
    for j,k in enumerate(order):
        while y[k]-y[order[first]]>=PITCH: first+=1
        peak=max(peak,j-first+1)
    count=(peak+1)//2
    end=width/2-2.5
    # Keep the same vertical exclusion window. A horizontal pitch down
    # to 4 pt still leaves a 0.6 pt gap (2.5 pixels at 300 dpi).
    check(end>=6.5+(count-1)*4.,'Too many ties for the permitted panel width.')
    step=min(5.,(end-6.5)/max(1,count-1))
    offsets=[sign*(6.5+j*step) for j in range(count) for sign in (-1,1)]
    last=[-math.inf]*len(offsets)
    x=[None]*len(y)
    for k in order:
        i=next(i for i,v in enumerate(last) if y[k]-v>=PITCH)
        last[i]=y[k];x[k]=offsets[i]/width
    return x

def validate(raw, group, value, main):
    meta=read(main/'layout.json')
    summary=table(main/'summary.csv')
    points=table(main/'points.csv')
    check(verify_svg(main)==read(main/'checked.json'),'Main checks differ.')
    check(sorted(int(p[3]) for p in points)==list(range(1,len(raw)+1)),'Source indexing changed.')
    check(len({category_kind(row[group]) for row in raw})==1,'Mixed category types.')
    for g,_,v,idx in points:
        row=raw[int(idx)-1]
        check(str(row[group])==g and measurement(row[value])==measurement(v),'Source mapping changed.')
    series=[]
    for g,n,m,lo,hi in summary:
        seq=[(int(p[3]),float(p[2])) for p in points if p[0]==g]
        z=[x for _,x in seq]
        check(len(seq)==int(n) and float(m)==statistics.mean(z),'Count or mean changed.')
        if len(z)>1:
            h=statistics.stdev(z)
            if meta['error']!='sd':h/=math.sqrt(len(z))
            if meta['error']=='ci95':h*=float(t.ppf(.975,len(z)-1))
            check((float(lo),float(hi))==(float(m)-h,float(m)+h),'Interval changed.')
        else:check(not lo and not hi,'Singleton interval.')
        series.append(seq)
    return meta,summary,series

def slice_rows(summary,series,span):
    if span is None:return summary,series
    a,b,page,count=span
    check(0<=a<b<=len(summary) and 1<=page<=count,'Invalid page range.')
    return summary[a:b],series[a:b]

def summary_bytes(main,span):
    if span is None:return (main/'summary.csv').read_bytes()
    import io
    with (main/'summary.csv').open(newline='',encoding='utf8') as f:
        head,*data=csv.reader(f)
    text=io.StringIO(newline='')
    csv.writer(text).writerows([head,*data[span[0]:span[1]]])
    return text.getvalue().encode('utf8')

def panel_title(meta,span):
    title={'ci95':'Mean and 95% t CI','sd':'Mean ± 1 SD','se':'Mean ± 1 SE'}[meta['error']]
    if meta['scale']=='log':title+='  /  log axis'
    title += '    |    ' + ' '.join(meta['xlabel'].splitlines())
    if span:title += f"    |    {span[2]} / {span[3]}"
    return title


def verify_rows(raw,group,value,main,dest,*,span=None):
    """Reconcile the supplementary SVG, its point table and the recorded input."""
    main,dest=Path(main),Path(dest)
    meta,summary,series=validate(raw,group,value,main)
    summary,series=slice_rows(summary,series,span)
    size=sum(len(row) for row in series)
    layout=read(dest/'layout.json')
    check(layout.get('span')==(list(span) if span else None),'Wrong page range.')
    check(layout['main']==meta and (dest/'summary.csv').read_bytes()==summary_bytes(main,span),'Inconsistent main panel.')
    points=table(dest/'points.csv')
    root=ET.parse(dest/'figure.svg').getroot()
    panels=root.findall(".//{*}g[@id]")
    nodes={s.get('id'):s for s in root.iter() if s.get('id')}
    def lines(key):
        return [''.join(z.itertext()) for z in nodes[key].findall('.//{*}text')]
    check(lines('panel_title')==[panel_title(meta,span)],'Changed category or heading.')
    for i in range(len(summary)):
        check(lines(f'measure{i}')==meta['ylabel'].splitlines(),'Changed measure or unit.')
    left,_,width,height=meta['box_pt']
    def same(a,b):
        check(np.shape(a)==np.shape(b) and np.allclose(a,b,rtol=0,atol=.002),'Changed SVG position.')
    def marks(k):
        return [[float(v.get('x')),float(v.get('y'))] for v in nodes[k].findall('.//{*}use')]
    same([float(x) for x in root.get('viewBox').split()][2:],layout['size_pt'])
    check(layout['top_pt']==[48+i*(height+31) for i in range(len(summary))] and
          layout['size_pt']==[meta['size_pt'][0],layout['top_pt'][-1]+height+15],'Panel box changed.')
    check(len(points)==size and len(layout['top_pt'])==len(summary),'Wrong total.')
    expected=[];short=[];near=overlap=intervals=0
    for i,(g,n,m,lo,hi) in enumerate(summary):
        top=layout['top_pt'][i]
        ax=nodes['axes_'+str(i+1)]
        bg=next(z for z in ax if z.get('id','').startswith('patch_')).find('.//{*}path').get('d').split()
        same([float(bg[k]) for k in (1,8,4,2)],[left,top,left+width,top+height])
        check(''.join(nodes[f'label{i}'].itertext()).strip()==f'{g}   n={n}','Group label or count changed.')
        def xy(v,u=0.):
            return [left+width*(.5+u),top+height*axis(meta,v)]
        seq=series[i]
        xs=positions([v for _,v in seq],meta)
        expected.extend([[g,str(x),str(v),str(idx)] for (idx,v),x in zip(seq,xs)])
        dots=marks(f'raw{i}')
        check(ax.find(f".//{{*}}g[@id='raw{i}']") is not None,'Wrong panel.')
        same(dots,[xy(v,x) for (_,v),x in zip(seq,xs)])
        glyph=nodes[f'raw{i}'].find('.//{*}use').get('{http://www.w3.org/1999/xlink}href')
        check(abs(float(nodes[glyph[1:]].get('d').split()[2]))==DOT_PT/2,'Changed dot size.')
        a,b=_pair_counts(dots);near+=a;overlap+=b
        same(marks(f'mean{i}'),[xy(m)])
        if int(n)>1:
            ends=[xy(lo),xy(hi)]
            z=nodes[f'bar{i}'].find('.//{*}path').get('d').split()
            same([[float(z[1]),float(z[2])],[float(z[4]),float(z[5])]],ends)
            same(marks(f'caps{i}'),ends)
            if abs(ends[0][1]-ends[1][1])<1.2:short.append(dict(group=g,low=lo,high=hi))
            if min(abs(y-xy(m)[1]) for _,y in ends)<5:
                check(list(nodes).index(f'caps{i}')>list(nodes).index(f'mean{i}'),'Caps occluded.')
            intervals+=1
        else:check(f'bar{i}' not in nodes and f'caps{i}' not in nodes,'Extra interval.')
    check(points==expected and not overlap,'Point table or spacing changed.')
    check(sum(k.startswith('axes_') for k in nodes)==len(summary),'Extra panel.')
    return dict(points=size,means=len(summary),intervals=intervals,short=short,near_pairs=near,overlap_pairs=overlap,diameter_pt=DOT_PT)

def build(raw,group,value,main,out,auth,*,span=None):
    meta,summary,series=validate(raw,group,value,main)
    left,_,width,height=meta['box_pt']
    summary,series=slice_rows(summary,series,span)
    w=meta['size_pt'][0]
    tops=[48+i*(height+31) for i in range(len(summary))]
    full=tops[-1]+height+15
    check(full<=auth['max_height_mm']*72/25.4,'The original axis height exceeds the permitted page height.')
    src=ET.parse(main/'figure.svg')
    ticks=[]
    for z in src.findall('.//{*}g'):
        if z.get('id','').startswith('ytick_'):
            text=z.find('.//{*}text');line=z.find('.//{*}path')
            if text is None or line is None:continue
            v=float(text.text.replace('−','-'))
            check(abs(float(line.get('d').split()[2])-meta['box_pt'][1]-axis(meta,v)*height)<.002,'Ambiguous tick labels.')
            ticks.append((v,text.text))
    check(len(ticks)>=2,'No usable shared ticks.')
    title=panel_title(meta,span)
    fonts=meta['fonts']
    style={'font.family':fonts,'font.size':8,'text.parse_math':False,'pdf.fonttype':42,'svg.fonttype':'none','svg.hashsalt':'evidence'}
    points=[]
    with plt.rc_context(style),warnings.catch_warnings():
        warnings.filterwarnings('error',message='Glyph .* missing from .*font.*')
        fig=plt.figure(figsize=(w/72,full/72),dpi=144)
        try:
            heading=fig.text(left/w,1-9/full,title,gid="panel_title",va='top',size=9,weight='bold')
            for i,(g,n,m,lo,hi) in enumerate(summary):
                a=fig.add_axes([left/w,1-(tops[i]+height)/full,width/w,height/full])
                a.set_yscale(meta['scale']);a.set_xticks([])
                a.set_yticks([v for v,_ in ticks],[s for _,s in ticks])
                a.yaxis.set_minor_locator(ticker.NullLocator())
                a.set_xlim(-.5,.5);a.set_ylim(*meta['limits'])
                a.tick_params(length=0,pad=5)
                a.set_ylabel(meta['ylabel']).set_gid(f'measure{i}')
                label=a.text(0,1+7/height,f'{g}   n={n}',ha='left',va='bottom',transform=a.transAxes,gid=f'label{i}')
                if any(ord(c)>=0x3000 for c in str(g)) and len(fonts)>1:
                    label.set_fontfamily([fonts[1]])
                a.spines[['top','left','right']].set_visible(False)
                a.spines['bottom'].set_color('#a5a9aa')
                a.set_axisbelow(True);a.grid(axis='y',color='#dfe5e5',lw=.55)
                vals=[v for _,v in series[i]]
                xs=positions(vals,meta)
                points.extend([(g,x,v,idx) for x,(idx,v) in zip(xs,series[i])])
                a.plot(xs,vals,'o',ms=DOT_PT,mec='none',alpha=.58,color='#067887',gid=f'raw{i}')
                if int(n)>1:
                    ends=[float(lo),float(hi)]
                    close=min(abs(axis(meta,v)-axis(meta,m))*height for v in ends)<5
                    a.plot([0,0],ends,color='#973C16',lw=1.45,gid=f'bar{i}',zorder=4)
                    a.plot([0,0],ends,'_',ms=8 if close else 6,mew=.9 if close else 1.2,
                           color='#621B09' if close else '#973C16',gid=f'caps{i}',zorder=6 if close else 4)
                a.plot(0,float(m),'D',color='#973C16',mec='white',mew=.55,ms=5.4,gid=f'mean{i}',zorder=5)
            fig.canvas.draw()
            renderer=fig.canvas.get_renderer()
            boxes=[heading.get_window_extent(renderer)]+[ax.get_tightbbox(renderer) for ax in fig.axes]
            check(all(fig.bbox.contains(*p) for b in boxes for p in b.get_points()) and
                  all(not u.overlaps(v) for u,v in zip(boxes,boxes[1:])),'Text or panels exceed bounds.')
            save_pdf(fig,out/'figure.pdf',fonts)
            for ext in ('svg','png'):fig.savefig(out/('figure.'+ext),dpi=300)
        finally:plt.close(fig)
    (out/'summary.csv').write_bytes(summary_bytes(main,span))
    with (out/'points.csv').open('w',newline='',encoding='utf8') as f:
        writer=csv.writer(f);writer.writerow(['group','local_x','value','input_index_1based']);writer.writerows(points)
    layout=dict(main=meta,top_pt=tops,size_pt=[w,full],authorization=auth)
    if span:layout['span']=list(span)
    (out/'layout.json').write_text(json.dumps(layout,ensure_ascii=False,allow_nan=False))
    checked=verify_rows(raw,group,value,main,out,span=span)
    check(checked['short']==[z for z in read(main/'checked.json')['short'] if z['group'] in {r[0] for r in summary}],'Short intervals changed.')
    with Image.open(out/'figure.png') as image:
        image.load();check(abs(image.width-w/72*300)<1.1,'Changed raster width.')
    note=(f"Each row is one category. Shared {meta['scale']} axis for {' '.join(meta['ylabel'].splitlines())} by {' '.join(meta['xlabel'].splitlines())}. "
          f"Each dot represents one observation. Horizontal separation has no numeric meaning. "
          f"Diamonds show arithmetic means. Bars show {MODES[meta['error']]} for n >= 2. "
          "Dark caps near the diamond keep their true positions.")
    if meta['error']!='sd':
        note+=' Inference assumes independent observations. Check the sampling design.'
    if checked['short']:
        note+=' Short intervals (<1.2 pt) may look like one line. Exact limits: '+', '.join(f"{v['group']} [{v['low']}, {v['high']}]" for v in checked['short'])+'.'
    (out/'caption.txt').write_text(note)
    (out/'checked.json').write_text(json.dumps(checked,ensure_ascii=False))
    return checked

def permission(a,task_text,confirmed):
    """A human first checks scope. Read a line of the task, never the measurements."""
    import re
    if (confirmed is not True or not isinstance(a,dict) or a.get('allowed') is not True
        or a.get('source')!='task.md' or not isinstance(task_text,str)
        or a.get('layout') not in ('group_rows','group_rows_pages')):
        return False
    line=a.get('line');q=a.get('quote')
    lines=task_text.splitlines()
    if (type(line)!=int or not 1<=line<=len(lines) or not isinstance(q,str)
            or not q.strip() or lines[line-1]!=q or lines.count(q)!=1):
        return False
    page=a['layout']=='group_rows_pages'
    limit=a.get('max_pages',1);height=a.get('max_height_mm')
    if (type(limit)!=int or limit<1 or (not page and limit!=1)
        or type(height) not in (int,float) or not 0<height<math.inf):
        return False
    # Reject obvious contradictions. This does not replace review of the complete task.
    full=task_text.casefold()
    q=q.casefold()
    # Reject negative or conflicting scope, but do not interpret an instruction
    # to preserve source data as a ban on additional figures.
    actions=r'禁止|拒绝|撤销|取消|未授权|未允许|无许可|无权|不(?:接受|接收|提供|允许|同意|授权|可|准|能|要|支持|得(?!超过))|无需|仅供示例|\b(?:no|not|never|forbid\w*|prohibited|denied|example)\b'
    terms=r'分面|面板|补图|附图|另附|多页|跨页|分页|授权|许可|附加|附件|\b(?:panels?|facets?|pages?|appendix|supplement\w*|permission)\b'
    for clause in re.split(r'[。！；？!?;\n]',full):
        if re.search(actions,clause) and re.search(terms,clause):
            return False
    if re.search(r'(?:仅|只)(?:允许|接受|接收|保留|提供|提交|交|收)主图|只(?:交|要|收|准)单图|只交主图|只收主图|main (?:figure|plot) only',full):
        return False
    if not (re.search(r'授权|允许|可|同意|许可|另附|请|\ballow\w*\b|\bpermit\w*\b|\bplease\b',q) and
            re.search(r'分面|面板|\bfacets?\b|\bpanels?\b',q) and
            re.search(r'每(?:一|个)?组[^。\n]{0,8}一行|一组一行|一行一组|one group per row',q)):
        return False
    if not re.search(r'另|附|补|额外|supplement|additional|extra|append',q):
        return False
    if page:
        if 'max_pages' not in a or not re.search(r'跨页|多页|分页|multi(?:ple|[- ])?\s*pages?|across pages',q):
            return False
        if re.search(r'(?:只|仅)(?:限|允许|准|能|收|可|接受|提供)?(?:一页|单页)|限单页|single page only|only one page',full):return False
        caps=re.findall(r'(?:最多|至多|上限为?|不超过|up to|max(?:imum)?(?: of)?)\s*(\d+)\s*(?:页|pages?)',full)
        if any(limit>int(n) for n in caps):return False
    bounds=re.findall(r'(?:高度(?:上限|限制|限值)?|(?:单|每)页(?:高)?|height|up to|上限|不超过|不得超过|不高于|and)\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)',full)
    return all(height<=float(h) for h in bounds)

def supplement(raw,group,value,main,dest,*,authorization=None,task_text='',
               operator_confirmed=False,source_id=None):
    """Optional attachment only. No permission is inferred from data or the chart."""
    a=authorization
    if not permission(a,task_text,operator_confirmed):return dict(status='single')
    dest=Path(dest);main=Path(main)
    if dest.exists() or main.resolve() in dest.resolve().parents:raise FileExistsError(dest)
    if not read(main/'checked.json')['overlap_pairs']:return dict(status='single')
    with tempfile.TemporaryDirectory(dir=dest.parent) as work:
        p=Path(work)/'rows';p.mkdir()
        try:
            if a['layout']=='group_rows_pages':
                from booklet import _create
                checked=_create(raw,group,value,source_id,main,p,a,task_text,operator_confirmed)
            else:
                checked=build(raw,group,value,main,p,a)
        except (ValueError,KeyError,ArithmeticError,UserWarning,ImportError,RuntimeError) as exc:
            return dict(status='limited',reason=str(exc))
        p.rename(dest)
    return dict(status='saved',directory=dest.name,checked=checked)
