"""Estimate local contrast on the actual PDF. Preserve target theme even on fallback."""
import re,fitz
from collections import Counter
from zipfile import ZipFile
from lxml import etree as ET

def luminance(rgb):
    v=[n/255 for n in rgb]
    return sum(a*(b/12.92 if b<=.04045 else ((b+.055)/1.055)**2.4) for a,b in zip([.2126,.7152,.0722],v))

def backdrop(page, span, previous):
    """Resolve low-resolution sampling noise only on plain, visually empty backgrounds."""
    from collections import Counter
    rect=fitz.Rect(span['bbox']) & page.rect
    if rect.is_empty or rect.width*rect.height>30000 or previous!=(255,255,255):
        return None
    # Reject mixed regions, including white-over-image pages. No changes to the PDF.
    # Impress can paint the white slide twice before drawing any glyphs.
    # Only accept an opaque white fill covering the sample, never raster art,
    # transparency, strokes, shading or foreground paint over the text.
    fills={x['seqno']:x for x in page.get_drawings() if 'seqno' in x}
    text_seen=False
    for i,(op,bounds) in enumerate(page.get_bboxlog()):
        if not rect.intersects(fitz.Rect(bounds)):
            continue
        if op in ('fill-text','stroke-text','ignore-text'):
            text_seen=True
            continue
        x=fills.get(i,{})
        if (text_seen or op!='fill-path' or x.get('type')!='f'
                or x.get('fill_opacity')!=1 or tuple(x.get('fill') or ())!=(1,1,1)
                or not fitz.Rect(bounds).contains(rect)):
            return None
    hi=page.get_pixmap(matrix=fitz.Matrix(3,3),clip=rect,alpha=False)
    pix=hi.samples
    values=Counter(zip(pix[0::3],pix[1::3],pix[2::3]))
    if not values:return None
    mode,count=values.most_common(1)[0]
    return count/sum(values.values()) if mode==previous else None


def inspect(source,pdf,report,order):
    rows=[];warnings=[]
    with ZipFile(source) as z,fitz.open(pdf) as doc:
        for p,s in zip(doc,report['slides'],strict=True):
            n=p.number+1
            root=ET.fromstring(z.read(s['theme'].lstrip('/')),ET.XMLParser(resolve_entities=False,no_network=True))
            fonts={a:root.xpath('//*[local-name()="'+a+'"]/*[local-name()="latin"]/@typeface') for a in ['majorFont','minorFont']}
            expected=set(f for names in fonts.values() for f in names if f)
            key=lambda x:re.sub(r'[\s_-]+','',x.casefold())
            missing=[name for name in sorted(expected) if not any(key(a).startswith(key(name)) for a in s['fonts'])]
            if missing and re.search('[A-Za-z]',p.get_text()):
                warnings.append(f'p.{n}: check substitution or unused theme font {missing}; PDF {s["fonts"]}')
            pix=p.get_pixmap(alpha=False)
            spans=[];risks=[];unclear=[];advisory=[]
            numbers=[]
            for ph in s['shapes']:
                if ph.get('role','').startswith('SLIDE_NUMBER') and ph.get('text')==str(n):
                    x,y,w,h=[c/12700 for c in ph['box']]
                    numbers.append(fitz.Rect(x,y,x+w,y+h))
            for block in p.get_text('dict',flags=0)['blocks']:
                for line in block.get('lines',[]):
                    for sp in line['spans']:
                        if not sp['text'].strip():continue
                        x,y,r,b=(fitz.Rect(sp['bbox']) & p.rect).irect
                        colors=Counter(pix.pixel(i,j) for i in range(max(0,x),min(r,pix.width),2)
                                       for j in range(max(0,y),min(b,pix.height),2))
                        if not colors:
                            unclear.append(sp['text']);continue
                        bg,count=colors.most_common(1)[0]
                        fg=fitz.sRGB_to_rgb(sp['color'])
                        a,c=sorted([luminance(fg),luminance(bg)])
                        ratio=(c+.05)/(a+.05)
                        minimum=3 if sp['size']>=18 or (sp['flags']&16 and sp['size']>=14) else 4.5
                        share = count/sum(colors.values())
                        fine = backdrop(p,sp,bg) if share<.42 else None
                        if share<.42 and (fine is None or fine<.42):
                            unclear.append(sp['text'])
                        in_number=sp['text'].strip()==str(n) and any(box.contains(fitz.Point((x+r)/2,(y+b)/2)) for box in numbers)
                        if ratio<minimum:
                            risks.append(sp['text'])
                            if in_number and ratio>=3 and not order.get('strict_contrast',False):
                                advisory.append(sp['text'])
                        spans.append(dict(text=sp['text'],box=sp['bbox'],font=sp['font'],pt=sp['size'],ink=fg,
                                          slide_number=in_number,modal_background=bg,mode_share=share,high_res_white_share=fine,ratio=round(ratio,3),target=minimum,alert=ratio<minimum))
            if len(risks)>len(advisory):warnings.append(f'p.{n}: low estimated contrast, inspect {risks[:4]}')
            if unclear:warnings.append(f'p.{n}: mixed background, inspect {unclear[:4]}')
            rows.append(dict(page=n,theme_latin=fonts,pdf_fonts=s['fonts'],not_observed=missing,
                             low_contrast=risks,number_advisory=advisory,mixed_background=unclear,spans=spans))
    return rows,warnings
