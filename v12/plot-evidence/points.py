"""One fixed-scale scatter plot. No jitter, no fit, no hidden aggregation."""
import csv
import json
import warnings
import xml.etree.ElementTree as ET
from rawtable import check,label,extract
from relations import arrange,number,pearson
from run import dump


def scatter(src,d,m,p):
    import matplotlib as mpl
    mpl.use("Agg")
    from matplotlib import font_manager as fm, pyplot as plt
    from pdftext import save_pdf
    from PIL import Image
    import fitz
    check(set(m["columns"])=={"x","y"} and
          set(p)=={"x","y","width_mm","height_mm","spacing","missing"},"expected x, y and print settings")
    check(p["spacing"]=="report-overlap","explicit overprinting permission required")
    W,H = [p[k]*72/25.4 for k in ("width_mm","height_mm")]
    check(220<=W<=1200 and 185<=H<=1200,"page dimensions")
    info = extract(src,m,dict(id=m["id"],**m["columns"]))
    samples = []
    by_float = {"x":{},"y":{}}
    for rec in info["rows"]:
        t = rec["raw"]
        sample = dict(row=dict(id=t["id"],group=None,same=[],overlap=[]))
        for k in ("x","y"):
            value = number(t[k],str(rec["location"])+" "+k)
            check(by_float[k].setdefault(float(value),value)==value,
                  f"{t['id']} {k}: floating point collision")
            sample[k] = value
        samples.append(sample)
    fonts = {f.name for f in fm.fontManager.ttflist}
    names = ["DejaVu Sans"]+[f for f in ("Noto Sans CJK SC","Noto Sans CJK JP") if f in fonts]
    opts = {"font.family":names,"font.size":9,"text.parse_math":False,"axes.unicode_minus":False,
            "pdf.fonttype":42,"svg.fonttype":"none","svg.hashsalt":"point-cloud",
            "axes.formatter.useoffset":False}
    with plt.rc_context(opts),warnings.catch_warnings():
        warnings.filterwarnings("error", message=r"Glyph .* missing from .*font.*")
        fig,ax = plt.subplots(figsize=(W/72,H/72),dpi=72)
        fig.subplots_adjust(left=53/W,right=1-20/W,bottom=44/H,top=1-36/H)
        ax.set_axisbelow(True)
        ax.grid(lw=.5,color="#dfe6e8")
        ax.spines[["top","right"]].set_visible(False)
        ax.spines[["left","bottom"]].set_color("#80969a")
        labels = []
        for k,axis in zip("xy",(ax.xaxis,ax.yaxis)):
            opt = p[k]
            check(set(opt) in ({"label","unit"},{"label","unit","limits"}),"check axis options")
            title = label(opt["label"])+" ("+label(opt["unit"])+")"
            axis.set_label_text(title)
            axis.labelpad = 6
            labels.append(title)
            if "limits" in opt:
                lo,hi = [number(z,k+" limit") for z in opt["limits"]]
                check(lo<hi,"axis must increase")
                getattr(ax,"set_"+k+"lim")(float(lo),float(hi))
        ax.margins(.07)
        ax.ticklabel_format(axis="both",style="plain",useOffset=False)
        coords = [[float(s[k]) for s in samples] for k in "xy"]
        ax.plot(*coords,"o",ms=3.4,mec="none",color="#006776",alpha=.73,gid="observations")
        fig.canvas.draw()
        counts = arrange(ax,samples,3.4)
        note = f"n = {len(samples)}     /     {counts['positions']} distinct positions"
        ax.set_title(note,loc="left",fontsize=9,pad=10,color="#164350")
        fig.canvas.draw()
        previous = []
        shown = [ax.xaxis.label,ax.yaxis.label]
        for axis in (ax.xaxis,ax.yaxis):
            lo,hi = axis.get_view_interval()
            shown.extend(tick.label1 for tick in axis.get_major_ticks() if lo<=tick.get_loc()<=hi)
            shown.append(axis.get_offset_text())
        shown.extend(t for t in ax.get_children() if isinstance(t,mpl.text.Text))
        for node in shown:
            if not node.get_visible() or not node.get_text():
                continue
            box = node.get_window_extent(fig.canvas.get_renderer())
            check(1<=box.x0 and 1<=box.y0 and box.x1<W-1 and box.y1<H-1,f"text outside frame {node.get_text()!r} {box} in {W} {H}")
            check(not any(box.overlaps(b) for b in previous),"text collision")
            previous.append(box)
        save_pdf(fig,d/"plot.pdf",names)
        fig.savefig(d/"plot.png",dpi=300)
        if len(names)>1:
            for obj in fig.findobj(mpl.text.Text):
                if any(ord(c)>=0x3000 for c in obj.get_text()):
                    obj.set_fontfamily(names[1:]+names[:1])
        fig.savefig(d/"plot.svg",dpi=300)
        plt.close(fig)

    root = ET.parse(d/"plot.svg")
    marks = root.findall(".//*[@id='observations']//{*}use")
    texts = ["".join(t.itertext()) for t in root.findall(".//{*}text")]
    check(len(marks)==len(samples) and all(s in texts for s in labels+[note]),"missing SVG marks or text")
    with fitz.open(d/"plot.pdf") as doc,Image.open(d/"plot.png") as im:
        page = doc[0]
        check(len(doc)==1 and abs(page.rect.width-W)<.01 and abs(page.rect.height-H)<.01,
              "PDF page")
        spans = [s for b in page.get_text("dict")["blocks"] for line in b.get("lines",[]) for s in line["spans"]]
        check(spans and all(0<=s["bbox"][0]<s["bbox"][2]<=W and 0<=s["bbox"][1]<s["bbox"][3]<=H
                            and s["size"]>=7.99 for s in spans), "exported text bounds or size")
        check(page.get_fonts() and all(doc.extract_font(f[0])[-1] for f in page.get_fonts()),"PDF embedding")
        check(all("".join(t.split()) in "".join(page.get_text().split()) for t in texts),"PDF text")
        check(min(im.info.get("dpi",(0,0)))>=299.9 and
              all(abs(px-pt*300/72)<1.1 for px,pt in zip(im.size,(W,H))),"PNG page")
        pixels = page.get_pixmap(dpi=300,alpha=False)
        with (d/"marks.csv").open("w",encoding="utf8",newline="") as f:
            out = csv.writer(f)
            out.writerow(["id","x","y","x_pt","y_pt","same","near"])
            for mark,s,record in zip(marks,samples,info["rows"],strict=True):
                x,y = (float(mark.get(k)) for k in "xy")
                row = s["row"]
                check(max(abs(x-row["x_pt"]),abs(y-H+row["y_pt"]))<.001,"SVG position")
                pt = round(x*300/72),round(y*300/72)
                for rgb in (im.getpixel(pt),pixels.pixel(*pt)):
                    check(rgb[2]-rgb[0]>44 and rgb[1]-rgb[0]>40,"raster centre")
                t = record["raw"]
                out.writerow([t["id"],t["x"],t["y"],x,y,json.dumps(row["same"]),json.dumps(row["overlap"])])
    stats = pearson(samples)
    dump(d/"statistics.json",dict(geometry=counts,pearson=stats))
    descr = (f"样本内描述性 Pearson r = {stats['r']:.5g}。" if stats["r"] is not None
             else "不计算相关系数（常量列或成对数不足三）。")
    caption = (f"横轴 {labels[0]}，纵轴 {labels[1]}。两项定量读数同属一个样本，因此用散点图保留两轴的线性距离。"
               f"n={len(samples)}，全部成对读数逐条作图，无删值、位移、连线或拟合。"
               f"共有 {counts['positions']} 个不同位置，{counts['coincident_rows']} 条记录与其他记录同位，"
               f"另有 {counts['intersections']} 对不同位置的点相交，不能按可见点数估计样本数。"
               +descr+"未分层，不能据此推断组内关系、显著性或因果。\n")
    return info,caption,dict(geometry=counts,verified_centres=len(marks),size_pt=[W,H],
                            pdf_embedded=True,origin="upper left; pt"),dict(
              figure="plot.png",vector="plot.svg",print_file="plot.pdf",trace="marks.csv",statistics="statistics.json")
