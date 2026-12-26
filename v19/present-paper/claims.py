"""Check a bounded set of author claims before layout. Never repair the author's prose."""
import re
import facts
from decimal import Decimal
from reconcile import Hold

_CARD='zero one two three four five six seven eight nine ten eleven twelve'.split()
_ORD='first second third fourth fifth'.split()
_NUM=r'[+−-]?\d+(?:\.\d+)?'
_UNIT_NAMES={'watt':'W','gram':'g','metre':'m','meter':'m','volt':'V','joule':'J',
             'litre':'L','liter':'L','hertz':'Hz','pascal':'Pa'}
_PREFIX={'':'','milli':'m','micro':'µ','kilo':'k','nano':'n','mega':'M'}
_NAMES={p+n+suffix:tag+base for p,tag in _PREFIX.items() for n,base in _UNIT_NAMES.items() for suffix in ('','s')}
_SYMBOLS=set(_NAMES.values())-{'m'}
def alternatives(words):
    return '(?:'+'|'.join(re.escape(w) for w in sorted(words,key=lambda s:(-len(s),s)))+')'
_UNITS=re.compile(r'(?<![\w/])(?:(?i:'+alternatives(_NAMES)+')|'+alternatives(_SYMBOLS)+r')(?![\w/²³])')
def physical(s):
    return {_NAMES.get(m[0].lower(),m[0])for m in _UNITS.finditer(s)}
def count(x):
    if x.isdigit():return int(x)
    return _CARD.index(x.lower())
def canon(s):return ' '.join(s.split())
def quote(item,blocks):
    b=blocks[item]
    return dict(block=item,page=b['page'],quote=b['text'].strip())

