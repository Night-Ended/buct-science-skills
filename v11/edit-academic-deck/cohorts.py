"""Compare two explicitly specified samples of the same quantity."""
import csv,re
from decimal import Decimal
from fractions import Fraction
from bindings import need

def clean(t):
    return isinstance(t,str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_. -]{0,48}',t) and t==t.strip()

def load(path,m,seq,task,skipped):
    o=m['observations']
    need(isinstance(o,dict) and set(o)=={'group','id','missing','required','labels'} and o['missing']=='','check observation keys and missing-value rule')
    key,group,labels,rows=o['id'],o['group'],o['labels'],o['required']
    need(isinstance(labels,dict) and 2<=len(labels)<=6 and all(clean(x) for x in [key,group,*labels,*labels.values()]) and len(set(x.casefold() for x in labels.values()))==len(labels),'check group labels and uniqueness')
    tables=seq[2:-1]
    need(isinstance(rows,list) and len(rows)==len(tables)==2 and all(isinstance(r,list) and all(clean(a) for a in r) for r in rows) and sorted(map(len,rows))==[1,2],'check paired table conditions')
    metric=rows[0][0];aux=max(rows,key=len)[1]
    need(all(r[0]==metric for r in rows) and len({a.casefold()for a in (key,group,metric,aux)})==4,'roles of metric, filter, key or group overlap')
    need(all(t['name']==metric for t in tables) and [t['label'] for t in tables]==['Table 1','Table 2'],'check printed table order and metric names')
    units=m.get('units')
    need(isinstance(units,dict) and all(clean(x) and isinstance(y,str) and y.strip() for x,y in units.items()) and {metric,aux}<=set(units) and not {key,group}&set(units),'verify measurement dictionary')
    need(all(re.fullmatch(r'[A-Z ]+/\s*\d+',x['quote']) for x in skipped),'review small print for additional conditions')
    verify_scope(seq,task)
    with path.open(encoding='utf-8-sig',newline='') as f:
        raw=f.read().splitlines()
    def read(s,i):
        try:return next(csv.reader([s],strict=True))
        except (csv.Error, StopIteration):need(False,f'check single-line CSV record {i}')
    need(len(raw)>2,'empty measurements')
    names=read(raw[0],1)
    need(all(clean(x) for x in names) and len(names)==len(set(k.casefold()for k in names)) and {key,group,*units}<=set(names),'missing or duplicate CSV column')
    seen=set();records={}
    for i,row in enumerate(raw[1:],2):
        fields=read(row,i)
        need(len(fields)==len(names),f'CSV row {i} width')
        r=dict(zip(names,fields))
        need(clean(r[key]) and r[key] not in seen and r[group] in labels,f'CSV row {i} has invalid or duplicate ID or unlisted group')
        seen.add(r[key])
        for col in units:
            if r[col]!='':
                need(re.fullmatch(r'[+]?(?:\d{1,12}(?:[.]\d{0,30})?|[.]\d{1,30})',r[col],re.ASCII),f'CSV row {i}, check numeric value for {col}')
        records[i]=r
    import day_keys
    calendar=day_keys.verify(names,records,group,labels,seq,task)
    for s,cols in zip(tables,rows):
        tag=s['label'];b=s['body']
        need(len(b)==len(labels)+3 and b[1]['quote'].split()==['Group','Count','Mean'],tag+' check table header and extra statements')
        need(b[0]['quote']=='Rows with '+' and '.join(cols),tag+' verify inclusion rule on p. '+str(b[0]['page']))
        groups={x:[] for x in labels.values()};omitted=[]
        for i,r in records.items():
            missing=[c for c in cols if r[c]=='']
            if missing:omitted.append(dict(row=i,id=r[key],missing=missing))
            else:groups[labels[r[group]]].append(i)
        points=[]
        for q in b[2:-1]:
            line=q['quote'].rsplit(None,2)
            where=f"{tag}, p. {q['page']} line {q['line']}"
            need(len(line)==3 and groups.get(line[0]),where+' missing, repeated or empty group')
            g,n,val=line;active=groups.pop(g)
            v=sum(Fraction(records[j][metric]) for j in active)*100/len(active)
            rounded=(2*v.numerator+v.denominator)//(2*v.denominator)
            need(str(len(active))==n and '%d.%02d'%divmod(rounded,100)==val,where+' count or mean differs for '+g)
            points.append(dict(group=g,count=len(active),mean=val,records=active,column=names.index(metric)+1,pdf=q))
        lead,second,*_=sorted(points,key=lambda p:Decimal(p['mean']),reverse=True)
        need(Decimal(lead['mean'])>Decimal(second['mean']),tag+' rounded leaders tied')
        result=lead['mean']+' '+s['scale']
        need(b[-1]['quote']==lead['group']+' has the highest mean at '+result+'.',tag+' unsupported leading group or value')
        n=len(records)-len(omitted)
        caption=s['head']['quote']+'\n'+('With '+aux+' recorded' if len(cols)==2 else 'All '+metric+' readings')+' (n = '+str(n)+')'
        meta=dict(required=cols,total=len(records),included=n,excluded=omitted,group_column=group,id_column=key,leader=lead['group'])
        if calendar is not None:
            meta['calendar']=calendar
        s.update(points=points,cohort=meta,caption=caption,title=lead['group']+' leads at '+result+(' with '+aux+' recorded' if len(cols)==2 else ''),display=[])
    comparison_note(tables,task)
    ceiling=float(max(Decimal(point['mean']) for s in tables for point in s['points']))*1.35
    for s in tables:s['shared_max']=ceiling
    return [group,metric],{}


