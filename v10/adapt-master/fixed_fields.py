"""Visible master decoration is already inherited. Never duplicate it on-slide."""
from pptx.enum.shapes import PP_PLACEHOLDER as P


def decoration(layout, kind, label=True):
    if kind not in (P.FOOTER,P.SLIDE_NUMBER):
        return None
    master=layout.slide_master
    show=layout._element.get('showMasterSp','1') in ('1','true')
    visible=[]
    for layer in (layout,master):
        if layer is master and not show:
            continue
        if kind==P.SLIDE_NUMBER and layer._element.xpath('.//p:grpSp//a:fld[@type="slidenum"]'):
            raise ValueError('review grouped page numbers')
        for shape in layer.shapes:
            if shape.is_placeholder or not shape.has_text_frame:
                continue
            fields=shape.element.xpath('.//a:fld[@type="slidenum"]')
            if (kind==P.SLIDE_NUMBER and fields) or (kind==P.FOOTER and shape.text==label):
                visible.append((layer,shape))
    if not visible:
        return None
    if len(visible)!=1 or any(x.placeholder_format.type==kind for x in layout.placeholders):
        raise ValueError('conflicting inherited fields on '+layout.name)
    layer,shape=visible[0]
    if layer is not master or shape.rotation or shape.element.xpath('.//p:cNvPr[@hidden="1" or @hidden="true"]|.//a:hlinkClick'):
        raise ValueError('check visibility and scope of inherited field')
    if kind==P.SLIDE_NUMBER:
        fields=shape.element.xpath('.//a:fld')
        if len(fields)!=1 or len(fields[0].xpath('./a:t'))!=1 or shape.element.xpath('.//a:r|.//a:br'):
            raise ValueError('complex master number')
    return shape


def compatible(layout,cfg):
    for kind,value in [(P.FOOTER,cfg.get('footer')),(P.SLIDE_NUMBER,cfg.get('page_numbers'))]:
        if not value:
            continue
        try:
            fixed=decoration(layout,kind,value)
        except ValueError:
            return False
        if fixed is None and not any(x.placeholder_format.type==kind for x in layout.placeholders):
            return False
    return True
