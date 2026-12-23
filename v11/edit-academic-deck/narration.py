"""Bind English speaker notes to checked data rows without changing the visible slides."""
from decimal import Decimal
import re
from bindings import need

def scope(task):
    """This path generates a script. It cannot transcribe an existing one."""
    # Use only after creation_intake.reconcile has checked artifact permissions.
    for sentence in re.split(r'[.!?\n]+',task):
        if re.search(r'\b(?:transcript|script|speaker notes?|narration|presenter notes?)\b',sentence,re.I):
            need(not re.search(r'\b(?:verbatim|word.for.word|exact wording|exactly as|unchanged|preserv\w*|as (?:supplied|provided|written)|copy|supplied transcript|read aloud exactly)\b',sentence,re.I),
                 'Verify the required script and its page assignments before generating notes.')
            need(not re.search(r'\b(?:voice.over|translate|bilingual|first.person|third.person|literally|replace|no more than \d+ words\b(?! per minute))\b',sentence,re.I),
                 'Verify language, voice and script limits with the source.')
def prose(s):
    return ' '.join(t['quote'] if t['quote'].endswith(('.','?','!')) else t['quote']+'.' for t in s['body'])
def joined(words):
    if len(words)<3:return ' and '.join(words)
    return ', '.join(words[:-1])+', and '+words[-1]
def build(seq,i,sec,pace,show=True):
    s=seq[i-1];role=s['kind']
    limit=sec*pace//60 if pace else None
    # Aim to leave some time for pointing or pauses. A hard limit comes only from the order.
    target=sec*pace*9//600 if limit is not None else sec*120//60
    audit_cue=None
    audit=dict(role=role,seconds=sec,word_limit=limit,spoken_line=1,citation_line=2,rows=[])
    sources=[]; link=None
    def fits(line):return len(line.split())<=target
    if role!='table':
        speech=prose(s)
        hint=''
        if role=='question' and len(seq)>4 and 'cohort' not in seq[2]:
            hint='The measures are '+joined([x['name'] for x in seq if x['kind']=='table'])+'.'
            # The order and spelling come directly from the verified result headings.
            refs=[x['head'] for x in seq if x['kind']=='table']
        elif role=='methods':
            hint='We start with '+seq[2]['name']+'.'
            refs=[seq[2]['head']]
        if hint and fits(speech+' '+hint):
            speech+=' '+hint
            sources=refs
            audit['preview']=[r['quote'] for r in refs]
        caveat=prose(s) if role=='limitations' else 'Interpret this page within the scope of the reported observations.'
    else:
        pts=sorted(s['points'],key=lambda x:Decimal(x['mean']),reverse=True)
        need(len(pts)>=2,'a comparison needs at least two groups')
        top,bottom=pts[0],pts[-1]
        middle=pts[1:-1]
        prev=seq[i-2]
        if prev['kind']=='table':
            ref=max(prev['points'],key=lambda x:Decimal(x['mean']))
            need({x['group']:x['records'] for x in pts}=={x['group']:x['records'] for x in prev['points']},
                 'review whether the preceding page used the same groups and rows')
            link=dict(page=i-1,table=prev['label'],metric=prev['name'],group=ref['group'],
                      relation='same' if ref['group']==top['group'] else 'different')
        def count(p):
            return f"({p['count']} {'record' if p['count']==1 else 'records'})"
        def value(p,full):
            return p['mean']+(' '+s['scale'] if full and s['scale']!='source scale' else '')
        def fact(p,full):
            return f"{value(p,full)} for {p['group']} {count(p)}"
        def variant(full,bridge,short):
            intro=s['head']['quote']+'. '
            if bridge and link and link['relation']=='same':
                lead=top['group']+' again had the highest mean'
            elif bridge and link:
                lead='The highest mean here was for '+top['group']
            else:
                lead='The highest mean was for '+top['group']
            high=value(top,full)+' '+count(top)
            low=fact(bottom,full)
            if short:
                core=f"The highest mean was {fact(top,full)}, compared with {low}."
            else:
                core=f"{lead} at {high}, compared with {low}."
            if middle:
                rest=joined([fact(p,full) for p in middle])
                core+=(' The other mean was ' if len(middle)==1 else ' The other means were ')+rest+'.'
            if bridge and link and link['relation']=='different':
                core+=f" In {link['table']}, {link['group']} had the highest mean."
            return intro+core
        options=[(True,True,False),(False,True,False),(True,False,False),(False,False,False),(False,False,True)]
        for full,bridge,short in options:
            speech=variant(full,bridge,short)
            if fits(speech):break
        # Identify endpoints by native category order. Do not infer position from a sorted list.
        ranks=('first','second','third','fourth','fifth','sixth','seventh','eighth','ninth','tenth')
        if show and 2<=len(pts)<=len(ranks):
            high_pos=s['points'].index(top)
            low_pos=s['points'].index(bottom)
            guide='Compare the '+ranks[high_pos]+' and '+ranks[low_pos]+' bars. '
            heading=s['head']['quote']+'. '
            guided=heading+guide+speech[len(heading):]
            if fits(guided):
                speech=guided
                audit_cue=dict(from_left=[high_pos+1,low_pos+1],groups=[top['group'],bottom['group']])
        if link and bridge:
            audit['prior']=link
            sources=[prev['head'],ref['pdf'],prev['body'][-1]]
        audit.update(highest=top['group'],contrast=bottom['group'],table=s['label'],metric=s['name'],scale=s['scale'],
                     repeated_unit=full and s['scale']!='source scale')
        for p in [top,bottom]+middle:
            audit['rows'].append(dict(group=p['group'],mean=p['mean'],count=p['count'],column=p['column'],
                                      source_page=p['pdf']['page'],line=p['pdf']['line'],records=p['records']))
        caveat='The counts describe contributing rows. The comparison uses displayed group means only.'
    words=len(speech.split())
    need(limit is None or words<=limit,f'page {i} needs {words} words, budget {limit} words in {sec}s')
    audit['word_count']=words
    if audit_cue:audit['cue']=audit_cue
    audit['pause_target_words']=target
    audit['time_review']=words>target
    audit['reference_lines']=[dict(page=o['page'],line=o['line'],quote=o['quote'])for o in sources]
    return speech,audit,caveat
