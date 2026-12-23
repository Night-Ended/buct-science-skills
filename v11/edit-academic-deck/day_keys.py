"""Reconcile one-record-per-date reports with the raw rows before either filter."""
import re
from datetime import date
from bindings import need

MONTHS = 'January February March April May June July August September October November December'.split()
ALIASES = {k.lower():i for i,m in enumerate(MONTHS,1) for k in (m,m[:3])}
ALIASES['sept'] = 9
NAME = '(?:'+'|'.join(sorted(ALIASES,key=len,reverse=True))+r')\.?'
SPAN = re.compile(r'\b('+NAME+r')\s*(?:to|through|[-–—])\s*('+NAME+r')\s*,?\s+([0-9]{4})\b',re.I)


def as_month(text):
    token=text.strip().casefold().removesuffix('.')
    if token in ALIASES:
        return ALIASES[token]
    m=re.fullmatch(r'm?(0?[1-9]|1[0-2])',token)
    return int(m[1]) if m else None


def statements(seq,task):
    # Retain all physical line anchors, including for a range across a line break.
    paragraphs=[('task',[('task.md',task)])]
    for s in seq:
        if s['kind']!='table':
            paragraphs.append((s['kind'],[(f"p. {x['page']} line {x['line']}",x['quote']) for x in s['body']]))
    for role,items in paragraphs:
        text='';markers=[]
        for at,line in items:
            entry=' '.join(line.split())
            markers.append((len(text),len(text)+len(entry),at))
            text+=entry+' '
        yield role,text,markers


def verify(headers,records,group,labels,seq,task):
    passages=list(statements(seq,task))
    combined=' '.join(t for _,t,_ in passages)
    daily=r'\b(?:(?:each|every|one|per|a single)\s+(?:calendar\s+)?(?:day|date)|daily\s+(?:csv|records?|observations?|readings?|measurements?)|one\s+(?:row|record|reading)\s+(?:for|a)\s+(?:day|date))\b'
    monthly=r'\b(?:month(?:ly|s)?|by\s+(?:calendar\s+)?month)\b'
    if not re.search(daily,combined,re.I):
        return None
    known_months=all(as_month(x) for x in labels.values())
    need(known_months or re.search(monthly,combined,re.I),'daily records need an explicit monthly grouping')
    against=(r'\b(?:(?:weekly|quarterly|annual|yearly|hourly|daily)\s+(?:mean|count|average|summar|group|result)'
             r'|(?:by|per|for (?:each|every))\s+(?:calendar\s+)?(?:week|quarter|year|hour)\b)')
    spans=[]
    for role,text,markers in passages:
        def location(m):
            return ' + '.join(p for l,r,p in markers if l<m.end() and r>m.start())
        for conflict in re.finditer(against,text,re.I):
            need(False,location(conflict)+' check conflicting reporting interval: '+conflict[0])
        for match in SPAN.finditer(text):
            loc=location(match)
            # A publication or comparison period cannot date the current readings.
            begin=next(l for l,r,p in markers if l<=match.start()<r)
            prefix=text[begin:match.start()].strip()
            context=re.split(r'[.!?;]\s+',text[:match.start()])[-1].strip()
            background=r'\b(?:other|past|previous\w*|prior|earlier|published|historical|external|pilot|future|planned|forecast|next|unrelated)\b'
            if re.search(background,context,re.I):
                need(not re.search(r'\b(?:our|current|this study|this comparison)\b',context,re.I),
                     loc+' unclear which sample the dates refer to')
                continue
            if role=='limitations':
                need(False,loc+' check whether the stated interval is for this sample')
            wording=r'\b(?:observation(?:s| period| window)?|readings?|measured|observed|measurements?|collected|survey(?: period)?|data collection|study period|monitoring|sampling|recorded)\b'
            title=role=='question' and re.fullmatch(r"[\w' -]{1,58},",prefix) and not re.search(r'\b(?:study|paper|literature|citation|review|source|published|publication|compared|versus)\b',prefix,re.I)
            need(title or re.search(wording,context,re.I),loc+' ambiguous time span, verify the observation period')
            a,b,y=as_month(match[1]),as_month(match[2]),int(match[3])
            need(a and b and a<=b and 1<=y<=9999,loc+' unsupported monthly period')
            spans.append((a,b,y,loc,match[0]))
    need(len(set(x[:3] for x in spans))<=1,'check conflicting observation periods '+str([z[3] for z in spans]))
    months={code:as_month(label) for code,label in labels.items()}
    need(all(months.values()) and len(set(months.values()))==len(months),
         'check monthly group labels against the report')
    def field(*names):
        matches=[s for s in headers if re.sub(r'[ _.-]','',s.casefold()) in names]
        need(len(matches)<=1,'ambiguous calendar fields '+str(matches))
        return matches[0] if matches else None
    mon=field('month','monthid','monthnumber')
    day=field('day','dayofmonth')
    iso=field('date','observationdate')
    year=field('year','observationyear')
    need(day or iso,'one date per observation requires a day column or an ISO date')
    need(mon or iso,'monthly groups require a month column or an ISO date')
    if spans:
        a,b,y,loc,_=spans[0]
        need(all(a<=n<=b for n in months.values()),loc+' months outside the reported period')
    if mon==group:
        for raw,num in months.items():
            need(as_month(raw)==num,f'{group} value {raw} and label {labels[raw]} do not agree')
    result={};seen={};year_hint=spans[0][2] if spans else None
    for i,row in records.items():
        pos=f'CSV row {i}'
        full=None
        if iso:
            text=row[iso]
            need(re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}',text),pos+f' verify ISO date in {iso}')
            try:full=date.fromisoformat(text)
            except ValueError:need(False,pos+f' invalid calendar date in {iso}')
        n=months[row[group]]
        if mon:need(as_month(row[mon])==n,pos+f' {mon} and group disagree')
        if full:need(full.month==n,pos+f' {iso} and monthly group disagree')
        d=full.day if full else None
        if day:
            val=row[day]
            need(re.fullmatch(r'[0-9]{1,2}',val),pos+f' invalid day in {day}')
            need(d is None or int(val)==d,pos+f' {day} and {iso} disagree')
            d=int(val)
        y=full.year if full else None
        if year:
            val=row[year]
            need(re.fullmatch(r'[0-9]{4}',val) and int(val)>0,pos+f' invalid year in {year}')
            need(y is None or int(val)==y,pos+f' {year} and {iso} disagree')
            y=int(val)
        need(not y or not year_hint or y==year_hint,pos+' year disagrees with period or prior records')
        year_hint=year_hint or y
        need(year_hint or (n,d)!=(2,29),pos+' leap day needs an explicit year')
        try:stamp=date(year_hint or 2001,n,d)
        except (ValueError,TypeError):need(False,pos+' impossible month/day')
        key=stamp.isoformat() if year_hint else stamp.strftime('%m-%d')
        need(key not in seen,pos+f' repeats {key} from CSV row {seen.get(key)}. Check source records before filtering')
        result[str(i)]=key
        seen[key]=i
    return dict(fields=dict(group=group,month=mon,day=day,date=iso,year=year),
                precision='date' if year_hint else 'month-day',year=year_hint,
                year_source=([s for s in (iso,year) if s] or (['observation period'] if spans else [])),
                periods=[dict(at=p,quote=q) for a,b,y,p,q in spans],
                rows=result,unique=len(seen),scope='all rows before either inclusion rule')
