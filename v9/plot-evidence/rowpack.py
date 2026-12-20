"""Physical spacing on a single categorical x axis. No changes to numeric y."""
from itertools import groupby
import math, csv, json
import numpy as np
from scipy.spatial import cKDTree
from matplotlib import ticker

def arrange(out, by, order, page, limit, diameter):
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
    required=k*diameter+2*(k-1)
    blocked=[dict(group=str(order[j]),value=y,count=len(ids),records=ids,
                  required_pt=len(ids)*(diameter+2)-2)
             for j,rows in enumerate(all_rows) for y,ids in rows if len(ids)*(diameter+2)-2>page/len(order)]
    def stop(reason,**kw):
        details=dict(status="partial",reason=reason,group=str(order[col]),value=row[0],count=k,
                     minimum_pt=required,width_without_margins_pt=page/len(order),
                     rows="records.csv",beyond_page=blocked,**kw)
        (out/"limit.json").write_text(json.dumps(details,ensure_ascii=False,allow_nan=False,indent=2))
        raise ValueError(reason)
    if blocked:
        stop("同值圆点所需净宽超过无页边距时的类别宽度，请核对版心约束。")
    # Keep a center lane for the summary. Narrower gutters require empty space
    # for the scale labels and an explicit post-layout glyph collision check.
    for dense,left,right,inner,step in [(False,32,4,7.5,5.6),(False,18,3,6.5,5.55),(True,2,2,6.1,5.52)]:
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
    if available<144:cfg["stop"]("限高不足，不能维持原标记或字号。")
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
            cfg["stop"]("内置纵刻度不适合当前单位或数域。")
        ax.set_yticks(ticks,[str(int(v)).replace("-","−") for v in ticks])
        ax.tick_params(axis="y",pad=-2)
        for label in ax.get_yticklabels():
            label.set_ha("left")
            label.set_bbox(dict(facecolor="white",edgecolor="none",pad=.8))
        ax.set_ylim(lim)
    for i,t in enumerate(ax.get_xticklabels()):
        t.set_linespacing(1.65)
        if i:
            ax.axvline(i-.5,lw=.4,color="#e1e7e9",zorder=0,gid=f"boundary{i}")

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
            cfg["stop"]("近邻点未能安全排开，保留原值与组名。这不证明无解。",
                        affected=str(g),indices=[i for _,i in points])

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
        for tick in ax.get_yticklabels():
            rect=tick.get_window_extent().padded(4*fig.dpi/72)
            if any(rect.contains(*q) for q in coords) or rect.x1>=ax.bbox.x0+(cfg["pitch"]/2-5)*fig.dpi/72:
                cfg["stop"]("纵刻度与数据图层冲突。")
    return shifts
