"""One numeric result per row of a transcribed summary table. No imputation."""
from collections import Counter,defaultdict
from decimal import localcontext,Inexact,InvalidOperation
import json,re
from packet import run,save,csvout,resolve
from cells import read,number,RESERVED

WIDTH=str.maketrans({chr(c):chr(c-65248) for c in range(65281,65375)})
def narrow(s):
    return s.strip().translate(WIDTH).replace('−','-').replace('µ','μ')

def mapping(src,p):
    units={};scales={};marks=defaultdict(dict)
    for i,r in enumerate(read(resolve(src,p['units']))[1],2):
        m=r['metric'];u=narrow(r['unit']);bounds=r['bounds']
        a,b=number(r['lower']),number(r['upper'])
        scale=(r['target'],a,b,bounds)
        k=(m,u)
        if (not m.strip() or not u or not scale[0].strip() or k in units or
                scales.setdefault(m,scale)!=scale or bounds not in ('[]','[)','(]','()') or
                a>b or (a==b and bounds!='[]') or number(r['factor'])<=0):
            raise ValueError('conflicting unit or QC mapping, record '+str(i))
        units[k]=(i,r)
    for i,r in enumerate(read(resolve(src,p['notes']))[1],2):
        m=r['metric'];token=r['mark']
        if (m not in scales or not token.strip() or token!=token.strip() or token in marks[m]
            or r['action'] not in ('flag','suppress') or not r['meaning'].strip()
            or re.search(r'[0-9.,+−-]$',narrow(token))):
            raise ValueError('invalid footnote at record '+str(i))
        marks[m][token]=(i,r)
    return units,scales,marks

def point(row,p,c,m,units,scales,notes):
    raw=row[c['value']];unit=row[c['unit']];s=raw.strip();u=narrow(unit)
    key=(m,u);rid,r=units.get(key,(None,None))
    # Read declared suffixes before any compatibility conversion.
    marks=[];steps=[]
    while s:
        hits=[t for t in notes if s.endswith(t)]
        if not hits:break
        if len(hits)>1:raise ValueError('ambiguous footnote suffix')
        t=hits[0];marks.append(t);s=s[:-len(t)].rstrip()
    if row[c['note']].strip():marks.append(row[c['note']].strip())
    marks=list(dict.fromkeys(marks))
    known=[notes[t] for t in marks if t in notes]
    if marks:steps.append('footnote')
    info=dict(raw=raw,unit_raw=unit,unit=u,unit_record=rid,unknown_unit=m in scales and r is None,
              marks=marks,note_records=[i for i,d in known],annotations=[d for i,d in known],
              source=p['units'],source_ref=row[c['ref']],target_unit=scales[m][0] if m in scales else None,
              steps=steps,threshold=None)
    def finish(status,value=''):
        return dict(info,status=status,value=value)
    if m not in scales:return finish('unknown_metric')
    if len(known)!=len(marks):return finish('unknown_note')
    if any(d['action']=='suppress' for i,d in known):return finish('suppressed')
    t=narrow(s)
    if t!=raw:steps.append('normalize')
    if not t:return finish('empty')
    if t in p['sentinels']:return finish(p['sentinels'][t])
    match=re.match(r'^(<=|>=|<|>|≤|≥|~|≈)\s*',t)
    if match:t=t[match.end():]
    if p['decimal']=='comma':t=t.replace(',','.')
    if not t.isascii():return finish('invalid')
    try:x=number(t)
    except InvalidOperation:return finish('invalid')
    y=None
    if r:
        with localcontext() as ctx:
            ctx.prec=800;ctx.traps[Inexact]=True
            y=x*number(r['factor'])+number(r['offset'])
        steps.append('unit_map')
        info.update(factor=r['factor'],offset=r['offset'],converted=format(y,'f'))
    if match:
        info['threshold']=dict(op=match[1],raw_value=t,target_value=None if y is None else format(y,'f'))
        return finish('qualified')
    if not r:return finish('unknown_unit')
    _,lo,hi,br=scales[m]
    info['bounds']=[br,str(lo),str(hi)]
    if y<lo or y>hi or (y==lo and br[0]=='(') or (y==hi and br[1]==')'):
        return finish('range_review')
    return finish('ok',format(y,'f'))

