"""Independent worksheet semantics after targeted OOXML edits."""
import openpyxl,io
from decimal import Decimal
from legacy.opc import Package,check_formulas
from sync import Pack, must,NS

def snap_wb(wb):
    sheets = {}
    for ws in wb.worksheets:
        cells = {}
        for row in ws.iter_rows():
            for cell in row:
                if cell.value is not None or getattr(cell, "has_style", False):
                    cells[cell.coordinate] = (repr(cell.value), cell.data_type, cell.number_format)
        sheets[ws.title] = {"cells": cells, "merged": sorted(str(x) for x in ws.merged_cells.ranges),
            "freeze": str(ws.freeze_panes) if ws.freeze_panes else None, "state": ws.sheet_state,
            "row_hidden": sorted(k for k, v in ws.row_dimensions.items() if v.hidden),
            "col_hidden": sorted(k for k, v in ws.column_dimensions.items() if v.hidden)}
    return {"order": [w.title for w in wb.worksheets], "sheets": sheets}

def verify_book(before,after,changes):
    result=[]
    src,dst=Pack(before),Pack(after)
    for name,original in src.raw.items():
        if not name.lower().endswith('.xlsx') or original==dst.raw[name]:continue
        changes_here=[e for e in changes if e['kind']=='workbook' and e['part'].startswith(name+'!')]
        must(changes_here,'缺工作簿变更依据 '+name)
        def snapshot(blob):
            with io.BytesIO(blob) as f:
                book=openpyxl.load_workbook(f,data_only=False)
                must(sum(s.max_row*s.max_column for s in book.worksheets)<=300000,'请人工核对大型或稀疏的内嵌工作簿')
                observed=snap_wb(book)
                book.close()
                return observed
        base=snapshot(original);latest=snapshot(dst.raw[name])
        expected=Package(original)
        for item in changes_here:
            address=item['cell']
            sheet,cell=address.rsplit('!',1)
            check_formulas(expected,'xl/workbook.xml',sheet,cell,registered=bool(item.get('run')))
            a=base['sheets'][sheet]['cells'];b=latest['sheets'][sheet]['cells']
            v,t,fmt=a[cell];x,u,fmt2=b[cell]
            must(t==u=='n' and fmt==fmt2 and Decimal(v)==Decimal(item['before'])
                 and Decimal(x)==Decimal(item['new']), name+' '+address+' 独立读回数值或格式不符')
            a[cell]=b[cell]
            result.append(dict(workbook=name,address=address,before=v,after=x,
                number_format=fmt,formula=item['formula'],source=item['source'],source_row=item['line'],
                sheets=base['order'],hidden=[k for k,v in base['sheets'].items() if v['state']!='visible']))
        must(base==latest,name+' 关联表、其他位置、类型或数字格式改变')
    must(len(result)==sum(e['kind']=='workbook' for e in changes),'无法重新绑定工作簿更正记录')
    return result
