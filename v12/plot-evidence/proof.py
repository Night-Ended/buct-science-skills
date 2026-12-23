"""Audit the exported marks and text, rather than the pre-export artist objects."""
import csv
import math
import re
import statistics
import xml.etree.ElementTree as ET
import fitz
import numpy as np
from PIL import Image
from scipy.spatial import cKDTree
from scipy.ndimage import label, sum as areas


def require(ok, why):
    if not ok:
        raise ValueError(why)


def reread(path, rows, plan, strict=True):
    from intervals import verify_svg
    verify_svg(path)
    with (path/"summary.csv").open(newline="", encoding="utf8") as tab:
        error = next(csv.reader(tab))[3].removeprefix("low_")
    require(error in ("sd","se") and error==plan.get("dispersion","sd"),"unexpected uncertainty")
    root = ET.parse(path/"figure.svg").getroot()
    nodes = {a.get("id"):a for a in root.iter() if a.get("id")}
    w,h = map(float, root.get("viewBox").split()[2:])
    require(abs(w-plan["width_mm"]*72/25.4)<.001 and h<=plan["max_height_mm"]*72/25.4+.001,"page")
    ticks,marks,sizes = [],[],[]
    for text in root.findall(".//{*}text"):
        size = re.search(r"(?:^|;)\s*font(?:-size)?\s*:[^;]*?\b([\d.]+)px",text.get("style",""))
        require(size and float(size[1])>=8,"SVG font")
        sizes.append(float(size[1]))
    for k,v in nodes.items():
        if re.fullmatch(r"ytick_\d+",k):
            line = next(x for x in v.findall(".//{*}path") if x.get("clip-path"))
            ticks.append((float(line.get("d").split()[2]),float("".join(v.find(".//{*}text").itertext()).replace("−","-"))))
    require(len(ticks)>=2 and sizes,"no live scale")
    (y1,v1),(y2,v2) = min(ticks),max(ticks)
    require(y1<y2 and v1>v2,"axis direction")
    def projected(val):
        return y1 + (float(val)-v1)/(v2-v1)*(y2-y1)
    require(all(abs(projected(v)-y)<.003 for y,v in ticks),"grid differs from tick labels")
    with (path/"summary.csv").open(newline="",encoding="utf8") as f:
        summary = list(csv.reader(f))[1:]
    with (path/"points.csv").open(newline="",encoding="utf8") as f:
        trace = list(csv.DictReader(f))
    require([s[0] for s in summary]==plan["order"],"wrong summary order")
    require([s["group"] for s in trace]==[s[0] for s in summary for _ in range(int(s[1]))],"group records")
    require(sorted(int(p["input_index_1based"]) for p in trace)==list(range(1,len(rows)+1)),"source records")
    errors = []
    for i,(g,n,avg,lo,hi) in enumerate(summary):
        group = [r for r in rows if r["group"]==g]
        values = [float(r["value"]) for r in group]
        mean = statistics.mean(values)
        require(len(group)==int(n) and mean==float(avg),"mean or count")
        if len(group)>1:
            sd = statistics.stdev(values)
            if error=="se":
                sd /= math.sqrt(len(values))
            require([mean-sd,mean+sd]==[float(lo),float(hi)],"error bars")
        else:
            require(lo==hi=="","singleton SD")
        uses = nodes["raw"+str(i)].findall(".//{*}use")
        summary_x = float(nodes["mean"+str(i)].find(".//{*}use").get("x"))
        for u,p in zip(uses,[p for p in trace if p["group"]==g],strict=True):
            src = rows[int(p["input_index_1based"])-1]
            require(g==src["group"] and float(p["value"])==float(src["value"]),"data lineage")
            circle = nodes[u.get("{http://www.w3.org/1999/xlink}href")[1:]]
            coords = np.array(re.findall(r"-?\d+(?:\.\d+)?",circle.get("d")),float).reshape(-1,2)
            require(np.allclose(np.ptp(coords,axis=0),plan["diameter_pt"],atol=1e-6,rtol=0),"circle diameter")
            x,y = float(u.get("x")),float(u.get("y"))
            require((abs(x-summary_x)>6 if strict else abs(x-summary_x)>=6-1e-6),"summary lane")
            marks.append((x,y))
            errors.append(abs(projected(src["value"])-y))
    require(len(marks)==len(rows) and max(errors)<.003,"readback from axis ticks")
    dist = None
    if len(marks)>1:
        dist = float(cKDTree(marks).query(marks,k=2)[0][:,1].min())
        if strict:require(dist>=plan["diameter_pt"]+plan["gap_pt"]-1e-5,"point clearance")
    def raster(rgb):
        r,g,b = rgb.astype(np.int16).transpose(2,0,1)
        mask = (g-r>56)&(b-r>74)&(g>b-28)
        if not strict:
            # Translucent #067887. White underpainting gives nominal channel
            # differences 66 and 75; allow integer rounding and antialiasing.
            # Overprinting makes them larger. Do not infer a count from RGB.
            mask=(g-r>=63)&(b-r>=72)&(b-g>=5)&(b-g<=20)
            for x,y in marks:
                require(mask[round(y*plan["dpi"]/72),round(x*plan["dpi"]/72)],"expected ink at centre")
            return None
        components,num = label(mask)
        require(num==len(rows),"raster point count")
        areas_px = areas(mask,components,range(1,num+1))
        expected = math.pi*(plan["diameter_pt"]*plan["dpi"]/144)**2
        require(min(areas_px)>.65*expected and max(areas_px)<1.35*expected,"raster circle area")
        for x,y in marks:
            require(mask[round(y*plan["dpi"]/72),round(x*plan["dpi"]/72)],"raster point position")
        return int(num)
    with Image.open(path/"figure.png") as im:
        require(all(abs(a-b*300/72)<1.1 for a,b in zip(im.size,(w,h))) and
                all(abs(n-300)<.1 for n in im.info.get("dpi",(0,0))),"PNG page")
        png = raster(np.asarray(im.convert("RGB")))
    with fitz.open(path/"figure.pdf") as doc:
        require(len(doc)==1 and abs(doc[0].rect.width-w)<.01 and abs(doc[0].rect.height-h)<.01,"PDF page")
        require(doc[0].get_fonts() and all(doc.extract_font(f[0])[-1] for f in doc[0].get_fonts()),"PDF fonts")
        spans=[s for b in doc[0].get_text("dict")["blocks"] for line in b.get("lines",[]) for s in line["spans"]]
        require(all(s["bbox"][0]>=-.1 and s["bbox"][1]>=-.1 and s["bbox"][2]<=w+.1 and
                    s["bbox"][3]<=h+.1 for s in spans),"PDF text outside page")
        require(spans and min(s["size"] for s in spans)>=7.99,"PDF type")
        compact=lambda text:"".join(text.split())
        actual=compact("".join(s["text"] for s in spans))
        for elem in root.findall(".//{*}text"):
            require(compact("".join(elem.itertext())) in actual,"PDF vs SVG label")
        pix=doc[0].get_pixmap(dpi=300,alpha=False)
        pdf=raster(np.frombuffer(pix.samples,dtype=np.uint8).reshape(pix.height,pix.width,3))
    return dict(size_pt=[w,h], raster_test="component count and centres" if strict else "centres only", counts={"pdf":pdf,"png":png,"svg":len(marks)},
                min_center_pt=dist, min_svg_font=min(sizes), max_y_error_pt=max(errors),
                ticks=ticks,embedded_pdf_fonts=True,manual_review="glyphs, semantics, final column width")


