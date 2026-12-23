"""Read the actual ranges for every category, series and value."""
from decimal import Decimal
from io import BytesIO
import re
from openpyxl import load_workbook
from openpyxl.utils.cell import range_boundaries
from pptx.oxml.ns import qn

def need(ok, why):
    if not ok:
        from creation_intake import Review
        raise Review(why)

def unpack_chart(chart):
    book=chart.chart_workbook.xlsx_part
    need(book is not None,"missing embedded workbook")
    wb=load_workbook(BytesIO(book.blob),read_only=True,keep_links=False,data_only=False)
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
            seq=[]
            for index,(cell,pt) in enumerate(zip(cells,pts,strict=True)):
                need(index==int(pt.get("idx")) and cell.value is not None and cell.data_type not in ("f","e"),"chart formula or sparse point")
                (raw,)=pt.findall(qn("c:v"))
                addr=f"{sheet}!{cell.coordinate}"
                if numeric:
                    need(type(cell.value) in (float,int) and Decimal(raw.text).is_finite() and Decimal(raw.text)==Decimal(str(cell.value)),"numeric cache vs "+addr)
                else:
                    need(raw.text==str(cell.value),"label cache vs "+addr)
                seq.append(cell.value)
            return dict(range=formula.text,values=seq)
        rows=[]
        for ser in chart._element.xpath("./c:chart/c:plotArea/*/c:ser"):
            row={k:values(ser,k) for k in ("tx","cat","val")}
            need(len(row['tx']['values'])==1 and len(row['cat']['values'])==len(row['val']['values']),"inconsistent chart lengths")
            rows.append(row)
        need(rows,"missing series")
        return rows
    finally:
        wb.close()

def cells(obj):
    return [[c.text for c in row.cells] for row in obj.table.rows]
