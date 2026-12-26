"""Check explicit English claims about the ordered pair in a native table.
The evidence is the selected printed cells, never an assertion in a plan.
"""
import re
from decimal import Decimal

def norm(s):
    return ' '.join(s.casefold().replace('-', ' ').split())

def whole(s):
    return r'(?<!\w)' + re.escape(s) + r'(?!\w)'

def metric(heading):
    return norm(re.split(r'[\[(]', heading)[0].rstrip('. '))

def names(m):
    # Resolve common abbreviated measurement headings, without treating
    # different metrics that share a unit as interchangeable.
    out = {m}
    if re.search(r'\berr(?:or)?$',m):
        out.add(re.sub(r'\berr$','error',m))
        out.add('error')
        if m.startswith('cls '):
            out.add('classification error')
    return out

UP = r'ris(?:e|es|ing)|rose|risen|rais(?:e|es|ed|ing)|increas(?:e|es|ed|ing)|higher|greater|larger|went up|goes up|grew|exceeds?'
DOWN = r'fall(?:s|ing)?|fell|fallen|drop(?:s|ped|ping)?|reduc(?:e|es|ed|ing)|lower(?:s|ed|ing)?|decreas(?:e|es|ed|ing)|declin(?:e|es|ed|ing)|smaller|less|went down|goes down|below'
LEVEL = r'unchanged|equal(?:s|led)?|the same|identical|tie(?:d)?|no change|no difference|stable'
WORDS = re.compile(r'\b(?:('+UP+')|('+DOWN+')|('+LEVEL+r'))\b')
# Non-observational statements. Do not certify them as comparisons.
DISCUSSION = re.compile(r'\b(?:is|are|would be) (?:better|worse|preferable|preferred|desirable)\b|\b(?:we|they) (?:aim|plan|hope|intend|want) to\b|\b(?:could|might|may|would|should|whether|hypothesis|hypothesize)\b')
AMBIG = re.compile(r'\b(?:except|only|unless|usually|average|mean|median|trend|typically|sometimes|almost|roughly|approximately|significant(?:ly)?|overall|some|most|subset|absolute|magnitude|either|neither|despite|not all|at least|at most|no more|no less|barely)\b')

def labels(text, options):
    # Replace the longest condition first: "no X" must not also be "X".
    tags={norm(x['condition']):x['index'] for x in options}
    for name,j in list(tags.items()):
        if 'no '+name in tags:
            tags['without '+name]=tags['no '+name]
            tags['without the '+name]=tags['no '+name]
    pattern='|'.join(whole(k)for k in sorted(tags,key=len,reverse=True))
    marked=re.sub(pattern,lambda m:'@'+str(tags[m[0]])+'@',text)
    for name,j in list(tags.items()):
        if 'no '+name in tags:
            off=tags['no '+name]
            marked=re.sub(r'\b(?:turning|switching) (?:the )?@'+str(j)+'@ off\b',f'@{off}@',marked)
            marked=re.sub(r'\b(?:disabling|removing) (?:the )?@'+str(j)+'@',f'@{off}@',marked)
            marked=re.sub(r'\b(?:turning|switching) off (?:the )?@'+str(j)+'@',f'@{off}@',marked)
            marked=re.sub(r'\b(?:turning|switching) on (?:the )?@'+str(j)+'@',f'@{j}@',marked)
            if f'@{j}@' in marked:
                marked=re.sub(r'\bwithout it\b',f'@{off}@',marked)
    return marked, list(map(int,re.findall(r'@(\d+)@',marked)))

def direction_order(line, opts, pair):
    marks=list(re.finditer(r'@(\d+)@',line))
    ids=[int(m[1])for m in marks]
    if len(ids)==2 and set(ids)==set(pair):
        before=line[:marks[0].start()]
        between=line[marks[0].end():marks[1].start()]
        if re.search(r'\bfrom (?:the )?$',before) and re.fullmatch(r'\s+to (?:the )?',between):
            return ids
        if re.search(r'\b(?:than|versus|relative to|compared (?:to|with)|against|below|exceeds?|over)\b',between):
            return ids[::-1]
        if re.search(r'\b(?:relative to|compared (?:to|with)) (?:the )?$',before):
            return ids
        if re.search(r'\b(?:same|equal|identical|unchanged|tied|no difference)\b',line) and ' and ' in between:
            return ids
    # A named intervention in a binary contrast determines the other
    # condition. A third printed condition removes this inference.
    if len(ids)==1 and ids[0] in pair and len(opts)==2:
        if re.search(r'\b(?:from|than|versus|relative to|compared|before|after|without|instead of|to)\b',line):
            return None
        return [next(j for j in pair if j!=ids[0]),ids[0]]
    return None

def select_rows(t,line):
    hits=[]
    for i,row in enumerate(t['rows'][1:],1):
        key=norm(', '.join(row[:t['key_length']]))
        if re.search(whole(key),line):
            hits.append(i)
    all_rows=bool(re.search(r'\b(?:every|each|all|both|across)\b',line))
    if hits:
        if all_rows or len(hits)!=1:
            return [],False
        return hits,True
    # Do not attribute a named subset we could not resolve to the full grid.
    if re.search(r'^(?:at|for|in|on|among) (?!@|all |each |every |both |the table|these |this )[^,]+,',line):
        return [],False
    if re.search(r'\b(?:for|at|among) (?!@|the @|all |each |every |both |the same |these |this )',line):
        return [],False
    return list(range(1,len(t['rows']))),all_rows

