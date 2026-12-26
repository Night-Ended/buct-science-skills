"""Operator-reviewed plan for a data dictionary and a rectangular series with annual identifiers."""
from pathlib import Path
from calendar import month_name, month_abbr
from fractions import Fraction
from decimal import Decimal
import csv, re
from contract import parse, digest
from bindings import need

def series(plan,data,document,task,meta,order,source_lines):
    spec=parse(plan)
    need(set(spec)==set('index starts span measures question region limit'.split()),'check the exact plan fields')
    raw=list(source_lines(document))
    need(raw and len(raw)<=40 and all(t['page']==1 for t in raw),'review the original document')
    need(not any(re.match(r'(?:Table\b|Research question\b|Results\b|Methods\b|Limitations\b)',r['quote'],re.I) for r in raw),
         'Do not bypass published tables or article checks')
    for key in ('question','region','limit'):
        value=spec[key]
        need(isinstance(value,str) and value.isprintable() and value.strip() and len(value)<=52,'review the presentation framing')
        if key!='question':
            need(not re.search(r'\d',value),'no additional claims')
    starts=spec['starts'];width=spec['span']
    need(isinstance(starts,list) and 2<=len(starts)<=5 and type(width)is int and 2<=width<=100 and all(type(x)is int and 1000<=x<=9999 for x in starts),'invalid group definition')
    need(all(x+width==y for x,y in zip(starts,starts[1:])),'overlap or gap in proposed groups')
    rule=re.findall(r'(\d+)[ -]year (?:blocks|windows|periods) starting in ([\d, and]+)(?=[.])',task,re.I)
    need(len(rule)==1 and int(rule[0][0])==width and list(map(int,re.findall(r'\d+',rule[0][1])))==starts,
         'group limits disagree with the instruction')
    need(re.search(r'\bone (?:observation|reading|value) per year\b',task,re.I) and re.search(r'\baverag(?:e|ing)|\bmeans?\b',task,re.I),
         'confirm equal weighting and arithmetic mean')
    with data.open(encoding='utf-8-sig',newline='')as s:
        rows=list(csv.reader(s,strict=True))
    need(1<len(rows)<=10001,'unsupported series size')
    names=rows[0]
    need(len(set(names))==len(names) and all(n.strip()==n and n for n in names),'invalid header')
    need(spec['index'] in names,'unknown year field')
    col=names.index(spec['index'])
    years={}
    for i,row in enumerate(rows[1:],2):
        need(len(row)==len(names) and re.fullmatch(r'[1-9]\d{3}',row[col]),'review year on record '+str(i))
        y=int(row[col])
        need(y not in years,'duplicate year '+str(y)+' at record '+str(i))
        years[y]=(i,row)
    need(min(years)==starts[0] and max(years)>=starts[-1]+width-1 and max(years)<starts[-1]+2*width and len(years)==max(years)-min(years)+1,
         'incomplete groups, extra periods or missing years')
    skipped=[dict(year=y,record=years[y][0])for y in sorted(years)if y>=starts[-1]+width]
    if skipped:
        need(re.search(r'\bexclude the incomplete final (?:block|period|window)\b',task,re.I),'unconfirmed excluded tail')
    measures=spec['measures']
    need(isinstance(measures,list) and 1<=len(measures)<=4 and len(measures)+3==order['count'],'check slide count')
    units=meta['units']
    need(set(units)=={m['field'] for m in measures} and len(units)==len(measures) and len(set(units.values()))==1,'check required measures and units')
    unit=next(iter(units.values()))
    need(unit and len(unit)<=10,'check displayed unit')
    vals=[];tokens=[];largest=Decimal('0')
    for m in measures:
        field=m['field'];label=m['label']
        need(set(m)=={'field','label'}and field in names and field!=spec['index'] and isinstance(label,str) and len(label)<=24 and label.strip(),'unverified measurement')
        token=re.search(r'(?<!\w)'+re.escape(label)+r'(?!\w)',task,re.I)
        need(token is not None,'find the label in the task')
        tokens.append(token.start())
        valid={label.casefold()}
        for i in range(1,13):
            if label.casefold()==month_name[i].casefold():valid.add(month_abbr[i].casefold())
        need(field.casefold() in valid,'ambiguous label-to-column mapping')
        j=names.index(field);points=[]
        for y in starts:
            ids=[];numbers=[]
            for year in range(y,y+width):
                i,row=years[year]
                need(re.fullmatch(r'\d{1,10}(?:\.\d{1,15})?',row[j]),'review nonpositive scale, missing value or nondecimal at record '+str(i))
                numbers.append(Fraction(row[j]));ids.append(i)
            value=sum(numbers)*100/width
            mean=Decimal((2*value.numerator+value.denominator)//(2*value.denominator))/100
            largest=max(largest,mean)
            points.append(dict(group=f'{y}–{y+width-1}',count=width,mean=format(mean,'.2f'),column=j+1,records=ids))
        vals.append((m,points))
    need(tokens==sorted(set(tokens)) and largest>0,'review requested page order or scale')
    credit=meta.get('credit','')
    need(credit and len(credit)<=200,'check data credit')
    source=dict(document=meta['primary'],data=meta['data'],index=spec['index'],index_column=col+1,
                first=starts[0],last=starts[-1]+width-1,span=width,excluded=skipped,
                plan_sha256=digest(plan),header=names,credit=credit,source_lines=raw,
                framing='operator wording, not a quotation or a published result')
    def text(role,title,lines):
        return dict(kind=role,title=title,display=lines,words=' '.join([title]+lines))
    short_credit=credit.split('. ')[0].strip()
    need(len(short_credit)<=85,'shorten the credit in a reviewed plan')
    seq=[text('question',spec['question'],[short_credit,f'{starts[0]}–{starts[-1]+width-1}   /   '+', '.join(m['label']for m in measures),spec['region'].replace('; ', ', ')]),
         text('methods',f'{len(starts)} periods of {width} years',['   /   '.join(f'{i}–{i+width-1}' for i in starts),'Use one reading per year for each measure.',
         'Average first, then round half up to two decimals.',
         f'{len(skipped)} years outside the complete periods.' if len(skipped)!=1 else f"{skipped[0]['year']} is outside the complete periods."])]
    for m,points in vals:
        cap=f"Mean ({unit})   /   n = {width} per period"
        display=[Decimal(x['mean']) for x in points]
        title=f"{m['label']} means span {min(display):.2f} to {max(display):.2f} {unit}" if min(display)!=max(display) else f"{m['label']} means all round to {min(display):.2f} {unit}"

        seq.append(dict(kind='table',label=m['field'],name=m['label'],points=points,scale=unit,
                        title=title,
                        head={'quote':cap},words=m['label']+'. '+' '.join(
                         f"{p['group']} averaged {p['mean']} {unit} across {p['count']} years."for p in points),
                        maximum=float(largest)*1.35))
    conclusion=['The groups describe this record only.']
    if len(vals)==2 and re.search(r'\bcompare\b',task,re.I):
        a,b=(names.index(m['field']) for m in measures)
        differences=[]
        for start in starts:
            dif=sum(Fraction(years[y][1][a])-Fraction(years[y][1][b]) for y in range(start,start+width))/width
            hundred=abs(dif)*100
            rounded=Decimal((2*hundred.numerator+hundred.denominator)//(2*hundred.denominator))/100
            differences.append(dict(start=start,end=start+width-1,exact=str(dif),display=format(-rounded if dif<0 and rounded else rounded,'.2f')))
        source['contrast']=dict(columns=[a+1,b+1],groups=differences,method='difference of unrounded block means')
        conclusion=[measures[0]['label']+' minus '+measures[1]['label']+' ('+unit+'), in period order',
                    '   /   '.join(t['display'] for t in differences)]
    end=text('limitations','Limits of the comparison',conclusion+[spec['limit'],'Period means hide variation between years.'])
    if 'contrast' in source:
        end['words']+=' We subtract the two means before rounding.'
    seq.append(end)
    return seq,source
