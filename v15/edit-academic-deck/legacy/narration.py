"""Bounded source review of proposed speaker sentences. No rendering or edits here."""
import csv
import re
from fractions import Fraction
import fitz
from briefing import SourceReview
from contract import digest

def require(condition, reason):
    if not condition:
        raise ValueError(reason)

def clean(text):
    return ' '.join(text.split())

def pinpoint(change, filename, pages, record):
    # Only use the part BEFORE the proposed replacement as a pointer.
    statement=change['after']
    citation=change['evidence']['quote'].split(statement,1)[0]
    hit=list(re.finditer(re.escape(filename)+r'\s+(?:p[.]?|page)\s*(\d+)\s+([^:;]+?)\s*(?=:|;|$)',citation,re.I))
    require(len(hit)==1,'Identify one original PDF page and table or section in the evidence locator')
    n=int(hit[0][1]);topic=clean(hit[0][2]).rstrip('.')
    record.update(source_page=n,location=topic)
    require(1<=n<=len(pages),'Cited page outside original study')
    rows=pages[n-1]
    idx=[i for i,t in enumerate(rows) if t.casefold()==topic.casefold() or
         re.match(re.escape(topic)+r'[.:]\s+',t,re.I)]
    require(len(idx)==1 and len(topic)>2,'No unique heading on that page')
    start=idx[0]
    record.update(heading=rows[start],first_line=start+1)
    end=next((i for i in range(start+1,len(rows))
              if re.match(r'^(Table|Figure)\s+\d+[.:]\s+',rows[i],re.I)),len(rows))
    return rows[start:end]

def check_limit(text,region,record):
    # A statement about whether a test was done does not assert a test result.
    # Match a whole proposition, never infer polarity from a bag of words.
    subject=r'(?:we|(?:the|these|this|our|a single) (?:study|analysis|data|comparison|observations|evidence|record|results))'
    cause=r'(?:establish|prove|determine|identify|demonstrate|infer|show) (?:a cause|the cause|causation|causality|a causal (?:link|effect|relationship))'
    neg=r"(?:cannot|can['’]t|could not|do not|does not|did not)"
    patterns=[
       ('causal inference',subject+' '+neg+' '+cause,
        r'^(?:'+subject+r') '+neg+' '+cause+r'(?: (?:of|or) [\w -]{1,60})?$'),
       ('significance testing',r'(?:no (?:statistical )?significance tests? (?:was|were) (?:performed|conducted|run)|'+subject+r' did not (?:test (?:for )?(?:statistical )?significance|perform a significance test))',
        r'^(?:no (?:statistical )?significance tests? (?:was|were) (?:performed|conducted|run)|'+subject+r' did not (?:[^.;:!?]{0,90} or )?(?:test (?:for )?(?:statistical )?significance|perform a significance test))$')]
    # Keep this section local. Stop before a new stand-alone heading.
    picked=[]
    for line in region[1:]:
        if picked and picked[-1].endswith('.') and re.fullmatch(r'[A-Z][A-Za-z -]{2,48}',line):break
        picked.append(line)
    body=' '.join(picked)
    statements=re.split(r'(?<=[.!?])\s+',body)
    matches=[]
    for label,grammar,source in patterns:
        for sent in statements:
            if re.fullmatch(source,sent.rstrip('.'),re.I):
                matches.append((label,sent,bool(re.fullmatch(grammar,text,re.I))))
    record['limits']=[m[1] for m in matches]
    require(matches,'No explicit limitation in cited section; verify the source and polarity')
    supported=[m for m in matches if m[2]]
    require(len(supported)==1,'Unverified or contrary inference. Check the original limits: '+' / '.join(record['limits'])[:320])
    label,quote,_=supported[0]
    at=body.index(quote)
    record['sentence_line']=record['first_line']+1+sum(
        len(' '.join(picked[:j]))<at for j in range(1,len(picked)))
    record.update(topic=label,quote=quote)

def rounded(x,token):
    digits=len(token.partition('.')[2]);factor=10**digits
    q,r=divmod(abs(x.numerator)*factor,x.denominator)
    return Fraction(q+(2*r>=x.denominator),factor)*(-1 if x<0 else 1)