def cells(t,indices,order):
    result=[]
    for i in indices:
        row=t['rows'][i]
        readings=[]
        for j in order:
            raw=row[j]
            value=Decimal(re.match(r'[+\-−]?\d+(?:\.\d+)?',raw)[0].replace('−','-'))
            readings.append(dict(column=j+1,heading=t['rows'][0][j],raw=raw,number=str(value),
                                 unit=t['unit'],box=t['rects'][i][j],
                                 has_suffix=bool(t['column_units'][j-t['key_length']]['suffixes'][i-1])))
        a,b=(Decimal(c['number']) for c in readings)
        result.append(dict(row=t['row_indices'][i],key=row[:t['key_length']],cells=readings,
                           observed=(b>a)-(b<a)))
    return result

def assess(t,sentence):
    m=metric(t['column'])
    opts=[x for x in t['column_units'] if x.get('condition') and metric(x['heading'])==m]
    line=norm(sentence.rstrip('.;!'))
    if line.endswith('?'):
        return
    # Keep an independently testable main assertion even when an effect-size
    # qualification follows it. Other coordinated statements need review.
    tail_match=re.search(r', with (a (?:larger|smaller|greater|bigger) (?:drop|decrease|reduction|rise|increase)\b.*)$',line)
    head,tail=(line[:tail_match.start()],tail_match[1]) if tail_match else (line,None)
    marked,ids=labels(head,opts) if opts else (head,[])
    hits=list(WORDS.finditer(marked))
    if not hits:
        return
    metric_re='|'.join(whole(x)for x in sorted(names(m),key=len,reverse=True))
    subject=re.search(metric_re,marked)
    # A clearly different named quantity, or a method recommendation,
    # must not inherit an observation from this table by accident.
    if not subject and not (ids and re.search(r'\b(?:it|reading|readings|value|values|result|results)\b',marked)):
        return
    if DISCUSSION.search(marked) and not (ids and re.search(r'\b(?:was|were|rose|fell|increased|decreased|reduced|raised)\b',marked)):
        return
    if len(opts)<2 and not re.search(r'\b(?:than|compared with|relative to|from .+ to)\b',marked):
        return
    data=dict(state='review',source_page=t['page'],table=t['number'],sentence=sentence,
              headings=[o['heading']for o in opts] or [t['column']],reason='verify the measure, direction and scope')
    if len(opts)<2:
        data['reason']='no two named conditions for the same printed metric'
        return data
    if not subject or AMBIG.search(marked) or len(hits)!=1:
        return data
    hit=hits[0]
    expected={1:1,2:-1,3:0}[hit.lastindex]
    if tail:
        data['outside_check']='Relative sizes of changes require review: '+tail
    if re.search(r'\b(?:but|whereas|except|however|although|before|despite|rather than|some of|even if|in contrast)\b',marked):
        return data
    if len({metric(x['heading'])for x in t['column_units'] if x.get('condition') and names(metric(x['heading']))&names(m)})>1:
        return data
    if 'companion'not in t:
        data['reason']='choose both comparison columns explicitly (companion and column)'
        return data
    pair=[t['rows'][0].index(t[n])for n in ('companion','column')]
    order=direction_order(marked,opts,pair)
    if not order:
        data['reason']='name the baseline and target from the assigned column pair'
        return data
    chosen,explicit=select_rows(t,marked)
    if not chosen:
        data['reason']='identify a unique row or specify all selected rows'
        return data
    negative=re.findall(r"\b(?:not|never|no|\w+n['’]t)\b",marked[:hit.start()])
    if len(negative)>1 or (negative and not re.search(r"\b(?:not|never|no|\w+n['’]t)\s*$",marked[:hit.start()])):
        return data
    evidence=cells(t,chosen,order)
    def agrees(row):
        matches = row['observed'] == expected
        return not matches if negative else matches
    bad=[row['row'] for row in evidence if not agrees(row)]
    data.update(expected=expected,negated=bool(negative),rows=evidence,mismatches=bad,
                comparison='selected rows, signed printed values only')
    if bad and not explicit and len(bad)<len(evidence):
        data['reason']='mixed directions: specify the affected row(s)'
    elif bad:
        data.update(state='conflict',reason='printed values contradict this direction')
    elif tail and (negative or re.search(r'\b(?:except|not|but|only|and)\b',tail)
                   or expected!=(-1 if re.match(r'a \w+ (?:drop|decrease|reduction)\b',tail) else 1)):
        data['reason']='check the separate statement about the magnitude of the change'
    else:
        data.update(state='supported',reason='consistent within the indicated rows')
    return data

def check(record):
    checks=[]
    record['oral_directions']=checks
    visible=[]
    record['display_directions']=visible
    fields=[('notes',record['notes']),('title',record['title'])]
    fields.extend(('body '+str(i),text) for i,text in enumerate(record['body'],1))
    for field,text in fields:
        for n,raw in enumerate(re.split(r'(?<=[.!?;])\s+',text),1):
            row=assess(record['table'],raw)
            if row:
                proof=dict(slide=record['slide'],fragment=n,**row)
                if field=='notes':
                    checks.append(proof)
                else:
                    visible.append(dict(field=field,**proof))
    # Keep qualifications separate from what was actually proved.
    issues=[q for q in checks+visible if q['state']!='supported']
    if not issues:return
    q=next((u for u in issues if u['state']=='conflict'),issues[0])
    msg=f"{q.get('field','notes')} {q['state']}, sentence {q['fragment']} {q['sentence']!r}, PDF p. {q['source_page']}, Table {q['table']}: {q['reason']}"
    if q.get('mismatches'):
        for row in q['rows']:
            if row['row'] in q['mismatches']:
                msg+=f" | row {row['row']} {', '.join(row['key'])}: "+' -> '.join(
                    f"column {c['column']} {c['heading']} = {c['raw']}{'' if c['has_suffix'] else ' '+c['unit']}"for c in row['cells'])
    else:
        msg+=' | '+' / '.join(q['headings'])
    raise ValueError(msg)
