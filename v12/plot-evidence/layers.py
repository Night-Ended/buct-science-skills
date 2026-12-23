"""Two different questions about independent records: cohort makeup or paired readings."""
import csv
import json
import warnings
from decimal import Decimal, ROUND_HALF_UP
import xml.etree.ElementTree as ET

from rawtable import check,label,extract
from run import dump

ink = "#172f41"
muted = "#435d69"
series = (("o","#005688"), ("s","#c75615"), ("^","#228263"), ("v","#8a4588"))


def counts(fig,ax,p,parts,W,H):
    from matplotlib.ticker import MaxNLocator
    order = p["order"]
    total = sum(map(len,parts.values()))
    ax.set_position([50/W,44/H,1-66/W,1-72/H])
    ax.set_xlabel(label(p["group_label"]),labelpad=8)
    ax.set_ylabel(label(p["ylabel"]),labelpad=8)
    ax.yaxis.set_major_locator(MaxNLocator(nbins=6,integer=True))
    ax.set_ylim(0,max(map(len,parts.values()))*1.18)
    ax.set_xlim(-.5,len(order)-.5)
    ax.set_xticks(range(len(order)),order)
    ax.grid(axis="y",lw=.5,color="#dfe6e8")
    ax.tick_params(axis="x",length=0,pad=6)
    table,trace = [],[]
    for i,g in enumerate(order):
        n = len(parts[g])
        pct = (Decimal(n)*100/total).quantize(Decimal("0.1"),rounding=ROUND_HALF_UP)
        note = f"{n}  ({pct:.1f}%)"
        tag = "count-"+str(i+1)
        patch = ax.bar(i,n,width=.56,color="#176683")[0]
        patch.set_gid(tag)
        ax.annotate(note,(i,n),xytext=(0,5),textcoords="offset points",
                    ha="center",va="bottom",fontsize=9,color=ink,
                    bbox=dict(facecolor="white",edgecolor="none",pad=.8))
        table.append(dict(group=g,n=n,percent=str(pct),text=note,svg=tag))
        for rec in parts[g]:
            t = rec["raw"]
            trace.append(dict(record=rec["record"],id=t["id"],group=g,svg=tag,contribution=1))
    fig.text(50/W,1-14/H,f"n = {total}",fontsize=9,color=muted,va="center")
    caption = (f"按 {p['group_label']} 比较样本构成。每个唯一编号计一次，{p['ylabel']} 从零起，"
        f"等宽柱用共同基线比较件数。全表 n={total}，"+
        "，".join(f"{t['group']} 组 {t['n']} 件（{t['percent']}%）" for t in table)+
        "。各组占全部样本的比例分别四舍五入到一位小数，加总或有舍入差。只描述本批构成，不估计总体比例或误差。\n")
    return trace,dict(total=total,counts=table),caption


def identify_mixed(fig,ax,items):
    """Label only shared positions of different groups, without jittering data or leaders."""
    from collections import Counter,defaultdict
    from matplotlib.transforms import Bbox
    points = defaultdict(list)
    for item in items:
        r = item["row"]
        points[r["x_pt"],r["y_pt"]].append(r)
    shared = [(xy,rows) for xy,rows in points.items() if len(set(r["group"] for r in rows))>1]
    check(len(shared)<=24,"many mixed positions; review direct labelling or another authorised representation")
    if shared:
        check(not any("+" in r["group"] for r in (z["row"] for z in items)), "ambiguous group names for shared labels")
    limits = ax.bbox.padded(-3)
    placed,result = [],[]
    renderer = fig.canvas.get_renderer()
    for i,((x,y),rows) in enumerate(shared,1):
        groups = Counter(r["group"] for r in rows)
        tag = "shared-"+str(i)
        note = "+".join(g if n==1 else f"{g} ({n})" for g,n in groups.items())
        text = ax.annotate(note,(x,y),xycoords="figure points",xytext=(0,0),textcoords="offset points",
                           fontsize=8.2,color=ink,ha="center",va="center",gid=tag,
                           bbox=dict(facecolor="white",edgecolor="none",pad=.8))
        box = text.get_window_extent(renderer)
        # Keep a visible gap even if the other backend rounds the type differently.
        dx,dy = box.width/2+5,box.height/2+5
        tried = [(s*dx,b) for b in (dy,-dy) for s in (0,.18,-.18,.29,-.29,.42,-.42)]
        tried.extend([(dx,0),(-dx,0)])
        for a,b in tried:
            text.set_position((a,b))
            bb = text.get_window_extent(renderer).padded(2)
            if not (limits.contains(bb.x0,bb.y0) and limits.contains(bb.x1,bb.y1)):
                continue
            if any(bb.overlaps(other) for other in placed):
                continue
            if any(bb.overlaps(Bbox.from_extents(u-2.3,v-2.3,u+2.3,v+2.3)) for u,v in points):
                continue
            if any((u-x-a)**2+(v-y-b)**2<=(a*a+b*b)+5 for u,v in points if (u,v)!=(x,y)):
                continue
            placed.append(bb)
            first = rows[0]
            result.append(dict(svg=tag,text=note,x=first["x"],y=first["y"],ids=[r["id"] for r in rows],
                               groups=dict(groups),offset_pt=[a,b]))
            break
        else:
            raise ValueError(f"{rows[0]['id']} and {rows[0]['same']}: shared groups {dict(groups)} cannot be labelled unambiguously. "
                             "保留原值，按版心重新核实现场标注，不移动或省掉重合点。")
    return result