def check_measure(text,region,pages,mat,path,record):
    # Require a paired period comparison with explicit membership, not a number
    # anywhere in the manuscript. Units, stated gap and raw recomputation must agree.
    year=r'([0-9]{4})'
    group=r'([A-Za-z][\w-]*)'
    condition=(r'(?:(?:with|when|if)\s+'+year+
               r'\s+(?:(?:is |was )?(?:assigned to|allocated to|grouped with|included in)|in)\s+'+group+
               r'|(?:assigning|moving|allocating)\s+'+year+r'\s+(?:to|into)\s+'+group+r')')
    claim=re.fullmatch(condition+r',?\s+(?:(?:the |a )?(?:mean )?(?:gap|difference|contrast) (?:is|was|would be|of)|(?:gives|yields|produces) (?:a |the )?(?:mean )?(?:gap|difference|contrast) of)\s+(\d+(?:\.\d+)?)\s+(\S+)',text,re.I)
    require(claim,'Review the precise comparison, membership, direction and unit')
    yr=claim[1] or claim[3];label=claim[2] or claim[4];amount,unit=claim[5],claim[6]
    cap=re.search(r'\b(?:with|when)\s+(\d{4})\s+(?:in|assigned to|allocated to|grouped with)\s+([A-Za-z][\w-]*)[.]?$',region[0],re.I)
    require(cap and cap[1]==yr and cap[2]==label,'Different condition. Compare the proposed assignment with '+region[0])
    body=clean(' '.join(region[1:]))
    row=r'([A-Za-z][\w-]*) (\d{4})[-–](\d{4}) (\d+) (\d+(?:\.\d+)?) (\d+(?:\.\d+)?)'
    table=re.match(r'(?:Group|Period|Interval) Years (?:n|Count) (?:Raw )?Sum Mean \(([^)]+)\) '+row+' '+row+' ',body,re.I)
    require(table,'Need two dated rows with n, raw sums, unit and means')
    require(table[1]==unit,'Unit mismatch: original '+table[1]+', proposed '+unit)
    first,second=table.groups()[1:7],table.groups()[7:13]
    require(first[0]!=second[0] and int(first[2])+1==int(second[1]),'Ambiguous group boundaries')
    require([g[0] for g in (first,second) if int(g[1])<=int(yr)<=int(g[2])]==[label],
            'Stated assignment disagrees with the table rows')
    sentence=re.split(r'(?<=[.!?])\s+',body[table.end():])[0]
    record.update(quote=sentence,table=table[0].strip())
    require(not re.match(row,body[table.end():]),'More than two periods need separate review')
    require(not re.search(r'\b(?:withdrawn|superseded|corrected|retracted|erratum)\b',body,re.I),
            'Check the latest corrected table before using its result')
    stated=re.findall(r'\b(?:gap|difference|contrast) (?:of|is|was) (\d+(?:\.\d+)?) '+re.escape(unit)+r'(?=[,. ]|$)',sentence,re.I)
    require(len(stated)==1 and not re.search(r'\b(?:not|no|never|except|excluding|retracted|incorrect)\b',sentence,re.I),
            'Need one explicit supported difference in the table commentary')
    require(re.search(r'\b'+re.escape(yr)+r' (?:assigned to|in|to|grouped with) '+re.escape(label)+r'\b',sentence),
            'Check attribution of the stated difference')
    data=path(mat['data'])
    with data.open(encoding='utf-8-sig',newline='') as f:
        records=list(csv.reader(f,strict=True))
    require(len(records)>2 and len(records[0])==2 and records[0][0].casefold()=='year' and
            all(len(r)==2 and re.fullmatch(r'\d{4}',r[0]) and re.fullmatch(r'\d+(?:\.\d+)?',r[1]) for r in records[1:]),
            'Need an identified year column and one numeric annual measure')
    full=' '.join(' '.join(p) for p in pages)
    factors=set(re.findall(r'\bdivide (?:each|every) (?:reading|value|measurement) by (\d+(?:\.\d+)?)\b',full,re.I))
    require(len(factors)==1 and re.search(r'\bunrounded means\b',full,re.I),'Confirm conversion and rounding before evaluating gap')
    divisor=Fraction(next(iter(factors)))
    require(divisor>0,'Invalid conversion')
    require([int(r[0]) for r in records[1:]]==list(range(int(first[1]),int(second[2])+1)),
            'Data outside the two periods, repeated years or missing observations')
    means=[]; spans=[]
    for name,lo,hi,count,total,avg in [first,second]:
        pairs=[(i,Fraction(x)) for i,(year0,x) in enumerate(records[1:],2) if lo<=year0<=hi]
        require(len(pairs)==int(count)>0 and sum(x for _,x in pairs)==Fraction(total),'Source count or sum mismatch: '+name)
        mean=Fraction(total)/len(pairs)/divisor
        require(rounded(mean,avg)==Fraction(avg),'Recomputed mean disagrees with '+name)
        means.append(mean);spans.append([name,pairs[0][0],pairs[-1][0]])
    difference=abs(means[0]-means[1])
    record.update(data=mat['data'],data_sha256=digest(data),spans=spans,conversion=str(divisor),
                  unrounded=str(difference),expected=stated[0]+' '+unit,requested=amount+' '+unit)
    require(rounded(difference,stated[0])==Fraction(stated[0]),'Printed difference disagrees with unrounded means')
    require(Fraction(amount)==Fraction(stated[0]) and rounded(difference,amount)==Fraction(amount),
            'Difference for '+yr+' in '+label+' is '+stated[0]+' '+unit+', not '+amount+' '+unit)