def no_annotation(text):
    # A restriction on a local annotation does not remove speaker notes or citations.
    sentence=' '.join(text.casefold().split()).rstrip('.!;')
    return bool(re.fullmatch(
        r'(?:do not (?:add|place|put) (?:any |explanatory )?(?:notes?|text|annotations?|callouts?) (?:below|beneath|under) (?:the|either|each|both) tables?|keep the (?:area|space) (?:below|beneath|under) (?:the|either|each|both) tables? (?:blank|empty)|no (?:extra )?(?:annotations?|callouts?))',
        sentence))


def comparison_note(tables,task):
    if 'calendar' not in tables[0]['cohort']:
        return
    narrow,wide=sorted(tables,key=lambda s:len(s['cohort']['required']),reverse=True)
    metric,aux=narrow['cohort']['required']
    leader=narrow['cohort']['leader']
    def selected(s):
        return next(r for r in s['points'] if r['group']==leader)
    paired,all_days=selected(narrow),selected(wide)
    a,b=paired['count'],all_days['count']
    need(set(paired['records'])<=set(all_days['records']),'inconsistent counts for comparison')
    fragments=re.split(r'(?<=[.!?;])\s+',' '.join(task.split()))
    if any(no_annotation(clause) for clause in fragments):
        return
    if a==b or re.search(r'\b(?:no|omit|without|do not add)\b.{0,24}\b(?:extra text|annotations?|callouts?|commentary)\b',task,re.I):
        return
    narrow['context_note']=dict(heading=f'{a} of {b} days in {leader}',
                                detail=f'with {metric} data also had {aux} readings.',
                                restricted=a,available=b,group=leader,denominator_table=wide['label'],
                                evidence=[paired['pdf'],all_days['pdf']])


def origin(s,path):
    c=s['cohort']
    return f"{path} column {s['points'][0]['column']}, {c['included']} of {c['total']} records. See evidence.json for individual rows and missing fields in {s['label']}."

def verify_scope(seq,task):
    # These are review triggers. Do not infer a new filter from a stray
    # sentence, even if its proposed arithmetic would give the same result.
    conflict=r'\b(?:imput\w*|substitut\w*|weight(?:s|ed|ing)?|interpolat\w*|median\w*|trimmed|non[- ]?missing|listwise|complete (?:case\w*|record\w*|row\w*)|both tables? (?:use|require|include)|only (?:days?|dates?|rows?|observations?)|each (?:day|date) counts twice)\b'
    rule=r'\b(?:replac\w*|treat\w*|omit\w*|drop\w*|exclud\w*|discard\w*|skip\w*|fill\w*|ignor\w*|convert\w*|remov\w*|filter\w*|assign\w*|set\w*|count\w*|as|with|is|are|without|mean\w*|equal\w*|contribute\w*)\b'
    hazard=r'\b(?:zero(?:e?s)?|0(?:\.0+)?|blank\w*|missing|empty|absent|unobserved|null\w*)\b'
    for t,where,role in [(r['quote'],f"p. {r['page']} line {r['line']}",s['kind']) for s in seq if s['kind']!='table' for r in s['body']]+[(x,'task fragment '+str(i),'task') for i,x in enumerate(re.split(r'(?<=[.?!;])\s+',task),1)]:
        x=' '.join(t.lower().split()).rstrip('.')
        if not x:continue
        if role=='task' and (no_annotation(x) or re.fullmatch(
                r'(?:make|keep) (?:the )?sample count visible (?:next to|beside) (?:the )?(?:first|second) table',x)):
            continue
        why='check sampling or summary rule at '+where
        need(not re.search(conflict,x),why)
        if re.search(hazard,x) and re.search(rule,x):
            # Only recognize full statements, never just a safe prefix.
            ok=(r'(?:an? )?(?:empty|blank) (?:field|cell|value) (?:means|indicates) (?:that )?(?:the |a )?(?:reading |value )?(?:is )?missing',
                r'(?:an? )?missing (?:value|reading|observation) contributes to neither the sum nor the count(?: of a measure that requires it)?',
                r'(?:retain|include|keep) (?:all )?zero(?:es|s| values?| readings?)?')
            need(any(re.fullmatch(pat,x) for pat in ok),why)
        # A separate table-specific selection condition overrides the
        # tabular contract. Reconcile such statements with the reader.
        if role=='methods':
            # Uninterrupted collection is a statement about equipment or
            # timing, not evidence that all variables are nonempty.
            neutral=r'(?:the )?(?:instruments?|sensors?|measurements?|data collection|monitoring|recording|sampling) (?:continued|ran|operated|proceeded) without (?:any )?interruptions?'
            description=r'(?:the )?(?:table [12]|(?:first|second) table) (?:presents|summari[sz]es|lists|reports|shows|gives) (?:the )?(?:(?:daily|monthly|annual|group|seasonal|weekly|overall) )?(?:means|averages|results|findings|counts|counts and means)'
            if re.fullmatch(neutral,x) or re.fullmatch(description,x):continue
        if role in ('methods','task','limitations'):
            selection=r'\b(?:without|lack\w*|absen\w*|pair(?:ed|ing)|each \w+ twice|not count\w*|(?:leav\w*|left) out|(?:dis|re)gard\w*|drop\w*|discard\w*|skip\w*|ignor\w*|remov\w*|omit\w*|reject\w*|disqualif\w*|filter\w*|retain\w* only|delet\w*)\b'
            scoped=r'\b(?:tables? (?:[0-9]+|one|two|i|ii)|(?:first|second|both|all) tables?)\b'
            sample=r'\b(?:day\w*|date\w*|row\w*|case\w*|readings?|samples?|measurements?|observations?|values?|records?|tables?|counts?|groups?)\b'
            need(not (re.search(selection,x) and (role=='methods' or re.search(sample,x))),why)
            need(not (re.search(scoped,x) and (role=='methods' or re.search(r'\b(?:use\w*|count\w*|requir\w*|includ\w*|exclud\w*|keep\w*|only)\b',x))),why)
        if role=='methods' and re.search(r'\b(?:use\w*|requir\w*|includ\w*|filter\w*|omit\w*|exclud\w*|restrict\w*|only|must|never|need\w*)\b',x):
            need(re.fullmatch(r'(?:each|every) table (?:uses|requires|includes) (?:the )?(?:readings|measurements|fields|values) (?:named|listed|shown|specified) above (?:it|its columns?|the columns?)',x),why)

