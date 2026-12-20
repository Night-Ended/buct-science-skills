"""Evidence checks for explicit, single-condition extrema in a short Results section."""
from decimal import Decimal
import re
from bindings import need

MISSING = {'NA', 'N/A', 'ND', 'N.D.', '–', '—'}
# An adjective must be grounded in the measured dimension in both the task and caption.
DIMS = [('thickest','thinnest','thickness'), ('longest','shortest','length'),
        ('widest','narrowest','width'), ('tallest','shortest','height'),
        ('heaviest','lightest','mass'), ('deepest','shallowest','depth'),
        ('hardest','softest','hardness')]
UP = {'highest','maximum','largest','greatest'}
DOWN = {'lowest','minimum','smallest','least'}
TERMS = UP | DOWN | {x for triple in DIMS for x in triple[:2]}
EXTREME = re.compile(r'\b(?:'+'|'.join(sorted(TERMS))+r')\b',re.I)
ADDITIONAL = re.compile(r'\b(?:maximal|minimal|biggest|fastest|slowest|joint[- ]first|top[- ]ranked)\b|最高|最低|最大|最小|最厚|最薄',re.I)
def words(text):
    return ' '.join(text.strip(' .').casefold().split())

def separate(rows,table):
    """Never drop a numeric statement, qualifier or measured value to make a pair parse."""
    statements=[];rest=[]
    for row in rows:
        text=row['quote']
        rank=EXTREME.search(text) or ADDITIONAL.search(text)
        if not rank or (re.search(r'\b(?:maximum|minimum) (?:permitted|allowable|rated) ',text,re.I)
                        and not any(re.search(r'(?<!\w)'+re.escape(name[0])+r'(?!\w)',text,re.I) for name in table[1:])):
            rest.append(row)
            continue
        need(not re.search(r'\d',text),'review mixed numeric and ranking statements without separating them')
        statements.append(row)
    need(len(statements)<=1,'review multiple ranking scopes together')
    return rest,statements

def parse(line,names):
    # Keep the subject bound to its predicate. Do not infer participants from order.
    atom='(?:'+'|'.join(re.escape(n) for n in sorted(names,key=len,reverse=True))+')'
    m=re.fullmatch(r'(?P<who>'+atom+r'(?: and '+atom+r')?)'
                   r'(?P<sole> alone)? (?P<verb>tied for|shared|did not have|did not record|'
                   r'had|has|have|recorded|showed|exhibited|reported|was|is|was not|is not)'
                   r' (?:the )?(?P<term>[a-z]+) (?P<axis>[^.,;!?]+)\.?',line,re.I)
    if not m or words(m['term']) not in TERMS:return {}
    named=[names.get(words(x)) for x in re.split(' and ',m['who'],flags=re.I)]
    if not all(named) or len(set(named))!=len(named):return {}
    verb=words(m['verb'])
    negated='not' in verb
    if (m['sole'] or negated) and len(named)!=1:return {}
    if len(named)>1 and verb not in ('shared','tied for','had','have','recorded'):return {}
    return dict(subjects=named,term=words(m['term']),dimension=m['axis'],negated=negated,
                unique=bool(m['sole']),joint=verb in ('tied for','shared') or len(named)>1)

def bind(info,claim,task):
    """An unbound scope is not a contradiction. Never substitute one metric for another."""
    caption=re.fullmatch(r'([^()（）]+) *[(（]([^()（）]+)[)）]',info['axis'])
    if not caption or len(info['table'][0])!=2:return None
    axis=words(caption[1]);unit=caption[2].strip()
    metric=words(info['table'][0][1])
    if not metric or not unit or not re.search(r'(?<!\w)'+re.escape(metric)+r'(?!\w)',axis):return None
    # Unit symbols are case-sensitive. Only one chart description is supported.
    u=r'(?:\bin '+re.escape(unit)+r'(?!\w)|\('+re.escape(unit)+r'\))'
    chart=re.findall(r'\b(?:chart|plot) of ([^.,;!?\n]+)',task,flags=re.I)
    if len(chart)!=1 or len(re.findall(u,chart[0]))!=1 or words(re.sub(u,' ',chart[0]))!=axis:return None
    dimension=words(re.sub(u,' ',claim['dimension']))
    term=claim['term']
    if term in UP|DOWN:
        if dimension!=axis:return None
        direction='maximum' if term in UP else 'minimum'
    else:
        dims=[(a,b) for a,b,d in DIMS if metric==d and term in (a,b)]
        if len(dims)!=1:return None
        noun=words(re.sub(r'(?<!\w)'+re.escape(metric)+r'(?!\w)',' ',axis)).removeprefix('of ')
        if not noun or dimension!=noun:return None
        direction='maximum' if term==dims[0][0] else 'minimum'
    return direction,unit