def index_marks(path, rows, plan):
    """Export verified physical centres in page points measured from the top left."""
    with (path/"summary.csv").open(newline="", encoding="utf8") as tab:
        error = next(csv.reader(tab))[3].removeprefix("low_")
    require(error in ("sd","se") and error==plan.get("dispersion","sd"),"unexpected uncertainty")
    root = ET.parse(path/"figure.svg").getroot()
    nodes = {a.get("id"):a for a in root.iter() if a.get("id")}
    with (path/"points.csv").open(newline="", encoding="utf8") as tab:
        raw = list(csv.DictReader(tab))
    with (path/"marks.csv").open("x",newline="",encoding="utf8") as m, \
         (path/"statistics.csv").open("x",newline="",encoding="utf8") as s:
        marks, summary = csv.writer(m),csv.writer(s)
        marks.writerow(["id","g","y","x_pt","y_pt","unit","record"])
        summary.writerow(["g","n","mean",error,"low","high","unit"])
        for j,g in enumerate(plan["order"]):
            uses = nodes["raw"+str(j)].findall(".//{*}use")
            values = []
            for u,p in zip(uses,[q for q in raw if q["group"]==g],strict=True):
                r = rows[int(p["input_index_1based"])-1]
                marks.writerow([r["id"],g,r["value"],u.get("x"),u.get("y"),r["unit"],r["record"]])
                values.append(float(r["value"]))
            avg = statistics.mean(values)
            limits = [None]*3
            if len(values)>1:
                sd = statistics.stdev(values)
                if error=="se":
                    sd /= math.sqrt(len(values))
                limits = [sd,avg-sd,avg+sd]
            summary.writerow([g,len(values),avg,*limits,plan["unit"]])