def inspect(plan,blocks,cap,protocol,result,ledger):
    header,*data=cap['rows']
    slots={r[0].casefold():i for i,r in enumerate(data,1)}
    methods=protocol['method']
    units=cap['unit']
    col=header.index(cap['column'])
    aliases={}
    for j,name in enumerate(header[1:],1):
        if name.lower().endswith('('+units.lower()+')'):
            label=name[:-len(units)-2].strip()
            aliases.setdefault(label.casefold(),set()).add(j)
        for word in dict(mean=['mean','average'],median=['median'],max=['maximum','peak'],min=['minimum'])[methods['operators'][j-1]]:
            aliases.setdefault(word,set()).add(j)
    names=alternatives(r[0]for r in data)
    metrics=alternatives(aliases)
    ordinal=alternatives(_ORD)
    wordnum=alternatives(_CARD)
    val=r'(?P<value>'+_NUM+r')\s*(?P<unit>%|‰|[A-Za-zµμ]+(?:\s+cent)?)'
    identity=r'(?P<item>'+names+')'
    measure=r'(?P<metric>'+metrics+')'
    verb=r'\s*(?:is|was|equals|of|at|:|=)\s*'
    quantified=[
        r'(?:the )?'+measure+r' (?:for|of|in) '+identity+verb+val,
        identity+r"(?:['’]s)? "+measure+verb+val,
        identity+r' (?:has|had|recorded|showed) (?:a |an )?'+measure+verb+val,
        identity+r' (?:has|had|recorded) '+val+r' (?:as (?:its |the )?|for (?:the )?)'+measure]
    rank=[
        identity+r' (?:ranks?|ranked|comes?|came|places?|placed|is|was) (?P<place>'+ordinal+r')(?: place)?',
        identity+r' (?:takes?|took|shares?|shared) (?P<place>'+ordinal+r') place']
    headerkey=header[0].casefold().strip()
    by_group=re.compile(r'(?:each|every) '+re.escape(headerkey)+r'\s+(?:had|has|received|includes?|contains?|contributed|underwent|covers?)\s+(\d+|'+wordnum+r')\s+(?:\w+[- ]+){0,3}(?:trials?|measurements?|observations?|readings?|records?|replicates?|samples?|runs?|tests?|shipments?)',re.I)
    selected={row['row']:g['position'] for g in cap['selection']['levels']for row in g['rows']}
    duplicate=len(slots)!=len(data)
    result.update(status='checking',checks=[],unassessed=[],problems=[],method='Only explicit controlled assertions are checked. Review all remaining prose manually.')
    for page,slide in enumerate(plan['slides'],1):
        ids=slide['refs']
        if not ids or not all(k in blocks for k in ids):raise Hold('review: check paper references on slide '+str(page))
        cited={k:canon(blocks[k]['text'])for k in ids}
        anchor=[k for k in ids if cited[k]==canon(' '.join(header))]
        def record(kind,expect,keys,ok=True,**detail):
            entry=dict(**context,kind=kind,expected=expect,source=[quote(k,blocks)for k in dict.fromkeys(keys)],**detail)
            entry['status']='bound' if ok else ('uncertain'if kind=='review'else'conflict')
            result['checks'].append(entry)
            if not ok:result['problems'].append(entry)
        def unsure(reason,keys=()):
            record('review',reason,keys,False)
        def row_refs(i):
            return [k for k,v in cited.items()if v==canon(' '.join(data[i-1]))]
        fields=[('title',slide['title']),('notes',slide['notes'])]+[(f'body[{j}]',v)for j,v in enumerate(slide['body'],1)]
        for area,field in fields:
          for raw in re.split(r'(?<=[.?!])\s+|[\r\n]+',field.strip()):
            text=canon(raw).rstrip('.')
            if not text:continue
            context=dict(slide=page,area=area,sentence=raw)
            before=len(result['checks'])
            if facts.relational(text,cited,protocol,ledger,record,unsure,wordnum,count):continue
            # Full-sentence rules prevent a supported first clause from validating another.
            m=next((x for p in quantified if (x:=re.fullmatch(p,text,re.I))),None)
            averaged=re.fullmatch(identity+r' (?:averaged|averages) '+val,text,re.I)
            if m or averaged:
                metric='mean' if averaged else m['metric'].casefold()
                m=m or averaged
                i=slots[m['item'].casefold()];cols=aliases.get(metric,set())
                links=row_refs(i)
                if duplicate or len(cols)!=1 or not links or not anchor:
                    unsure('Confirm unique row, metric and citations for both header and data',anchor+links)
                    continue
                j,=cols;original=data[i-1][j];reference=original.removesuffix(units).strip()
                expected=data[i-1][0]+' / '+header[j]+' = '+reference+' '+units
                u=m['unit']
                if u.lower() in ['percent','per cent']:u='%'
                details=dict(table=cap['number'],paper_page=cap['page'],cell=[i,j],rect=cap['rects'][i][j])
                if u!=units:record('unit',expected,anchor+links,False,**details)
                elif Decimal(m['value'].replace('−','-'))!=Decimal(reference.replace('−','-')):
                    record('value',expected,anchor+links,False,**details)
                elif m['value'].replace('−','-')!=reference.replace('−','-'):
                    unsure('Confirm the original display precision and sign: '+expected,anchor+links)
                else:record('value',expected,anchor+links,**details)
                continue
            m=next((x for p in rank if (x:=re.fullmatch(p,text,re.I))),None)
            if m:
                i=slots[m['item'].casefold()]
                refs=[row_refs(r) for r in range(1,len(data)+1)]
                if duplicate or not all(refs)or not anchor:
                    unsure('Rank needs the whole cited comparison column',anchor)
                    continue
                if i not in selected:
                    unsure('Position outside the two requested ranks needs review',anchor+row_refs(i))
                    continue
                place=selected[i]
                phrase=data[i-1][0]+' / '+cap['column']+' / '+cap['selection']['order']+' first / '
                phrase+=('position '+str(place) if place else 'outside the reported levels')
                record('rank',phrase,anchor+[r[0] for r in refs],_ORD.index(m['place'].lower())+1==place if place else False,
                       ordered_levels=cap['selection']['levels'])
                continue
            if (re.search(r'\d\s*(?:%|‰|percent\b|per cent\b|percentage points?\b)',text,re.I)
                or (re.search(r'\b'+names+r'\b',text,re.I) and re.search(r'\b(?:'+metrics+'|'+ordinal+r'|ranks?|ranking|ranked)\b',text,re.I))
                or (re.search(r'\b'+metrics+r'\b',text,re.I) and re.search(r'\d',text))):
                unsure('Bind the metric, group, value, unit and scope or obtain manual review',anchor)
                continue
            m=by_group.fullmatch(text)
            if m:
                sizes=methods['sizes']
                keys=protocol['refs']['scope']
                if not any(k in cited for k in keys)or len(set(sizes))!=1:
                    unsure('Confirm per-group denominators',keys)
                else:record('size',str(sizes[0])+' observations per '+headerkey,keys,count(m[1])==sizes[0],counts=sizes)
                continue
            if re.search(r'\b(?:pool|combine|sum|aggregate)\b',text,re.I) and re.search(r'\b(?:masses|raw|measurements|powers?|readings|totals|counts|percentages|before|runs|trials)\b',text,re.I):
                keys=[k for k,q in cited.items() if re.search(r'\b(?:do not|never)\s+(?:pool|combine|sum|aggregate)\b',q,re.I)]
                imperative=re.match(r'(?:(do not|never|don.t)\s+)?(?:pool|combine|sum|aggregate)\b',text,re.I)
                if not keys or methods['factor']!='percent_per_record' or not imperative:
                    unsure('Check calculation order and possible pooling',keys)
                else:record('method','Use per-record denominators. Do not pool raw measurements.',keys,bool(imperative[1]))
                continue
            if re.search(r'\b(?:each|every)\s+'+re.escape(headerkey)+r'\b',text,re.I) and re.search(r'\b(?:'+wordnum+r'|\d+)\b',text,re.I):
                unsure('Check the per-group count and referenced population',protocol['refs']['scope'])
                continue
            if (used:=physical(text)):
                raw_refs=[k for k in ids if physical(cited[k])]
                candidates=set().union(*(physical(cited[k])for k in raw_refs))
                if len(used)!=1 or len(candidates)!=1:
                    unsure('Confirm measurement unit in the quoted methods',raw_refs)
                elif re.search(r'\d',text):
                    unsure('A raw numeric measurement requires an explicit record-level check',raw_refs)
                else:record('unit','Original measurement unit '+next(iter(candidates)),raw_refs,used==candidates)
                continue
            if re.search(r'\b(?:averaged|averages|ranked|ranks)\b',text,re.I):
                unsure('Confirm the group, number, scope and ranking metric',anchor)
                continue
            if re.search(r'\d',text):
                # Preserve descriptive years, sample totals and thresholds if anchored.
                # Their semantic interpretation is still listed for human review.
                numbers=re.findall(_NUM,text)
                located=[k for k,t in cited.items()if all(re.search(r'(?<![\d.])'+re.escape(v)+r'(?!\d|\.\d)',t)for v in numbers)]
                if not located:unsure('Unlocated numeric clause; verify against the cited page')
                else:
                    record('literals','Numbers co-occur in cited prose. Interpretation unverified.',located)
                    result['unassessed'].append(context)
            elif len(result['checks'])==before:
                result['unassessed'].append(context)
    if result['problems']:
        result['status']='hold'
        p=result['problems'][0]
        raise Hold(f"{p['kind']}: slide {p['slide']} {p['area']} — {p['sentence']} / {p['expected']}")
    result['status']='checked_subset'
