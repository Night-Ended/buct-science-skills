"""Run offline microtests on generated data. No sample input or ready-made answer."""
import tempfile
from pathlib import Path

import fitz
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.util import Inches

import richtext
from bindings import matrix, address
from samples import grant
from contract import destinations


def refused(fn, *args):
    try:
        fn(*args)
    except ValueError:
        return
    raise AssertionError('ambiguous or reserved input was accepted')


def run():
    if not __debug__:
        raise RuntimeError('enable assertions')
    text = '模板仅有示例页，必须全部替换。'
    assert grant(text, dict(instruction=text)) == text
    assert not grant(text, dict(instruction=text,replace_samples=False))
    assert not grant(text, dict(instruction=text,excluded=[1]))
    assert not grant(text, dict(instruction=text+'保护第2页。'))
    for suffix in ['保护封面。','第2页不得修改。','删除授权已撤销。','上述仅为示例。','Except the first page.']:
        assert not grant(text+suffix, dict(instruction=text+suffix))
    with tempfile.TemporaryDirectory() as d:
        dest = Path(d)
        for path in ['../source.pptx','proof/fig.pptx','a//b.pptx','a.pdf','./a.pptx']:
            refused(destinations,dict(output_contract=dict(editable_source=dict(value=path))),dest)
        (dest/'busy.pptx').write_text('reserved')
        refused(destinations,dict(output_contract=dict(editable_source=dict(value='busy.pptx'))),dest)
    doc = Presentation()
    slide = doc.slides.add_slide(doc.slide_layouts[6])
    def box(y):
        return slide.shapes.add_textbox(0, Inches(y), Inches(5), Inches(1)).text_frame
    original, target = box(1), box(2)
    original.text = 'Visible change'
    original.paragraphs[0].runs[0].font.color.rgb = RGBColor(15,32,104)
    target.text = original.text
    richtext.put(target,original.text,richtext.read(original))
    assert target.paragraphs[0].runs[0].font.color.rgb == RGBColor(15,32,104)
    with fitz.open() as pdf:
        page=pdf.new_page()
        def draw(top):
            for i, row in enumerate([('Depth (mm)','Core B','Core A'),('Rim','8','8'),('Tip','6','-4')]):
                for j, value in enumerate(row):
                    page.insert_text((40+120*j,top+24*i),value)
        draw(50)
        axis, cells, corner=matrix(page,{'Core A','Core B'},{'Tip','Rim'})
        assert cells['Tip','Core A']['value']=='-4' and cells['Tip','Core B']['value']=='6'
        assert cells['Rim','Core B']['pdf_cell']==[2,2] and axis=='Depth (mm)'
        assert address("'Two groups'!$F$4:$G$4",1)=="'Two groups'!G4"
        assert address("column 3",1)=='R3C3'
        draw(180)
        refused(matrix,page,{'Core A','Core B'},{'Tip','Rim'})
    print('Matrix identity, duplicate sources, color, path and sample permissions passed.')


if __name__ == '__main__':
    run()
