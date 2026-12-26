"""Read-only statement audit. A reviewed-copy digest cannot override a failed calculation."""
from copy import deepcopy
import csv,hashlib,json,re
from fractions import Fraction
from reconcile import require, display, numeric, summaries

def reviewed(plan, manifest, proof):
    clean=deepcopy(plan)
    checks=[]
    for i,slide in enumerate(clean['slides'],1):
        if 'reviewed_copy' in slide:checks.append((i,slide.pop('reviewed_copy')))
    proof['copy_checks']=[]
    for no,digest in checks:
        body=dict(manifest=manifest,slide=no,plan=clean)
        actual=hashlib.sha256(json.dumps(body,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
        proof['copy_checks'].append(dict(slide=no,expected=actual,provided=digest))
        require(actual==digest,'stale',f'Slide {no} or its context differs from the reviewed copy. Review this exact text.')

def ledger(src,protocol,verified,cap):
    """Publish independently replayable statements, not just which test fired."""
    m=protocol['method'];percent=m['factor']=='percent_per_record'
    rows=cap['rows'];heading=rows[0];col=heading.index(cap['column'])
    with (src/protocol['source']).open(encoding='utf-8-sig',newline='') as fh:
        records=list(csv.DictReader(fh,strict=True))
    stats={};bins={}
    for i,line in enumerate(rows[1:],1):
        label=line[0];indices=verified['included'][label]
        x=[numeric(records[j-2][m['value']],str(j)) for j in indices]
        if percent:
            den=[numeric(records[j-2][m['divisor']],str(j)) for j in indices]
            require(all(y>0 for y in den),'denominator','Reconfirm record denominators')
            vals=[100*a/b for a,b in zip(x,den)]
        else:vals=x
        calc=summaries(vals)
        cells={}
        for j,op in enumerate(m['operators'],1):
            value=display(calc[op],m['digits'])
            require(Fraction(value)==numeric(line[j].removesuffix(m['unit']),heading[j]),'values','Recheck '+label+' '+heading[j])
            cells[heading[j]]=dict(metric=op,raw=str(calc[op]),printed=line[j],rect=cap['rects'][i][j])
        entry=dict(record_ids=indices,n=len(indices),measurements=[str(v) for v in vals],cells=cells)
        if percent:
            entry['mean_of_percentages']=str(calc['mean'])
            entry['pooled_ratio_not_used']=str(100*sum(x)/sum(den))
        stats[label]=entry
        bins.setdefault(Fraction(display(calc[m['operators'][col-1]],m['digits'])),[]).append(i)
    order=cap['selection']['order']
    levels=[bins[x]for x in sorted(bins,reverse=order=='highest')[:len(cap['selection']['levels'])]]
    require(verified['ranked_rows']==levels,'ranking','Record order differs from table')
    statements=[]
    for k,idx in enumerate(levels,1):
        for i in idx:
            label=rows[i][0]
            stats[label]['rank']=k
            statements.append(dict(group=label,count=stats[label]['n'],value=rows[i][col],
                                   rank=k,heading=cap['column'],unit=cap['unit']))
    return dict(source=protocol['source'],sha256=protocol['data_sha256'],groups=stats,
                direction=order,ranking=statements,group_key=heading[0],unit=cap['unit'],
                method=m['factor'],operators=m['operators'],references=verified['references'],
                description=('Compute each percentage with its own positive denominator. Average those percentages with equal weights when reporting a mean.' if percent else 'Use the original measurements.'))

def relational(text,cited,protocol,book,record,unsure,wordnum,count):
    """Match complete assertions against the already authorized population and arithmetic."""
    scope=protocol['refs']['scope'];measure=protocol['refs']['measure'];stats=protocol['refs']['statistics']
    group=re.escape(book['group_key'])
    nouns=r'(?:observations?|measurements?|runs?|tests?|samples?|trials?|inspections?|records?|replicates?|readings?)'
    relation=r'(?:per|for each|for every)\s+'
    n=r'(?P<n>\d+|'+wordnum+')'
    counted=n+r'\s+'+nouns+r'\s+'+relation+group
    m=re.fullmatch(r'(?:(?:we (?:took|collected|made|recorded|used|included|ran)|there (?:were|was)) )?'+counted,text,re.I)
    if m:
        ns={name:x['n']for name,x in book['groups'].items()}
        if len(set(ns.values()))!=1 or not set(scope).intersection(cited):
            unsure('Check the group sizes and cited population',scope)
        else:
            expected=next(iter(ns.values()))
            record('size',f'{expected} observations per '+book['group_key'],scope,count(m['n'])==expected,by_group=ns)
        return True
    directive=re.fullmatch(r'include '+counted+r', with equal weight',text,re.I)
    if directive:
        actual={name:x['n'] for name,x in book['groups'].items()}
        supported=[k for k in scope if k in cited and any(
            phrase.strip().rstrip('.').casefold()==text.casefold()
            for phrase in re.split(r'(?<=\.)\s+',cited[k]))]
        if len(supported)!=1 or len(set(actual.values()))!=1:
            unsure('Confirm count and equal weights against the cited method',scope)
        else:
            size=next(iter(actual.values()))
            record('size',f'{size} observations per '+book['group_key'],supported,
                   size==count(directive['n']),by_group=actual)
        return True
    if re.search(r'\b'+nouns+r'\s+'+relation+group+r'\b',text,re.I):
        unsure('Confirm the number of observations per group against the named records',scope)
        return True
    if book['method']!='percent_per_record':return False
    keys=list(dict.fromkeys(measure+stats+scope))
    # Order of operations is decided by the role of both operands, not 'sum' alone.
    total=r'(?:the )?(?:sum|total) of (?:the )?[a-z][\w-]*(?: [a-z][\w-]*)?'
    ratio=r'(?:we )?(?:divided? '+total+r' by '+total+r'|(?:computed?|calculated?|used?|reported?) (?:the )?ratio of (?:the )?(?:totals|sums))'
    mean=r'(?:we )?(?:averaged? (?:the )?(?:individual |per-run )?percentages(?: for (?:the )?individual (?:runs|observations|trials|records))?|(?:compute|calculate) each percentage before averaging)'
    pooled=re.fullmatch(ratio,text,re.I)
    regular=re.fullmatch(mean,text,re.I)
    if pooled or regular:
        if not all(set(k).intersection(cited)for k in (measure,stats)) or 'mean' not in book['operators']:
            unsure('Check the weighting method and its reference blocks',keys)
        else:
            compare={k:[d['mean_of_percentages'],d['pooled_ratio_not_used']]for k,d in book['groups'].items()}
            record('method',book['description'],keys,not pooled,individual_mean_vs_pooled_ratio=compare)
        return True
    if re.search(r'\b(?:sums?|totals?|aggregated?|pooled)\b',text,re.I) and re.search(r'\b(?:ratio|divid\w*|averag\w*|percentages?)\b',text,re.I):
        if not any(text.casefold()==phrase.strip().strip('.').casefold() for source in cited.values()for phrase in re.split(r'(?<=\.)\s+',source)):
            unsure('Check the order of aggregation against the cited method',keys)
            return True
    return False
