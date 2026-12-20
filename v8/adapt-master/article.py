"""Reproducible selection, not summarization. Show blocks before transcribing an outline."""
from pathlib import Path
import csv,json,re,sys
from decimal import Decimal
from pptx import Presentation
from pptx.util import Inches,Pt
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE,XL_TICK_LABEL_POSITION,XL_LABEL_POSITION
from contract import digest
from native import need
from evidence import pages,inside

def draft(root,order,material,folder):
    need('starting' not in order,'article order conflicts with starting deck')
    paper=inside(root,order['paper'])
    need(paper.name!='task.md' and '[' not in paper.name and ']' not in paper.name,'ambiguous filename')
    need(not material.get('primary') or inside(root,material['primary'])==paper,'conflicting primary')
    sections=order['sections']
    need(type(sections) is list and sections,'supply a reviewed nonempty selection')
    blocks=pages(paper)
    deck=Presentation()
    deck.slide_width=Inches(12);deck.slide_height=Inches(7.5)
    provenance=[]
    for i,s in enumerate(sections,1):
        need(isinstance(s,dict) and set(s)<={'role','page','title','body','notes','data'},f'slide {i}: inspect selection')
        page=s['page']
        need(type(page) is int and 1<=page<=len(blocks),f'slide {i}: physical page missing')
        group=blocks[page-1]
        def extract(ids):
            need(type(ids) is list and ids and all(type(n) is int and 1<=n<=len(group) for n in ids)
                 and ids==list(range(ids[0],ids[0]+len(ids))),f'slide {i}: check {paper.name} page {page} blocks {ids}')
            return '\n'.join(' '.join(group[n-1].split()) for n in ids)
        title=extract([s['title']]);body=extract(s['body']);note=extract(s['notes'])
        slide=deck.slides.add_slide(deck.slide_layouts[5])
        slide.shapes.title.text=title
        rec=dict(slide=i,file=order['paper'],page=page,selection=s,sha256=digest(paper),title=title,body=body,notes=note)
        provenance.append(rec)
        slide.notes_slide.notes_text_frame.text=note+f' [{paper.name} p. {page}]'
        def box(*nums):return tuple(Inches(n) for n in nums)
        rect=box(.5,1.85,10.8,4.2)
        if 'data' in s:
            spec=s['data']
            need(set(spec)=={'series','csv','unit','decimals'},'specify CSV, series, unit and exact decimals')
            data=inside(root,spec['csv'])
            need(data.suffix.lower()=='.csv' and data==inside(root,material['data']),'bind material.data to selected CSV')
            with data.open(encoding='utf-8-sig',newline='') as f:rows=list(csv.reader(f))
            name,unit,dp=spec['series'],spec['unit'],spec['decimals']
            need(name.strip() and unit.strip() and type(dp) is int and 0<=dp<=8,'review units or precision')
            need(len(rows)>1 and all(len(r)==2 for r in rows) and rows[0][1]==name+'_'+unit,'expected category,series_unit columns')
            names=[r[0] for r in rows[1:]]
            need(len(set(names))==len(names) and all(v.strip() and not v.lstrip().startswith(('=','@')) for v in names+[name]),'invalid category or series')
            vals=[Decimal(r[1]) for r in rows[1:]]
            need(all(v.is_finite() and abs(v)<Decimal('1e100') and Decimal(str(float(v)))==v and Decimal(format(v,f'.{dp}f'))==v for v in vals),'rounding or precision loss')
            rec['table']=rows;rec['data_sha256']=digest(data)
            cd=CategoryChartData();cd.categories=names
            fmt='0'+('.'+'0'*dp if dp else '')
            cd.add_series(name,[float(n) for n in vals],number_format=fmt)
            c=slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED,*box(.52,1.72,6.5,5.05),cd).chart
            c.has_legend=False;c.value_axis.has_title=True
            c.value_axis.axis_title.text_frame.text=f'{name} ({unit})'
            c.category_axis.tick_label_position=XL_TICK_LABEL_POSITION.LOW
            plot=c.plots[0];plot.has_data_labels=True
            labels=plot.data_labels;labels.show_value=True;labels.number_format=fmt
            labels.position=XL_LABEL_POSITION.OUTSIDE_END
            t=slide.shapes.add_table(len(rows),2,*box(7.25,1.82,4.25,3.4)).table
            for row,values in zip(t.rows,rows,strict=True):
                for cell,txt in zip(row.cells,values,strict=True):cell.text=txt
            rect=box(7.25,5.4,4.25,1.15)
        text=slide.shapes.add_textbox(*rect)
        text.text=body
        for p in text.text_frame.paragraphs:p.font.size=Pt(20)
    source=folder/'selected.pptx'
    deck.save(source)
    return source,provenance

if __name__=='__main__':
    for n,blocks in enumerate(pages(Path(sys.argv[1])),1):
        print(json.dumps(dict(page=n,blocks=dict(enumerate(blocks,1))),ensure_ascii=False))