def talk(s,seq,i,sec,pace):
    c=s['cohort'];cols=c['required']
    def by_name(t,g):return next(p for p in t['points'] if p['group']==g)
    def best(t):return by_name(t,t['cohort']['leader'])
    def fact(p):return f"{p['mean']} {s['scale']} (n = {p['count']})"
    def spoken(p):
        return f"{p['mean']} {s['scale']} from {p['count']} "+('readings' if p['count']!=1 else 'reading')
    a=best(s);refs=[];comparison=None;prev=seq[i-2]
    intro=f"Across {c['included']} records with {' and '.join(cols)} measured, {a['group']} has the highest mean."
    if prev['kind']=='table':
        b=best(prev);refs=[prev['head'],*prev['body']]
        narrow,wide=sorted([s,prev],key=lambda t:len(t['cohort']['required']),reverse=True)
        restricted=narrow['cohort']['included'];general=wide['cohort']['included']
        aux=narrow['cohort']['required'][1]
        pairs=[];parts=[];short=[]
        for g in dict.fromkeys([b['group'],a['group']]):
            old=by_name(prev,g);new=by_name(s,g)
            pairs.append(dict(group=g,prior=old,current=new))
            parts.append(f"For {g}, the previous mean was {spoken(old)}. Here it is {spoken(new)}.")
            short.append(f"{g} changed from {fact(old)} to {fact(new)}." if (old['mean'],old['count'])!=(new['mean'],new['count']) else f"{g} held at {fact(new)}.")
        change=(f"{a['group']} still leads." if b['group']==a['group'] else f"{a['group']} now leads, overtaking {b['group']}.")
        denominator=f"Requiring {aux} retains {restricted} of {general} records."
        context='This table uses '+('both readings.' if len(cols)==2 else 'all available '+cols[0]+' readings.')
        caution='The comparison describes sample coverage and cannot establish causation.'
        text=' '.join([context,change,denominator,*parts,caution])
        concise=' '.join([context,change,denominator,*short,'No causal inference follows.'])
        comparison=dict(page=i-1,previous=b['group'],current=a['group'],retained=restricted,available=general,details=pairs)
    else:
        runner=sorted(s['points'],key=lambda p:Decimal(p['mean']),reverse=True)[1]
        text=intro+f" Its mean is {spoken(a)}. Next is {runner['group']} at {spoken(runner)}. Compare the counts as well as the heights of the bars."
        concise=intro+' It averages '+spoken(a)+'.'
    if pace and len(text.split())*60>sec*pace and len(concise.split())<len(text.split()):
        text=concise
    return text,dict(role='table',seconds=sec,word_limit=sec*pace//60 if pace else None,spoken_line=1,citation_line=2,reference_lines=refs,comparison=comparison,rows=s['points']), 'Missing readings may change which observations contribute to the means.'