def examine(info,row,task,numeric):
    table=info['table'];names={words(r[0]):r[0] for r in table[1:]}
    evidence=[dict(category=r[0],reading=r[1],cell='B'+str(j+1),table_line=info['refs'][j+1])
              for j,r in enumerate(table[1:],1)] if len(table[0])==2 else []
    result=dict(kind='ranking',statement=row,axis=info['axis'],caption=info['refs'][0],
                csv=info['data'],series=table[0][1],evidence=evidence,verdict='scope_review')
    if len(names)!=len(table)-1 or not evidence:return result
    claim=parse(row['quote'],names)
    result.update(claim)
    if not claim:return result
    source=bind(info,claim,task)
    if not source:return result
    direction,unit=source
    result.update(direction=direction,unit=unit)
    if info.get('omit_plot'):
        result.update(verdict='missing',missing=[v['cell'] for v in evidence if v['reading'] in MISSING])
        return result
    if numeric:
        result.update(verdict='input_disputed')
        return result
    # Compare printed decimals, never a rounded chart label or an approximate float.
    values={r[0]:Decimal(r[1]) for r in table[1:]}
    extreme=(max if direction=='maximum' else min)(values.values())
    winners=[name for name,v in values.items() if v==extreme]
    result.update(winners=winners,value=str(extreme),
                  winner_cells=[v['cell'] for v in evidence if v['category'] in winners])
    reported=set(claim['subjects']);actual=set(winners)
    if claim['negated']:ok=reported.isdisjoint(actual)
    elif claim['unique']:ok=reported==actual and len(actual)==1
    elif claim['joint']:ok=reported==actual and len(actual)>1
    elif reported<actual:
        result.update(verdict='tie_review')
        return result
    else:ok=reported==actual
    result['verdict']='supported' if ok else 'conflict'
    return result

def verify(info,claims,allow,permission,numeric):
    if not claims:
        need(not info.get('omit_plot'),'missing value outside a ranked comparison')
        return []
    from paired import authorized
    task=permission[1]['instruction'] if permission else ''
    folder=permission[0] if permission else None
    need(folder and (folder/'task.md').is_file() and
         (folder/'task.md').read_text(encoding='utf-8-sig').strip()==task.strip(),
         'confirm ranking scope against the original task')
    decision=examine(info,claims[0],task,numeric)
    if numeric:
        need(not info.get('omit_plot'),'review missing and disputed data together')
        decision.update(verdict='input_disputed')
    info['rankings']=[decision]
    if decision['verdict']=='supported':return []
    need(allow and permission and authorized(*permission),'ranking requires manual review or explicit partial disclosure permission')
    need(len(info['table'][0])==2,'review series binding manually')
    return [decision]

def disclose(info):
    d=info['rankings'][0];s=d['statement'];v=d['verdict'];all_rows=d['evidence']
    location=f"{s['file']} p. {s['page']}, line {s['line']}"
    cells=info['data']+' '+all_rows[0]['cell']+'–'+all_rows[-1]['cell']
    pointer=f"p. {s['page']}, line {s['line']} / {cells}"
    if v=='input_disputed':
        from conflict import notice
        only=[q for q in info['disputed'] if q.get('kind')!='ranking']
        title,body,speech=notice(dict(info,disputed=only))
        return title,body+['Ranking withheld.'],speech+f" Do not infer a ranking from the disputed readings ({location})."
    if info.get('omit_plot'):
        title='A missing reading prevents a full ranking'
        body=['No overall ranking is reported.','Missing values were not set to zero.',pointer]
    elif v=='scope_review':
        title='The ranking needs verification'
        reported=', '.join(d.get('subjects',[]))
        why=f'Check the comparison for {reported}.' if reported else 'The comparison is not fully specified.'
        body=[why,'No ranking is inferred.',pointer]
    else:
        name=' and '.join(d['subjects'])
        direction=d['direction']
        if d['negated']:description=f'The text rules out {name}.'
        elif d['unique']:description=f'The text names {name} alone.'
        else:description=f'The text names {name}.'
        real=' and '.join(d['winners'])
        title=('The table shows a tie' if v=='tie_review' else f'The reported {direction} conflicts with the table')
        finding=f"Table {direction} of {d['value']} {d['unit']} for {real}."
        body=[description,finding,pointer]
    if not info.get('omit_plot'):body+=['Provisional chart from the table.']
    readings='; '.join(f"{a['category']} {a['reading']} ({a['cell']}, p. {a['table_line']['page']}, line {a['table_line']['line']})" for a in all_rows)
    speech=(f"Withhold the source ranking from {location}. {title}. "+' '.join(body[:-1] if info.get('omit_plot') else body[:2])+
            f" {info['label']}, {info['axis']}, {info['data']}. {readings}.")
    if not info.get('omit_plot'):speech+=' Only the table is plotted.'
    return title,body,speech