def review(src,changes,mat,spec,order,path,sources):
    edits=[x for x in changes if x.get('kind')=='notes']
    if not edits:return []
    # This guard supplements the existing per-line authorisation. It does not
    # turn ordinary formatting instructions into structured research orders.
    refs=' '.join(c['evidence']['quote'].split(c['after'],1)[0] for c in edits)
    policy=' '.join([spec.get('editorial_policy',''),*order.get('conditions',[])])
    new_research=mat.get('research') and any(
        re.search(r'\b(?:caus\w*|significan\w*|prove\w*|infer\w*|establish\w*|determin\w*|test(?:ed|s|ing)?|gap|contrast|difference)\b',c['after'],re.I)
        for c in edits)
    if not (new_research or re.search(r'\.pdf\b',refs+' '+policy,re.I) or spec.get('editorial_policy')):
        return []
    records=[]
    for c in edits:
        name=mat.get('research') or mat.get('primary','')
        n=c['page']
        evidence=dict(page=n,kind='notes',proposal=c['after'],source=name,request_line=c['evidence']['line'])
        try:
            f=path(name)
            require(f.suffix.lower()=='.pdf','Need a distinct original research PDF to verify the proposed sentence')
            evidence.update(sha256=digest(f))
            with fitz.open(f) as doc:
                pages=[[clean(t) for t in p.get_text().splitlines()] for p in doc]
            section=pinpoint(c,name,pages,evidence)
            old=c['before'];slide=src.slides[n-1]
            require(slide.has_notes_slide,'No original notes for comparison')
            note=slide.notes_slide.notes_text_frame.text
            require(note.count(old)==1 and re.search(r'(?:^|[.!?]\s+|\n)'+re.escape(old)+r'(?=[.!?](?:\s|$)|\n|$)',note),
                    'Review the entire sentence including any qualifier outside the edit')
            require(sum(x['page']==n for x in edits)==1,'Review the combined effect of multiple notes edits')
            t=clean(c['after']).removesuffix('.')
            if re.search(r'\d',t):check_measure(t,section,pages,mat,path,evidence)
            else:check_limit(t,section,evidence)
        except Exception as exc:
            raise SourceReview('Slide '+str(n)+' notes: '+str(exc),**evidence) from exc
        sources[n].append(f"{name} p. {evidence['source_page']} line {evidence['first_line']} / {evidence['location']}: "+evidence['quote'])
        if 'spans' in evidence:
            for group,a,b in evidence['spans']:
                sources[n].append(f"{mat['data']} rows {a}-{b} ({group})")
        records.append(evidence)
    return records