def association(fig,ax,p,parts,W,H):
    from relations import arrange,number,pearson,rtext
    from matplotlib.lines import Line2D
    check(p["spacing"]=="report-overlap", "verify permission for overlapping points")
    groups = p["order"]
    ax.set_position([48/W,44/H,1-206/W,1-66/H])
    ax.grid(color="#dfe6e8",lw=.5)
    labels = []
    for k in "xy":
        opt = p[k]
        check(set(opt)=={"label","unit","limits"} and type(opt["limits"]) is list,"check "+k)
        title = label(opt["label"])+" ("+label(opt["unit"])+")"
        labels.append(title)
        a,b = [number(z,k+" limit") for z in opt["limits"]]
        check(float(a)<float(b),"increasing scale required")
        getattr(ax,"set_"+k+"lim")(float(a),float(b))
        getattr(ax,"set_"+k+"label")(title,labelpad=7)
    ax.ticklabel_format(axis="both",style="plain",useOffset=False)
    all_pairs,sets,keys = [],[],[]
    projected = {"x":{},"y":{}}
    for j,g in enumerate(groups):
        marker,color = series[j]
        tag = "series-"+str(j+1)
        subset = []
        for idx,rec in enumerate(parts[g],1):
            t = rec["raw"]
            item = dict(row=dict(record=rec["record"],id=str(t["id"]),group=g,svg=tag,
                                 index=idx,x=t["x"],y=t["y"],same=[],overlap=[]))
            for k in "xy":
                value = number(t[k],str(rec["location"])+" "+k)
                check(projected[k].setdefault(float(value),value)==value,
                      f"{rec['location']} {k} floating point collision")
                item[k] = value
            subset.append(item)
        all_pairs.extend(subset)
        sets.append(dict(group=g,**pearson(subset)))
        keys.append(dict(group=g,marker=marker,color=color,svg=tag))
        ax.plot([float(s["x"]) for s in subset],[float(s["y"]) for s in subset],
                marker=marker,ms=3.4,markeredgewidth=0,color=color,linestyle="none",gid=tag)
    fig.canvas.draw()
    geom = arrange(ax,all_pairs,3.4)
    geom["close_pairs"] = geom.pop("intersections")
    notes = identify_mixed(fig,ax,all_pairs)
    check(len(notes)==geom["mixed"],"mixed membership")
    pooled = dict(group=None,**pearson(all_pairs))
    sets.insert(0,pooled)
    left = W-137
    def at(x,y,text,align="left",color=ink,weight="normal",size=9):
        fig.text(x/W,y/H,text,color=color,va="center",ha=align,weight=weight,fontsize=size)
    def line(y):
        fig.add_artist(Line2D([left/W,1-15/W],[y/H]*2,lw=.6,
                              color="#abbcc2",transform=fig.transFigure))
    def row(y,a,b,c,head=False):
        opts = dict(color=muted if head else ink, size=8.5 if head else 9)
        at(left if head else left+13,y,a,**opts)
        at(W-61,y,b,"right",**opts)
        at(W-15,y,c,"right",**opts)
    top = H/2+18+len(groups)*11
    row(top,label(p["group_label"]),"n","Pearson r",True)
    line(top-10)
    for i,t in enumerate(sets):
        y = top-23-i*22
        if i:
            sym,col = series[i-1]
            fig.add_artist(Line2D([(left+4)/W],[y/H],marker=sym,ms=5,markeredgewidth=0,
                                  color=col,linestyle="none",transform=fig.transFigure,gid="key-"+str(i)))
        row(y,"All" if not i else t["group"],str(t["n"]),rtext(t) if not t["reason"] else "NA")
    line(y-12)
    at(left,y-25,f"{geom['positions']} distinct positions",color=muted,size=8.5)
    at(left,y-38,f"Shared positions  {geom['shared']}",color=muted,size=8.5)
    detail = "，".join(f"{t['group'] or '总体'}（n={t['n']}）r={rtext(t) if not t['reason'] else 'NA ('+t['reason']+')'}" for t in sets)
    direction = ""
    if pooled["r"] is not None:
        sign = "呈正相关" if pooled["r"]>0 else "呈负相关" if pooled["r"]<0 else "的线性相关为零"
        direction = f"合并样本{sign}。"
    if all(t["r"] is not None for t in sets[1:]):
        weak = min(abs(t["r"]) for t in sets[1:])
        smallest = [t["group"] for t in sets[1:] if abs(t["r"])==weak]
        if len(smallest)==1 and sum(round(abs(t["r"]),3)==round(weak,3) for t in sets[1:])==1:
            direction += f"各组中 {smallest[0]} 组的相关系数绝对值最小。"
    caption = (f"横轴 {labels[0]}，纵轴 {labels[1]}。同一编号的两项实测值用线性散点保留原位，"
       f"按 {p['group_label']} 用颜色和形状区分，按图例顺序绘制，不连线、不拟合。Pearson 线性相关，{detail}。"
       f"{direction}共 {geom['positions']} 处位置，{geom['coincident_rows']} 条记录同位，跨组同位 {geom['mixed']} 处，"
       f"另有 {geom['close_pairs']} 对异位点的中心距小于 3.4 pt。后画的点可能遮盖前点，"
       "请按逐点表查编号。总体相关可能受组别构成影响，组内强弱须分别看，只描述样本，不推断显著性或因果。\n")
    if notes:
        caption += "跨组同位在原点旁以加号并列各组名称，名称后括号只标重复数，不改变读数。\n"
    rows = []
    for s in all_pairs:
        r = s["row"]
        rows.append(dict(r,y_pt=H-r["y_pt"],same=json.dumps(r["same"]),overlap=json.dumps(r["overlap"])))
    return rows,dict(total=len(rows),pearson=sets,geometry=geom,legend=keys,shared_labels=notes),caption


