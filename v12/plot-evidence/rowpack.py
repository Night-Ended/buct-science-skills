"""Physical spacing on a single categorical x axis. No changes to numeric y."""
from itertools import groupby
import math, csv, json
import numpy as np
from scipy.spatial import cKDTree
from matplotlib import ticker

def arrange(out, by, order, page, limit, diameter, width_mm):
    from fractions import Fraction
    per_category=Fraction(str(width_mm))*360/127/len(order)
    def width_for(n):return Fraction(27*n-10,5)
    if not isinstance(limit,(int,float)) or not 0 < limit <= 508 or diameter!=3.4:
        raise ValueError("review height and marker size")
    with (out/"records.csv").open("x",newline="",encoding="utf8") as f:
        w=csv.writer(f)
        w.writerow(["input_index_1based","group","value"])
        w.writerows(sorted((i,g,y) for g,rows in by.items() for i,y in rows))
    all_rows=[]
    gaps=[]
    for g in order:
        values=sorted((y,i) for i,y in by[g])
        rows=[(y,[i for v,i in items]) for y,items in groupby(values,key=lambda r:r[0])]
        gaps.extend(v-u for (u,_),(v,_) in zip(rows,rows[1:]))
        all_rows.append(rows)
    col,row=max(((j,r) for j,rows in enumerate(all_rows) for r in rows),key=lambda t:len(t[1][1]))
    k=len(row[1])
    required=float(width_for(k))
    blocked=[dict(group=str(order[j]),value=y,count=len(ids),records=ids,
                  required_pt=float(width_for(len(ids))))
             for j,rows in enumerate(all_rows) for y,ids in rows if width_for(len(ids))>per_category]
    def stop(reason,**kw):
        details=dict(status="partial",reason=reason,group=str(order[col]),value=row[0],count=k,
                     minimum_pt=required,width_without_margins_pt=float(per_category),
                     rows="records.csv",beyond_page=blocked,**kw)
        (out/"limit.json").write_text(json.dumps(details,ensure_ascii=False,allow_nan=False,indent=2))
        raise ValueError(reason)
    if blocked:
        stop("同值圆点所需净宽超过无页边距时的类别宽度，请核对版心约束。")
    # Keep a center lane for the summary. Narrower gutters require empty space
    # for the scale labels and an explicit post-layout glyph collision check.
    for dense,left,right,inner,step in [(False,32,4,7.5,5.6),(False,18,3,6.5,5.55),(True,2,2,6.1,5.52),(True,2,2,6.1,5.415)]:
        pitch=(page-left-right)/len(order)
        if pitch<32:continue
        offsets={}
        for rows in all_rows:
            anchor=max(range(len(rows)),key=lambda j:len(rows[j][1]))
            for j,(_,ids) in enumerate(rows):
                for n,i in enumerate(ids):
                    # Adjacent rows with the same odd multiplicity can
                    # stagger the shorter half instead of shifting both.
                    stagger = n%2 if k%2 else (j-anchor)%2
                    base = inner + (.5*step*stagger if dense else 0)
                    offsets[i]=(1 if (j+n)%2 else -1)*(base+n//2*step)
        if max(map(abs,offsets.values()))+(2.1 if dense else 2.75)<=pitch/2:break
    else:
        stop("当前排布无法兼顾均值通道和净距，请核对版心约束。")
    return dict(left=left,right=right,pitch=pitch,inside=dense,step=step,limit_pt=limit*72/25.4,
                offsets=offsets,smallest=min(gaps,default=None),stop=stop)

LEGEND = "菱形为均值，线段为均值 ± 1 倍样本标准差"


def header_size(cfg,renderer,width,ylabel,dpi):
    from matplotlib.font_manager import FontProperties
    def span(text,size):
        return renderer.get_text_width_height_descent(text,FontProperties(size=size),False)[0]*72/dpi
    cfg["stacked"] = span(ylabel,9)+span(LEGEND,8)+22>width
    cfg["top"] = 47 if cfg["stacked"] else 33
    return cfg["top"]


def fit(cfg,ax,bottom):
    available=math.floor(cfg["limit_pt"]-bottom-cfg["top"])
    if available<100:cfg["stop"]("限高不足，不能维持原标记或字号。")
    lo,hi=ax.get_ylim()
    gap=cfg["smallest"]
    ideal=6.2*(hi-lo)/gap if gap else 144
    return math.ceil(min(available,max(144,ideal)))

def titles(cfg,fig,ax,ylabel,full):
    w=fig.get_figwidth()*72
    ax.set_title("",loc="left")
    ax.set_ylabel("")
    ax.yaxis.label.set_gid(None)
    top=1-15/full
    cfg["header"]=[fig.text(6/w,top,ylabel,va="center",fontsize=9,gid="ylabel"),
                   fig.text(6/w if cfg["stacked"] else 1-6/w,
                            top-16/full if cfg["stacked"] else top,LEGEND,
                            ha="left" if cfg["stacked"] else "right",va="center",fontsize=8,gid="legend",color="#383838")]
    ax.tick_params(axis="y",pad=2)
    if cfg["inside"]:
        lim=ax.get_ylim()
        ticks=[x for x in ticker.MaxNLocator(8,integer=True).tick_values(*lim) if lim[0]<x<lim[1]]
        if len(ticks)<3 or any(not float(x).is_integer() for x in ticks):
            ticks=[v for v in ticker.MaxNLocator(6).tick_values(*lim) if lim[0]<v<lim[1]]
            if len(ticks)<3:cfg["stop"]("内置纵刻度不适合当前单位或数域。")
        def printed(v):
            for n in range(6,18):
                rep=format(v,f".{n}g")
                if abs(float(rep)-v)<=(lim[1]-lim[0])*1e-9:return rep.replace("-","−")
            cfg["stop"]("请核对刻度精度。")
        ax.set_yticks(ticks,[printed(v)for v in ticks])
        ax.tick_params(axis="y",pad=-2)
        for label in ax.get_yticklabels():
            label.set_ha("left")
            label.set_bbox(dict(facecolor="white",edgecolor="none",pad=.8))
        ax.set_ylim(lim)
    for i,t in enumerate(ax.get_xticklabels()):
        t.set_linespacing(1.65)
        if i:
            ax.axvline(i-.5,lw=.4,color="#e1e7e9",zorder=0,gid=f"boundary{i}")

def lateral(points,lo,hi):
    # Last resort for small crowded runs: fill each side from the centre
    # outwards instead of assigning consecutive x positions in reading order.
    # State for a row is the next x at which it can share the page.
    if len(points)>300 or len({y for y,_ in points})>80:return None
    d=5.41
    result={}
    for side,half in enumerate((points[::2],points[1::2])):
        piles={}
        for y,idx in half:piles.setdefault(y,[]).append(idx)
        gap={y:{v:math.sqrt(max(0.,d*d-(y-v)**2))for v in piles}for y in piles}
        placed=None
        for direct in (1,-1):
            for crowd,repeat in [(0,.6),(0,1),(.2,.6),(.6,.3),(-.2,1),(.2,0),(0,2),(1,1),(0,0)]:
                edge={y:lo for y in piles}
                counts={y:len(ids)for y,ids in piles.items()}
                coords={}
                while counts:
                    def preference(y):
                        local=sum(n for v,n in counts.items()if abs(v-y)<d)if crowd else 0
                        return (edge[y]-crowd*local-repeat*counts[y],-counts[y],direct*y)
                    y=min(counts,key=preference)
                    if edge[y]>hi:break
                    counts[y]-=1
                    coords[piles[y][counts[y]]]=edge[y]*(1 if side else -1)
                    if not counts[y]:del counts[y]
                    # Updating the current row also changes edge[y]. All
                    # constraints here come from the same just-placed point.
                    chosen=edge[y]
                    for v in counts:
                        edge[v]=max(edge[v],chosen+gap[y][v])
                if not counts:
                    placed=coords
                    break
            if placed is not None:break
        if placed is None:return None
        result.update(placed)
    return result


def place(cfg,fig,ax,dots,order,by):
    hdr=[t.get_window_extent() for t in cfg["header"]]
    if (hdr[0].padded(5).overlaps(hdr[1]) or not all(fig.bbox.contains(*q) for b in hdr for q in b.get_points())):
        cfg["stop"]("请复核轴名和图例的实际宽度。")
    shifts=[];coords=[]
    # For points with almost equal y, nominal row offsets can collide.
    # Use the final rendered transform. Keep the middle free for bars.
    pitch=cfg["pitch"]
    lo,hi=6.1,pitch/2-2.1
    for g in order:
        group=by[g]
        yy=ax.transData.transform([(0,y) for i,y in group])[:,1]*72/fig.dpi
        xx=[cfg["offsets"][i] for i,y in group]
        if not cKDTree(np.column_stack([xx,yy])).query_pairs(5.401):
            continue
        points=sorted(zip(yy,[idx for idx,y in group]))
        for seq in (points,points[::-1]):
            active=[]
            for y,rid in seq:
                active=[(v,x) for v,x in active if abs(y-v)<5.5]
                banned=[]
                for v,x in active:
                    d=math.sqrt(max(0,5.5**2-(y-v)**2))
                    banned.append((x-d,x+d))
                choices=[]
                for sign in (-1,1):
                    r=lo
                    for a,b in sorted((min(sign*u,sign*v),max(sign*u,sign*v)) for u,v in banned):
                        if a-1e-9<=r<b:
                            r=b
                    if r<=hi:
                        choices.append(sign*r)
                if not choices:
                    break
                x=min(choices,key=abs)
                cfg["offsets"][rid]=x
                active.append((y,x))
            else:
                break
        else:
            alternate=lateral(points,lo,hi)
            if alternate is None:
                cfg["stop"]("近邻点未能安全排开，保留原值与组名。这不证明无解。",
                            affected=str(g),indices=[i for _,i in points])
            cfg["offsets"].update(alternate)

    for i,(dot,g) in enumerate(zip(dots,order,strict=True)):
        xs=np.array([i+cfg["offsets"][idx]/cfg["pitch"] for idx,y in by[g]])
        dot.set_xdata(xs)
        dot.set_alpha(1.)
        shifts.append(xs)
        coords.extend(ax.transData.transform(np.column_stack((xs,dot.get_ydata()))))
    xy=np.array(coords)*72/fig.dpi
    if len(xy)>1 and cKDTree(xy).query_pairs(5.4001):
        cfg["stop"]("限高内仍有相邻读数净距不足，不移动纵轴读数。")
    if cfg["inside"]:
        # Keep the numeric extent fixed. Try regular intermediate ticks on a
        # linear scale only if the initial positions collide with the marks.
        def fits():
            labels=ax.get_yticklabels()
            rects=[t.get_window_extent().padded(4*fig.dpi/72)for t in labels]
            if len(rects)<3 or any(a.overlaps(b)for a,b in zip(rects,rects[1:])):return False
            for rect in rects:
                if rect.x1>=ax.bbox.x0+(pitch/2-5)*fig.dpi/72:return False
                if any(rect.contains(*q) for q in coords):return False
                if any(rect.overlaps(box)for box in hdr):return False
            return True
        if not fits():
            limits=ax.get_ylim()
            for n in (7,6,5,4,8):
                scale=ticker.MaxNLocator(n).tick_values(*limits)
                ticks=[.5*(a+b)for a,b in zip(scale,scale[1:])if limits[0]<.5*(a+b)<limits[1]]
                if len(ticks)<3:continue
                strings=[format(x,'.12g') for x in ticks]
                if len(set(strings))!=len(strings)or any(abs(float(s)-v)>(limits[1]-limits[0])*1e-9 for s,v in zip(strings,ticks)):continue
                ax.set_yticks(ticks,[s.replace("-","−")for s in strings])
                ax.set_ylim(limits)
                for t in ax.get_yticklabels():
                    t.set_ha("left")
                    t.set_bbox(dict(facecolor="white",edgecolor="none",pad=.8))
                fig.canvas.draw()
                if fits() and all(fig.bbox.contains(*p) for p in ax.get_tightbbox(fig.canvas.get_renderer()).get_points()):
                    break
            else:cfg["stop"]("纵刻度与数据图层冲突。")
    return shifts
