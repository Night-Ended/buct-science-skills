"""Lossless relationship checks and native, rectangular PowerPoint tables."""
from copy import deepcopy
from decimal import Decimal
from io import BytesIO
import re
from openpyxl import load_workbook
from openpyxl.utils.cell import range_boundaries
from pptx.util import Pt
from pptx.oxml.ns import qn

def need(ok, why):
    if not ok:
        raise ValueError(why)

def unpack_chart(chart):
    book=chart.chart_workbook.xlsx_part
    need(book is not None,"missing embedded workbook")
    wb=load_workbook(BytesIO(book.blob),read_only=True,keep_links=False,data_only=False)
    cached=None
    try:
        def values(series,role):
            (field,)=series.xpath("./c:"+role)
            (ref,)=field
            numeric=ref.tag==qn("c:numRef")
            need(numeric or ref.tag==qn("c:strRef"),"unsupported chart source: "+role)
            (formula,)=ref.findall(qn("c:f"))
            sheet,region=formula.text.rsplit("!",1)
            sheet=sheet.strip("'").replace("''","'")
            need(sheet in wb.sheetnames and re.fullmatch(r"\$?[A-Z]+\$?\d+(?::\$?[A-Z]+\$?\d+)?",region),"complex chart reference")
            x,y,X,Y=range_boundaries(region)
            need(1<=x<=X<=16384 and 1<=y<=Y<=1048576 and (x==X or y==Y),"non-linear chart reference")
            (cache,)=ref.findall(qn("c:numCache" if numeric else "c:strCache"))
            pts=cache.findall(qn("c:pt"))
            need(len(pts)==max(X-x,Y-y)+1==int(cache.findall(qn("c:ptCount"))[0].get("val")),"sparse chart cache")
            cells=(cell for row in wb[sheet].iter_rows(min_row=y,max_row=Y,min_col=x,max_col=X) for cell in row)
            nonlocal cached
            seq=[]
            conversions=[]
            for index,(cell,pt) in enumerate(zip(cells,pts,strict=True)):
                (raw,)=pt.findall(qn("c:v"))
                if cell.data_type=="f":
                    from guardrails import converted
                    need(numeric and role=="val" and index==int(pt.get("idx")) and cell.value is not None,"chart formula or sparse point")
                    if cached is None:
                        cached=load_workbook(BytesIO(book.blob),read_only=True,keep_links=False,data_only=True)
                    amount,record=converted(wb,cell,raw.text,cached)
                    need(Decimal(raw.text).is_finite() and Decimal(raw.text)==Decimal(str(amount)),"chart formula vs cache")
                    conversions.append(record)
                    seq.append(amount)
                    continue
                need(index==int(pt.get("idx")) and cell.value is not None and cell.data_type not in ("f","e"),"chart formula or sparse point")
                addr=f"{sheet}!{cell.coordinate}"
                if numeric:
                    need(type(cell.value) in (float,int) and Decimal(raw.text).is_finite() and Decimal(raw.text)==Decimal(str(cell.value)),"numeric cache vs "+addr)
                else:
                    need(raw.text==str(cell.value),"label cache vs "+addr)
                seq.append(cell.value)
            return dict(range=formula.text,values=seq,conversions=conversions)
        rows=[]
        for ser in chart._element.xpath("./c:chart/c:plotArea/*/c:ser"):
            row={k:values(ser,k) for k in ("tx","cat","val")}
            need(len(row['tx']['values'])==1 and len(row['cat']['values'])==len(row['val']['values']),"inconsistent chart lengths")
            rows.append(row)
        need(rows,"missing series")
        return rows
    finally:
        if cached is not None:cached.close()
        wb.close()

def cells(obj):
    return [[c.text for c in row.cells] for row in obj.table.rows]

def table(slide,dst,src,size):
    need(src.has_table,"expected table")
    node=deepcopy(src.element)
    need(not node.xpath('.//a:fld|.//a:blip|.//*[local-name()="oMath"]|.//a:tc[@rowSpan or @gridSpan or @hMerge or @vMerge]'),"inspect merged or complex table")
    need(not any(k.startswith('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}') for e in node.iter() for k in e.attrib),"linked table")
    node.xpath('./p:nvGraphicFramePr/p:cNvPr')[0].set('id',str(dst.shape_id))
    for old in node.xpath('./p:nvGraphicFramePr/p:nvPr/p:ph'):
        old.getparent().remove(old)
    for item,attrs in [(node.xpath('./p:xfrm/a:off')[0],dict(x=dst.left,y=dst.top)),(node.xpath('./p:xfrm/a:ext')[0],dict(cx=dst.width,cy=dst.height))]:
        for name,v in attrs.items():
            item.set(name,str(v))
    for group,key,target in [(node.xpath('.//a:gridCol'),'w',dst.width),(node.xpath('.//a:tr'),'h',dst.height)]:
        amount=sum(int(v.get(key)) for v in group)
        remaining=target
        for i,v in enumerate(group):
            dim=round(target*int(v.get(key))/amount) if i+1<len(group) else remaining
            need(dim>0,"invalid cell dimensions")
            v.set(key,str(dim))
            remaining-=dim
    idx=dst.placeholder_format.idx
    dst._replace_placeholder_with(node)
    obj=slide.placeholders[idx]
    if size:
        for cell in obj.table.iter_cells():
            for p in cell.text_frame.paragraphs:
                p.font.size=Pt(size)
                for run in p.runs:
                    run.font.size=Pt(size)
    return cells(src)