def export(fig,ax,d,names,W,H,rows,stats):
    import fitz
    from PIL import Image
    from pdftext import save_pdf
    from matplotlib.text import Text
    fig.canvas.draw()
    shown = [ax.xaxis.label,ax.yaxis.label,*ax.texts,*fig.texts]
    for axis in (ax.xaxis,ax.yaxis):
        lo,hi = axis.get_view_interval()
        shown.extend(t.label1 for t in axis.get_major_ticks() if lo<=t.get_loc()<=hi)
    boxes = []
    for t in shown:
        if not t.get_visible() or not t.get_text():
            continue
        b = t.get_window_extent(fig.canvas.get_renderer())
        check(1<=b.x0<b.x1<W-1 and 1<=b.y0<b.y1<H-1,"out of page "+t.get_text())
        check(not any(b.overlaps(other) for other in boxes),"text collision at "+t.get_text())
        boxes.append(b)
    save_pdf(fig,d/"plot.pdf",names)
    fig.savefig(d/"plot.png",dpi=300)
    if len(names)>1:
        for t in fig.findobj(Text):
            if any(ord(c)>=0x3000 for c in t.get_text()):
                t.set_fontfamily(names[1:]+names[:1])
    fig.savefig(d/"plot.svg",dpi=300)
    svg = ET.parse(d/"plot.svg")
    texts = ["".join(t.itertext()) for t in svg.findall(".//{*}text")]
    sites = []
    if "counts" in stats:
        for i,rec in enumerate(stats["counts"]):
            check(rec["text"] in texts and rec["group"] in texts and
                  len(svg.findall(f".//*[@id='{rec['svg']}']/{{*}}path"))==1,"SVG bars")
            x,y = ax.transData.transform((i,rec["n"]/2))
            sites.append((x,H-y))
    else:
        for notice in stats["shared_labels"]:
            text = svg.find(f".//*[@id='{notice['svg']}']//{{*}}text")
            check(text is not None and "".join(text.itertext())==notice["text"],"missing shared label")
        for legend in stats["legend"]:
            tag = legend["svg"]
            marks = svg.findall(f".//*[@id='{tag}']//{{*}}use")
            for u,r in zip(marks,(v for v in rows if v["svg"]==tag),strict=True):
                x,y = [float(u.get(k)) for k in "xy"]
                check(max(abs(x-r["x_pt"]),abs(y-r["y_pt"]))<.001,"SVG mark position")
                check(legend["color"] in u.get("style",""),"SVG colour")
                sites.append((x,y))
    with fitz.open(d/"plot.pdf") as doc,Image.open(d/"plot.png") as im:
        page = doc[0]
        check(len(doc)==1 and abs(page.rect.width-W)<.01 and abs(page.rect.height-H)<.01,"PDF page")
        spans = [s for b in page.get_text("dict")["blocks"] for line in b.get("lines",[]) for s in line["spans"]]
        check(spans and all(0<=s["bbox"][0]<s["bbox"][2]<=W and 0<=s["bbox"][1]<s["bbox"][3]<=H
                            and s["size"]>=7.99 for s in spans),"exported text dimensions")
        check(page.get_fonts() and all(doc.extract_font(f[0])[-1] for f in page.get_fonts()),"PDF embedding")
        check(all("".join(t.split()) in "".join(page.get_text().split()) for t in texts),"PDF text")
        check(min(im.info.get("dpi",(0,0)))>=299.9 and
              all(abs(px-pt*300/72)<1.1 for px,pt in zip(im.size,(W,H))),"PNG page")
        pixels = page.get_pixmap(dpi=300,alpha=False)
        for x,y in sites:
            pt = round(x*300/72),round(y*300/72)
            for rgb in (im.getpixel(pt)[:3],pixels.pixel(*pt)):
                check(max(rgb)-min(rgb)>30,"missing coloured mark")
    return dict(ink_checks=len(sites),size_pt=[W,H],pdf_embedded=True,origin="upper left; pt")


