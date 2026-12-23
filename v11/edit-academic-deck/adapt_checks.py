"""Checks for structured research reports, original graphics and translator handoff."""
import re, hashlib
from decimal import Decimal
from bindings import need

def notes_digest(slide):
    if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
        text=slide.notes_slide.notes_text_frame.text
        return hashlib.sha256(text.encode('utf-8')).hexdigest()
    return None

def margins(rows,pages):
    # Only page labels, short series headings and bibliographic credits are eligible.
    # Recurrence at the same place is necessary but cannot authorize an arbitrary footnote.
    for x in rows:
        page=x['page'];t=' '.join(x['quote'].split());box=x['box']
        repeated={y['page'] for y in rows if y['quote']==x['quote'] and
                  all(abs(a-b)<1 for a,b in zip(y['box'],box))}
        editorial=re.search(r'\b(?:withdraw\w*|errat\w*|supersed\w*|correct\w*|replac\w*|provisional|not|revok\w*|exclu\w*|invalid\w*|retract\w*|warning|draft|notice|table|figure|prior|obsolete|void|reject\w*|cancell?\w*)\b',t,re.I)
        need(not editorial, f'check notice at p. {page} line {x["line"]}')
        serial=re.fullmatch(r'(?:PAGE|RESEARCH NOTE|REPORT|SLIDE|PAGE NUMBER) / ([1-9]\d*)',t)
        if serial and int(serial[1])==page:continue
        heading=box[3]<80 and re.fullmatch(r'[A-Z][A-Z ]{1,20} / [A-Z][a-zA-Z -]{1,55}',t)
        credit=box[1]>700 and re.fullmatch(r'[a-zA-Z .,&-]+ / [a-zA-Z .,&-]+ / DOI 10\.\d{4,9}/[A-Za-z0-9._/-]+ / CC BY \d+\.\d+',t)
        need(not editorial and (heading or credit) and repeated==pages,
             f'check unrecognized margin at p. {page} line {x["line"]}')

def native_scale(g,rows):
    plot=g._chartSpace
    def xp(s):return plot.xpath(s)
    need(not xp('.//c:dLbl|.//c:dispUnits|.//c:logBase|.//c:trendline|.//c:errBars|.//c:dPt|.//c:extLst|.//c:chart/c:title|.//c:externalData/c:autoUpdate[@val="1"]'),
         'review data labels, overlays, scaling or live links')
    need(len(xp('.//c:valAx'))==len(xp('.//c:catAx'))==len(xp('.//c:barChart'))==1 and
         not xp('.//c:orientation[@val!="minMax"]|.//c:delete[@val!="0"]|.//c:tickLblPos[@val="none"]'),
         'unexpected axis orientation, visibility or number')
    for kind in ('min','max'):
        attr=xp('.//c:valAx/c:scaling/c:'+kind+'/@val')
        need(len(attr)==1,'confirm numeric scale '+kind)
        num=Decimal(attr[0])
        need(num.is_finite() and (num==0 if kind=='min' else num>max(Decimal(r[1]) for r in rows[1:])),
             'truncated chart or nonzero axis '+kind)
    need(len(xp('.//c:barChart/c:dLbls'))==len(xp('.//c:dLbls'))==1 and
         xp('.//c:dLbls/c:showVal/@val')==['1'] and xp('.//c:dLbls/c:dLblPos/@val')==['outEnd'],
         'review displayed chart labels')
    for tag in ('valAx','dLbls'):
        fmt=xp('.//c:'+tag+'/c:numFmt')
        need(len(fmt)==1 and fmt[0].get('formatCode')=='0.00' and fmt[0].get('sourceLinked')=='0',
             'verify precision, multiplier or display units for '+tag)

def metric_name(text):
    # Name only. Units come exclusively from the report and data dictionary.
    need(not re.search(r'单位|量纲|毫米|厘米|微米|纳米|分米|公分|千米|千克|毫克|千帕|兆帕|帕斯卡|牛顿|华氏|摄氏|毫秒|小时|百分|公顷|升每|每立方|(?:以|按).+(?:计|为准|计算|表示|给出)',text),
         'review unit or conversion embedded in the metric name')
    need(re.fullmatch(r'[\u3400-\u9fff]{1,22}',text) and not re.search(
        r'(?:米|厘米|毫米|微米|公分|千克|毫克|克|千帕|兆帕|帕斯卡|牛顿|华氏度|摄氏度|毫秒|小时|天|百分比|倍|升|公顷)$',text),
        'review metric name; keep unit and scale separate')
