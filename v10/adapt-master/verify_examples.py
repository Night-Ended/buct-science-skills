"""Run offline microtests on generated data. No sample input or ready-made answer."""
import tempfile
from pathlib import Path

import fitz
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.util import Inches

import richtext
from bindings import matrix, address
from samples import assess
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
    for sentence in [text,'The template contains only demo slides. Replace all of them.']:
        proof=dict(quote=sentence[:-1],reviewed_all_as_samples=True)
        assert not assess(sentence,dict(instruction=sentence))
        assert assess(sentence,dict(instruction=sentence),proof)==sentence[:-1]
        assert not assess(sentence,dict(instruction=sentence,replace_samples=False),proof)
        assert not assess(sentence,dict(instruction=sentence,excluded=[1]),proof)
        for veto in ['末页须保留。','保护封面。','Preserve slide 2.','Permission revoked.','除第2页外。']:
            assert not assess(sentence+veto,dict(instruction=sentence+veto),proof)
    from bindings import align
    from caption import review,axis_review
    refused(align,'Count',[('First',['A','B'],[1,2],'column 2'),('Other',['B','A'],[4,3],'column 3')])
    assert 'differ' in axis_review('','Delay (s)','Delay (ms)')
    assert axis_review('','Curve (estimated)','Sample')
    test,issues=review('Fig. 7. Pressure','See Figure 8', [('Figure 8. Pressure',[0,0,1,1])])
    assert any('notes Figure 8' in item for item in issues)
    assert any('source caption Figure 8' in item for item in issues)
    assert test['caption_conflict']
    test,issues=review('图1. 对照','见图2所示。',[('图2. 对照',[0,0,1,1])])
    assert test['note_figures']==['2'] and test['caption_conflict']
    test,issues=review('Figure 1. Differences','See Figure 1', [('Figure 1. Differences',[0,0,1,1])])
    assert not issues and not test['caption_conflict']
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
