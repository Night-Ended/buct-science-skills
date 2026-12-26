"""Keep a generated source line separate from existing slide, layout and master objects."""
import fitz
from pptx.util import Pt
from pptx.enum.text import MSO_AUTO_SIZE,PP_ALIGN,MSO_ANCHOR
from pptx.enum.shapes import PP_PLACEHOLDER as PH

def obstacles(slide):
    layout=slide.slide_layout
    for layer,shapes in [('slide',slide.shapes),('layout',layout.shapes),('master',layout.slide_master.shapes)]:
        for shape in shapes:
            if layer!='slide' and shape.is_placeholder:
                # Template prompts are not drawn. Preserve date, page and footer space
                # when populated by real fields or distinct template text.
                if shape.placeholder_format.type not in (PH.FOOTER,PH.DATE,PH.SLIDE_NUMBER):
                    continue
                if not shape.has_text_frame or not shape.text.strip():
                    continue
                if shape._element.xpath('.//a:fld') and not shape._element.xpath('.//a:r/a:t'):
                    continue
            bounds=shape.left,shape.top,shape.width,shape.height
            if any(x is None for x in bounds):continue
            x,y,w,h=(v/12700 for v in bounds)
            yield fitz.Rect(x,y,x+w,y+h)

def place(prs,slide,citation):
    width,height=prs.slide_width/12700,prs.slide_height/12700
    occupied=list(obstacles(slide))
    # Leave the marker legible at 12pt. No shrinking, editing of the master or moving the chart.
    size=12
    required=max(94,sum(13 if ord(c)>255 else 1.16*fitz.get_text_length(c,fontsize=size) for c in citation)+16)
    for bottom in (10,34,58):
        top=height-bottom-22
        gaps=[(32,width-32)]
        for box in occupied:
            if box.y1+5<=top or box.y0-5>=top+22:continue
            free=[]
            for lo,hi in gaps:
                if box.x0-9>=lo+required:free.append((lo,min(hi,box.x0-9)))
                if box.x1+9<=hi-required:free.append((max(lo,box.x1+9),hi))
            gaps=free
        choices=[(b-a,a,b) for a,b in gaps if b-a>=required]
        if not choices:continue
        length,left,right=max(choices)
        # Keep the source at the left margin where clear, otherwise use the right edge.
        right_align=left>32
        length=min(length,required+28)
        x=right-length if right_align else left
        strip=slide.shapes.add_textbox(Pt(x),Pt(top),Pt(length),Pt(22))
        strip.name='Evidence citation'
        frame=strip.text_frame
        frame.word_wrap=False;frame.auto_size=MSO_AUTO_SIZE.NONE
        frame.margin_left=frame.margin_right=frame.margin_top=frame.margin_bottom=0
        frame.vertical_anchor=MSO_ANCHOR.MIDDLE
        frame.text=citation
        para=frame.paragraphs[0];para.font.size=Pt(size)
        para.alignment=PP_ALIGN.RIGHT if right_align else PP_ALIGN.LEFT
        return strip.shape_id
    return None

def inspect(page,slide):
    scale_x,scale_y=page.rect.width/slide.part.package.presentation_part.presentation.slide_width,page.rect.height/slide.part.package.presentation_part.presentation.slide_height
    strips=[s for s in slide.shapes if s.name=='Evidence citation']
    if len(strips)!=1:return dict(problem='No unique clear source position. Check the evidence map.')
    s=strips[0]
    box=fitz.Rect(s.left*scale_x,s.top*scale_y,(s.left+s.width)*scale_x,(s.top+s.height)*scale_y)
    spans=[sp for b in page.get_text('dict',flags=0)['blocks'] for line in b.get('lines',[]) for sp in line['spans'] if sp['text'].strip()]
    def flat(t):return ''.join(t.split())
    source=[sp for sp in spans if flat(sp['text'])==flat(s.text) and box.intersects(fitz.Rect(sp['bbox']))]
    evidence=dict(source=s.text,object=s.shape_id,box=list(box))
    if len(source)!=1:
        return dict(**evidence,problem='Citation is not uniquely readable in the exported area.')
    ink=fitz.Rect(source[0]['bbox'])
    blocked=[sp['text'] for sp in spans if sp is not source[0] and (ink+(-3,-2,3,2)).intersects(fitz.Rect(sp['bbox']))]
    evidence.update(rendered=list(ink),overlap=blocked)
    if blocked or not (box+(-1,-1,1,1)).contains(ink):evidence['problem']='Inspect rendered source line spacing.'
    return evidence