def render(src,d,m,p):
    import matplotlib as mpl
    mpl.use("Agg")
    from matplotlib import font_manager as fm,pyplot as plt
    paired = m["kind"]=="association"
    cols = {"group","x","y"} if paired else {"group"}
    settings = {"x","y","spacing"} if paired else {"ylabel"}
    check(set(m["columns"])==cols and set(p)==settings|{"order","group_label","width_mm","height_mm","missing"},
          "verify count or association fields")
    order = p["order"]
    check(type(order) is list and 2<=len(order)<=(4 if paired else 10) and
          len(set(map(label,order)))==len(order),"review all unique group labels and order")
    check(not paired or all(g.casefold()!="all" for g in order),"All is reserved for the pooled sample")
    W,H = [p[k]*72/25.4 for k in ("width_mm","height_mm")]
    check((400 if paired else 220)<=W<=1200 and 210<=H<=1200,"review page dimensions")
    info = extract(src,m,dict(id=m["id"],**m["columns"]))
    parts = {g:[] for g in order}
    for rec in info["rows"]:
        raw = rec["raw"]
        g = str(raw["group"])
        check(g in parts and not any(type(v)==type(raw["group"]) and v==raw["group"] for v in p["missing"]),
              f"{rec['location']} missing or undeclared group {g!r}")
        parts[g].append(rec)
    check(all(parts.values()),"group without observations")
    fonts = {f.name for f in fm.fontManager.ttflist}
    names = ["DejaVu Sans"]+[f for f in ("Noto Sans CJK SC","Noto Sans CJK JP") if f in fonts]
    opts = {"font.family":names,"font.size":9,"text.parse_math":False,"axes.unicode_minus":False,
            "text.color":ink,"axes.labelcolor":ink,"xtick.color":ink,"ytick.color":ink,
            "pdf.fonttype":42,"svg.fonttype":"none","svg.hashsalt":"observed-groups",
            "axes.formatter.useoffset":False}
    with plt.rc_context(opts),warnings.catch_warnings():
        warnings.filterwarnings("error", message=r"Glyph .* missing from .*font.*")
        fig,ax = plt.subplots(figsize=(W/72,H/72),dpi=72)
        try:
            ax.set_axisbelow(True)
            ax.spines[["top","right"]].set_visible(False)
            ax.spines[["left","bottom"]].set_color(muted)
            worker = association if paired else counts
            rows,stats,caption = worker(fig,ax,p,parts,W,H)
            check(len(rows)==len(info["rows"]),"record count")
            qa = export(fig,ax,d,names,W,H,rows,stats)
        finally:
            plt.close(fig)
    dump(d/"statistics.json",stats)
    with (d/"marks.csv").open("w",encoding="utf8",newline="") as f:
        wr = csv.DictWriter(f,fieldnames=list(rows[0]))
        wr.writeheader()
        wr.writerows(rows)
    return info,caption,qa,dict(figure="plot.png",vector="plot.svg",print_file="plot.pdf",
                                trace="marks.csv",statistics="statistics.json")