def analyse(src,out,p):
    header,raw,lines=read(resolve(src,p['data']),p.get('encoding','utf-8-sig'),p['delimiter'])
    c=p['columns'];v,u=c['value'],c['unit']
    if (len(set(c.values()))!=len(c) or not set(c.values())<=set(header)
            or p['duplicate']!='first_exact_review_conflict' or p['decimal'] not in ('dot','comma')
            or any(k not in ('trim','casefold') for k in p['key_ops'])
            or any(not k or not isinstance(a,str) or not a or a=='ok' for k,a in p['sentinels'].items())):
        raise ValueError('review columns, duplicate policy, decimal and missing codes')
    units,scales,notes=mapping(src,p)
    # Apply exactly the same safe width and sign rules to dictionary keys.
    codes={}
    for key,label in p['sentinels'].items():
        canonical=narrow(key)
        if not canonical or label in RESERVED or not label.strip() or label!=label.strip() or codes.setdefault(canonical,label)!=label:
            raise ValueError('ambiguous normalized missing code')
    for m,marks in notes.items():
        if any(code.endswith(narrow(mark)) for mark in marks for code in codes):
            raise ValueError('resolve missing code and annotation overlap for '+m)
    p=dict(p,sentinels=codes)
    clean=[];events=[];values={};groups=defaultdict(list);delta=[];per=defaultdict(Counter)
    for i,x in enumerate(raw,2):
        y=x.copy();m=x[c['metric']];k=x[c['key']]
        for op in p['key_ops']:k=k.strip() if op=='trim' else k.casefold()
        groups[k,m].append(i)
        e=point(x,p,c,m,units,scales,notes[m])
        e.update(record=i,lines=lines[i-2],metric=m,column=v,source_file=p['data'],key=[k,m])
        events.append(e);values[i]=e;per[m][e['status']]+=1
        y[v]=e['value']
        if e['status']=='ok':
            y[u]=e['target_unit']
            events.append(dict(record=i,column=u,raw=x[u],value=y[u],status='unit_label',lines=e['lines'],
                               unit_record=e['unit_record'],source=p['units'],source_ref=e['source_ref']))
        delta.extend(dict(record=i,column=t,before=x[t],after=y[t]) for t in (v,u) if x[t]!=y[t])
        clean.append(y)
    reviews=[];actions={}
    for key,ids in groups.items():
        kind='missing' if not all(z.strip() for z in key) else 'unique' if len(ids)==1 else (
            'exact' if all(raw[j-2]==raw[ids[0]-2] for j in ids) else 'conflict')
        if kind!='unique':reviews.append(dict(key=key,kind=kind,records=ids))
        for j in ids:
            action='review' if kind in ('missing','conflict') else 'copy' if j!=ids[0] else (
                'use' if values[j]['status']=='ok' else 'hold')
            values[j].update(key_kind=kind,action=action)
            actions[j]=action
    usable=[row for i,row in enumerate(clean,2) if actions[i]=='use']
    status=Counter(e['status'] for e in values.values())
    main=dict(rows=len(raw),valid=status['ok'],usable=len(usable),status=dict(status),changed=len(delta),
              unknown_units=sum(e['unknown_unit'] for e in values.values()),notes=sum(bool(e['marks']) for e in values.values()),
              review_groups=len(reviews),artifacts=['clean.csv','usable.csv','cells.jsonl','qc.json','report.md','provenance.json'])
    qc=dict(main,keys=reviews,actions=actions,by_metric=per,changed_rows=len({a['record'] for a in delta}))
    stats={}
    for metric,freq in per.items():
        count=sum(freq.values())
        stats[metric]=dict(rows=count,valid=freq['ok'],unavailable=count-freq['ok'],
                           unavailable_rate=(count-freq['ok'])/count,usable=0,qualified=freq['qualified'],
                           unit_issues=0,original_units=Counter(),target=scales[metric][0] if metric in scales else None)
    for e in values.values():
        data=stats[e['metric']]
        data['usable']+=int(e['action']=='use')
        data['unit_issues']+=int(e['unknown_unit'])
        data['original_units'][e['unit_raw']]+=1
    if sum(x['usable'] for x in stats.values())!=len(usable):
        raise ValueError('usable count differs')
    qc['profile']=stats
    csvout(out/'clean.csv',header,clean);csvout(out/'usable.csv',header,usable)
    (out/'cells.jsonl').write_text(''.join(json.dumps(e,ensure_ascii=False)+'\n' for e in events))
    save(out/'changes.json',delta);save(out/'qc.json',qc)
    # Reconstruct all original cells from the persisted change ledger.
    back=read(out/'clean.csv')[1]
    for t in json.loads((out/'changes.json').read_text()):
        row=back[t['record']-2]
        if row[t['column']]!=t['after']:raise ValueError('ledger mismatch')
        row[t['column']]=t['before']
    if back!=raw:raise ValueError('irreversible change')
    lines=['# 汇总表复核','',f"输入 {len(raw)} 行，有效 {status['ok']} 格，可用 {len(usable)} 行，变动 {len(delta)} 格。",
           f"有脚注或未识别标记 {main['notes']} 格，未识别单位 {main['unknown_units']} 格。两项可能与其他问题重合。",
           '有效按数值判定。可用另排除缺键、冲突及完全重复的后续记录。','','|状态|格数|','|---|---:|']
    lines+=[f'|{k}|{n}|' for k,n in sorted(status.items())]
    lines+=['','[全表](clean.csv) · [可用表](usable.csv) · [逐格证据](cells.jsonl) · [按指标和键复核](qc.json) · [变化](changes.json)',
            '逐格证据含原表位置、物理行、脚注、限定方向与换算后的界值。字典和注释记录号从表头为 1 起算。']
    lines+=['','|指标|行|有效|非有效占比|可用|限定值|单位待核|','|---|---:|---:|---:|---:|---:|---:|']
    for metric,r in stats.items():
        name=' '.join(metric.split()).replace('|',r'\|') or '（未标明）'
        lines.append(f"|{name}|{r['rows']}|{r['valid']}|{r['unavailable_rate']:.2%}|{r['usable']}|{r['qualified']}|{r['unit_issues']}|")
    lines+=['','非有效占比按指标内未得到合格点值的行数除以总行数，包含限定值和需核实记录。单位待核可与其他状态重合。','']
    for r in reviews:lines.append(f"- {r['kind']} 记录 {r['records']}")
    limits=['仅核对汇总转录值，不补缺或推算个体。限定值不作为点估计。冲突键须回原表确认。']
    (out/'report.md').write_text('\n'.join(lines+['',*limits])+'\n')
    exc=[dict(record=j,reason=e['status'],action=e['action'],unit_unknown=e['unknown_unit'],marks=e['marks']) for j,e in values.items()
         if e['action']!='use' or e['marks']]
    return main,limits,exc,[dict(path='changes.json',count=len(delta))],'complete',{}

if __name__=='__main__':run(analyse)
