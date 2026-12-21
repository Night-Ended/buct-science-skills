"""Preserve semantic run boundaries while allowing the receiving theme to supply fonts."""
import re
from pptx.opc.constants import RELATIONSHIP_TYPE as RT
from pptx.enum.shapes import MSO_SHAPE_TYPE as T
from pptx.oxml.ns import qn

def check(ok, why):
    if not ok:
        raise ValueError("manual review: " + why)

def read(frame):
    """Describe supported paragraphs without retaining source style/relationship IDs."""
    tx = frame._txBody
    check(not tx.xpath(".//a:fld|.//*[local-name()='oMath' or local-name()='oMathPara' or local-name()='AlternateContent']"), "field or formula")
    check(not tx.xpath(".//a:hlinkClick|.//a:hlinkMouseOver|.//a:hlinkHover"), "linked text")
    check(not tx.xpath(".//*[@baseline and not(self::a:rPr and parent::a:r)]"), "inherited or break baseline")
    check(not tx.xpath(".//a:buAutoNum|.//a:buBlip|.//a:buChar|.//a:tabLst|.//a:highlight"), "list or highlighted text")
    check(not tx.xpath(".//a:bodyPr[@vert and @vert!='horz']|.//a:bodyPr[@rot and @rot!='0']"), "oriented text")
    result = []
    for par in frame.paragraphs:
        spans = []
        for node in par._p:
            if node.tag in [qn("a:pPr"), qn("a:endParaRPr")]:
                continue
            if node.tag == qn("a:br"):
                spans.append(None)
                continue
            check(node.tag == qn("a:r") and len(node.xpath("./a:t")) == 1, "unknown text object")
            props = node.xpath("./a:rPr")
            check(len(props) <= 1, "multiple run styles")
            attrs = {}
            if props:
                raw = props[0]
                check(all(n.tag in (qn("a:latin"),qn("a:ea"),qn("a:cs"),qn("a:solidFill")) for n in raw),
                      "inline color, effect, symbol or link")
                check(not any(re.search("(?i)symbol|wingdings|webdings",n.get("typeface","")) for n in raw),
                      "symbol font")
                check(set(raw.attrib) <= {"lang","altLang","sz","baseline","b","i","u","strike","dirty","smtClean","err","noProof","kumimoji","kern","normalizeH","smtId"}, "complex run properties")
                attrs = {k:raw.get(k) for k in ("baseline","b","i","u","strike","lang","altLang") if raw.get(k) is not None}
                fills=raw.xpath("./a:solidFill")
                check(len(fills)<=1, "multiple text fills")
                if fills:
                    fill=fills[0]
                    check(len(fill)==1 and fill[0].tag==qn("a:srgbClr") and not len(fill[0])
                          and set(fill[0].attrib)=={"val"} and re.fullmatch("[A-Fa-f0-9]{6}",fill[0].get("val","")),
                          "modified color, effects or inherited color")
                    attrs["literal_rgb"]=fill[0].get("val").upper()
                if "baseline" in attrs:
                    v = attrs["baseline"]
                    check(re.fullmatch(r"[+-]?\d{1,7}", v) and -100000 <= int(v) <= 100000, "invalid baseline")
            spans.append([node.xpath("./a:t")[0].text or "", attrs])
        result.append([par.level, spans])
    return result

def put(frame, text, spec):
    check(len(frame.paragraphs) == len(spec), "paragraph boundary")
    for par,(level,spans) in zip(frame.paragraphs, spec):
        par.clear()
        if level:
            par.level = level
        for item in spans:
            if item is None:
                par.add_line_break()
            else:
                run = par.add_run()
                run.text = item[0]
                if item[1]:
                    rpr = run._r.get_or_add_rPr()
                    for key,value in item[1].items():
                        if key=="literal_rgb":
                            from pptx.dml.color import RGBColor
                            run.font.color.rgb=RGBColor.from_string(value)
                        else:
                            rpr.set(key,value)
    check(frame.text == text and read(frame) == spec, "run writeback")

def inspect_slide(slide):
    check(not slide.element.xpath(".//*[local-name()='AlternateContent' or local-name()='oleObj' or local-name()='videoFile' or local-name()='audioFile' or local-name()='oMath' or local-name()='oMathPara']"), "embedded or math object")
    for ancestor in (slide.slide_layout, slide.slide_layout.slide_master):
        check(not ancestor.element.xpath(".//*[@baseline and not(@baseline='0')]"), "layout or master baseline")
    for obj in slide.shapes:
        check(obj.shape_type!=T.GROUP and not obj.rotation, "group or rotation")
        if obj.element.tag != qn("p:pic"):
            check(not obj.element.xpath(".//*[@flipH='1' or @flipH='true' or @flipV='1' or @flipV='true']"), "review reflected non-image object")
        if obj.has_table:
            for cell in obj.table.iter_cells():
                read(cell.text_frame)
            continue
        if obj.has_text_frame:
            check(obj.is_placeholder or (obj.shape_type == T.TEXT_BOX and obj.text.strip()), "freeform or empty decoration")
            read(obj.text_frame)
        else:
            check(obj.has_chart or obj.element.tag == qn("p:pic"), "unsupported non-text object")
    if slide.has_notes_slide:
        ns = slide.notes_slide
        check(not ns.element.xpath(".//a:hlinkClick|.//a:hlinkMouseOver|.//a:hlinkHover"), "notes link")
        check(not ns.part.part_related_by(RT.NOTES_MASTER)._element.xpath(".//*[@baseline and not(@baseline='0')]"), "notes master baseline")
        for obj in ns.shapes:
            check(obj.is_placeholder, "additional notes object")
            if obj.has_text_frame and obj.text.strip() and obj.placeholder_format.idx != ns.notes_placeholder.placeholder_format.idx:
                check(obj.element.xpath('.//a:fld[@type="slidenum"]'), "unmapped notes text")
        if ns.notes_text_frame is not None:
            read(ns.notes_text_frame)
