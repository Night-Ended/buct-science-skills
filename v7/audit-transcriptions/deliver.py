"""One numeric result per row of a transcribed summary table. No imputation."""
from collections import Counter,defaultdict
from decimal import Decimal,localcontext,Inexact,InvalidOperation
import json,re
from packet import run,save,csvout,resolve
from cells import read,number,RESERVED,numeric_codes
from origins import collect
from reconcile import disposition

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
    if p.get('no_note_column') and 'notes' not in p:return units,scales,marks
    for i,r in enumerate(read(resolve(src,p['notes']))[1],2):
        m=r['metric'];token=r['mark']
        if (m not in scales or not token.strip() or token!=token.strip() or token in marks[m]
            or r['action'] not in ('flag','suppress') or not r['meaning'].strip()
            or re.search(r'[0-9.,+−-]$',narrow(token))):
            raise ValueError('invalid footnote at record '+str(i))
        marks[m][token]=(i,r)
    return units,scales,marks

def spelling(s,p):
    # Strict numeric mode permits the mathematical minus, never width-folds a digit into a code.
    return s.strip().replace('−','-') if p.get('ascii_numbers') else narrow(s)

def codebook(p,notes,local=None):
    text={};decimal={};declared={}
    for rule in ([p,local] if local is not None else [p]):
        for field,target in [('sentinels',text),('numeric_sentinels',decimal)]:
            block=rule.get(field,{})
            if not isinstance(block,dict):raise ValueError('expected code map in '+field)
            for key,label in block.items():
                t=spelling(key,p)
                if (not t or not isinstance(label,str) or not label.strip() or label!=label.strip()
                        or label in RESERVED or target.setdefault(t,label)!=label):
                    raise ValueError('ambiguous or invalid '+field+' code '+key)
                declared.setdefault((field,t),dict(declared=key,source='plan.json' if rule is p else rule['source'],
                                                   scope='common' if rule is p else 'metric'))
    for metric,marks in notes.items():
        if any(t.endswith(spelling(mark,p)) for mark in marks for t in text):
            raise ValueError('resolve missing code and annotation overlap for '+metric)
    def decimal_text(t):return t.replace(',','.') if p['decimal']=='comma' else t
    numeric=numeric_codes(decimal,text,decimal_text)
    lookup={}
    if local is not None:
        for (field,t),record in declared.items():
            if field=='sentinels':lookup['text',t]=record
            else:lookup.setdefault(('decimal',number(decimal_text(t))),record)
    return dict(p,sentinels=text,_numeric=numeric,_lookup=lookup)

def scopes(src,p,raw,notes,scales):
    if 'by_metric' not in p:return {}
    c=p['columns'];v=c['value'];book=p['by_metric']
    if not isinstance(book,dict):raise ValueError('by_metric must be a map')
    absent={row[c['metric']] for row in raw}-set(book)
    if absent:raise ValueError('missing by_metric mapping for '+repr(sorted(absent)[:5]))
    result={}
    for m,fields in book.items():
        if m not in scales or not isinstance(fields,dict) or set(fields)!={v}:
            raise ValueError('expected mapped metric and only column '+v+' for '+m)
        rule=fields[v]
        if (not isinstance(rule,dict) or set(rule)-{'source','sentinels','numeric_sentinels'}
                or not {'sentinels','numeric_sentinels'}.intersection(rule)
                or not isinstance(rule.get('source'),str) or not rule['source'].strip()):
            raise ValueError('check code map and source for '+m+' / '+v)
        try:
            if not resolve(src,rule['source']).stat().st_size:raise ValueError('empty code source')
            result[m]=codebook(p,{m:notes[m]},rule)
        except ValueError as exc:raise ValueError(m+' / '+v+': '+str(exc)) from exc
    return result

def point(row,p,c,m,units,scales,notes,origin):
    raw=row[c['value']];unit=row[c['unit']];s=raw.strip();u=narrow(unit)
    key=(m,u);rid,r=units.get(key,(None,None))
    if origin['kind'] in ('formula','excel_error'):
        return dict(raw=raw,unit_raw=unit,unit=u,unit_record=rid,unknown_unit=m in scales and r is None,
                    marks=[row[c['note']]] if row[c['note']] else [],note_records=[],annotations=[],
                    source=p['units'],source_ref=row[c['ref']],target_unit=scales[m][0] if m in scales else None,
                    steps=['isolate_excel_cell'],threshold=None,status='formula_review' if origin['kind']=='formula' else 'excel_error',
                    value='',cache=origin.get('cache'),cache_type=origin.get('cache_type'))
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
    t=spelling(s,p)
    if t!=raw:steps.append('normalize')
    if not t:return finish('empty')
    if t in p['sentinels']:
        info['code_match']=dict(mode='text',token=t,**p['_lookup'].get(('text',t),{}))
        return finish(p['sentinels'][t])
    match=re.match(r'^(<=|>=|<|>|≤|≥|~|≈)\s*',t)
    if p.get('ascii_numbers') and not t[match.end() if match else 0:].isascii():
        steps.append('require_ascii')
        return finish('invalid')
    if match:t=t[match.end():]
    if p['decimal']=='comma':t=t.replace(',','.')
    if not t.isascii():return finish('invalid')
    try:x=number(t)
    except InvalidOperation:return finish('invalid')
    if not match and x in p['_numeric']:
        info['code_match']=dict(mode='decimal',token=t,code=str(x),**p['_lookup'].get(('decimal',x),{}))
        steps.append('numeric_sentinel')
        return finish(p['_numeric'][x])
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

def clean_table(src,out,p):
    c=p['columns'];v,u=c['value'],c['unit']
    for setting in ('no_note_column','write_key','ascii_numbers'):
        if setting in p and type(p[setting]) is not bool:raise ValueError('Boolean required: '+setting)
    if not isinstance(p['key_ops'],list) or len(set(p['key_ops']))!=len(p['key_ops']) or {'casefold','upper'}<=set(p['key_ops']):
        raise ValueError('ambiguous key operations')
    equivalence=p.get('reading_equality')
    if 'reading_equality' in p:
        # A source quotation preserves the scope for review. It cannot establish intent on its own.
        if (not isinstance(equivalence,dict) or set(equivalence)!={'mode','source','quote'}
                or equivalence['mode']!='converted' or equivalence['source']!='task.md'
                or not isinstance(equivalence['quote'],str) or not equivalence['quote'].strip()
                or equivalence['quote'] not in (src/'task.md').read_text(encoding='utf-8-sig')):
            raise ValueError('converted equality requires an explicit task citation')
    if p.get('write_key') and not p['key_ops']:raise ValueError('declare key operations before writing the key')
    header,raw,origins=collect(src,out,p)
    if (len(set(c.values()))!=len(c) or not set(c.values())<=set(header)
            or p['duplicate']!='first_exact_review_conflict' or p['decimal'] not in ('dot','comma')
            or any(k not in ('trim','casefold','upper') for k in p['key_ops'])
            or not isinstance(p.get('sentinels'),dict)):
        raise ValueError('review columns, duplicate policy, decimal and missing codes')
    # Scope this permission to spellings of a key already grouped by key_ops.
    normalize_id=p.get('duplicate_normalize_key',False)
    if type(normalize_id) is not bool or (normalize_id and not p['key_ops']):
        raise ValueError('normalized key equality requires explicit Boolean and key operations')
    ignored=p.get('duplicate_ignore',[])
    protected={c[t] for t in ('key','metric','value','unit','note')}
    if (not isinstance(ignored,list) or len(set(ignored))!=len(ignored)
        or set(ignored)-set(header) or protected.intersection(ignored)):
        raise ValueError('duplicate_ignore may exclude only explicitly authorized metadata fields')
    compare=[name for name in header if name not in ignored]
    exact_fields=[name for name in compare if not normalize_id or name!=c['key']]
    if equivalence:exact_fields=[name for name in exact_fields if name not in {v,u}]
    units,scales,notes=mapping(src,p)
    local=scopes(src,p,raw,notes,scales)
    p=codebook(p,notes)
    codes=p['sentinels']
    clean=[];events=[];values={};groups=defaultdict(list);delta=[];per=defaultdict(Counter)
    for i,x in enumerate(raw,2):
        y=x.copy();m=x[c['metric']];k=x[c['key']]
        for op in p['key_ops']:
            k={'trim':str.strip,'upper':str.upper,'casefold':str.casefold}[op](k)
        if p.get('write_key'):y[c['key']]=k
        groups[k,m].append(i)
        location=origins[i-2]
        pos=location[v]
        e=point(x,local[m] if local else p,c,m,units,scales,notes[m],pos)
        e.update(record=i,lines=pos['lines'],metric=m,column=v,source_file=pos['file'],key=[k,m],origin=pos,
                 key_origin=location[c['key']]['address'],unit_origin=location[u]['address'],
                 note_origin=location[c['note']]['address'],note_file=p.get('notes'),key_raw=x[c['key']],key_written=y[c['key']])
        events.append(e);values[i]=e;per[m][e['status']]+=1
        y[v]=e['value']
        if e['status']=='ok':
            y[u]=e['target_unit']
            events.append(dict(record=i,column=u,raw=x[u],value=y[u],status='unit_label',lines=location[u]['lines'],origin=location[u],source_file=location[u]['file'],
                               unit_record=e['unit_record'],source=p['units'],source_ref=e['source_ref']))
        delta.extend(dict(record=i,column=t,before=x[t],after=y[t]) for t in (v,u,c['key']) if x[t]!=y[t])
        clean.append(y)
    reviews=[];actions={}
    def same(i,j):
        # A converted comparison is valid only for two eligible points with matching evidence.
        if equivalence:
            a,b=values[i],values[j]
            if (a['status']!='ok' or b['status']!='ok' or a['target_unit']!=b['target_unit']
                    or a['marks']!=b['marks'] or a['value']=='' or b['value']==''
                    or Decimal(a['value'])!=Decimal(b['value'])):return False
        if values[i]['key']!=values[j]['key']:return False
        return all(raw[i-2][name]==raw[j-2][name] for name in exact_fields) and not any(
            origins[n-2][v]['kind'] in ('formula','excel_error') for n in (i,j))
    for key,ids in groups.items():
        kind='missing' if not all(z.strip() for z in key) else 'unique' if len(ids)==1 else (
            'exact' if all(same(j,ids[0]) for j in ids[1:]) else 'conflict')
        if kind!='unique':
            reviews.append(dict(key=key,kind=kind,records=ids,refs=[values[j]['source_ref'] for j in ids],
                                comparison='converted' if equivalence else 'normalized_key' if normalize_id else 'raw',
                                original_keys=[raw[j-2][c['key']] for j in ids],
                                differences=[name for name in compare if len({raw[j-2][name] for j in ids})>1],
                                retained=ids[0] if kind=='exact' else None))
        for j in ids:
            action='review' if kind in ('missing','conflict') else 'copy' if j!=ids[0] else (
                'use' if values[j]['status']=='ok' else 'hold')
            values[j].update(key_kind=kind,action=action,copy_of=ids[0] if action=='copy' else None)
            actions[j]=action
    usable=[row for i,row in enumerate(clean,2) if actions[i]=='use']
    status=Counter(e['status'] for e in values.values())
    main=dict(rows=len(raw),valid=status['ok'],usable=len(usable),status=dict(status),changed=len(delta),
              unknown_units=sum(e['unknown_unit'] for e in values.values()),notes=sum(bool(e['marks']) for e in values.values()),
              review_groups=len(reviews),artifacts=['clean.csv','usable.csv','cells.jsonl','qc.json','report.md','provenance.json',
                                                   'transcribed.json','origins.jsonl','changes.json'])
    qc=dict(main,keys=reviews,actions=actions,by_metric=per,compared=compare,ignored=ignored,
            action_counts=Counter(actions.values()),key_counts=Counter(r['kind'] for r in reviews),
            usable_records=[j for j,a in actions.items() if a=='use'],changed_rows=len({a['record'] for a in delta}))
    stats={}
    for metric,freq in per.items():
        active=local[metric] if local else p
        labels=set(active['sentinels'].values())|set(active['_numeric'].values())
        count=sum(freq.values())
        stats[metric]=dict(rows=count,valid=freq['ok'],unavailable=count-freq['ok'],
                           unavailable_rate=(count-freq['ok'])/count,usable=0,qualified=freq['qualified'],
                           unit_issues=0,original_units=Counter(),blank=freq['empty'],formula_review=freq['formula_review'],
                           coded={s:freq[s] for s in sorted(labels) if freq[s]},
                           coded_rate=sum(freq[s] for s in labels)/count,target=scales[metric][0] if metric in scales else None)
    for e in values.values():
        data=stats[e['metric']]
        data['usable']+=int(e['action']=='use')
        data['unit_issues']+=int(e['unknown_unit'])
        data['original_units'][e['unit_raw']]+=1
    if sum(x['usable'] for x in stats.values())!=len(usable):
        raise ValueError('usable count differs')
    qc['profile']=stats
    qc['key_equivalence']={'use_normalized_for_copies':normalize_id,'operations':p['key_ops'],
                           'literal_columns':exact_fields,'key_column':c['key'],'reading_equality':equivalence,
                           'write_key':p.get('write_key',False)}
    qc['validation']={'ordered_sources':bool(p.get('source_tables')),
                      'checked_projection':bool(p.get('source_tables')) and p['data'] not in {s['file'] for s in p['source_tables']},
                      'numeric_sentinels':p.get('numeric_sentinels',{}),'text_sentinels':codes}
    if local:qc['validation']['by_metric']=p['by_metric']
    csvout(out/'clean.csv',header,clean);csvout(out/'usable.csv',header,usable)
    (out/'cells.jsonl').write_text(''.join(json.dumps(e,ensure_ascii=False)+'\n' for e in events))
    save(out/'changes.json',delta)
    membership = disposition(out, c)
    if set(membership) != set(stats) or any(
            f[name] != stats[m][name] for m, f in membership.items() for name in ('rows','valid','usable')):
        raise ValueError('profile does not match actual row membership')
    qc['disposition'] = membership
    save(out/'qc.json',qc)
    # Reconstruct all original cells from the persisted change ledger.
    back=read(out/'clean.csv')[1]
    for t in json.loads((out/'changes.json').read_text()):
        row=back[t['record']-2]
        if row[t['column']]!=t['after']:raise ValueError('ledger mismatch')
        row[t['column']]=t['before']
    if back!=raw or back!=json.loads((out/'transcribed.json').read_text()):raise ValueError('irreversible change')
    if len(set(tuple(values[i]['key']) for i in qc['usable_records']))!=len(usable):
        raise ValueError('duplicate usable keys')
    if sum(qc['action_counts'].values())!=len(raw):raise ValueError('unreconciled actions')
    for y,e in zip(clean,values.values()):
        if e['action']=='use' and (y[u]!=e['target_unit'] or not y[v] or e['status']!='ok'):
            raise ValueError('check target unit and usable values')
    if usable and read(out/'usable.csv')[1]!=[backrow for backrow,e in zip(clean,values.values()) if e['action']=='use']:
        raise ValueError('usable evidence does not reconcile')
    # Read the saved origin map back against the reconstructed transcription.
    seen=set()
    with (out/'origins.jsonl').open(encoding='utf8') as f:
        for line in f:
            loc=json.loads(line)
            i,col=loc['record']-2,loc['column']
            if (i,col) in seen or loc['projected']!=back[i][col] or loc['address']!=origins[i][col]['address']:
                raise ValueError('source link mismatch')
            seen.add((i,col))
    if len(seen)!=len(header)*len(raw):raise ValueError('incomplete source map')
    def cell(text):
        return ''.join(c if c.isalnum() or c in ' .-' else f'&#{ord(c)};' for c in text)
    lines=['# 汇总表复核','',f"输入 {len(raw)} 行，有效 {status['ok']} 格，可用 {len(usable)} 行，变动 {len(delta)} 格。",
           f"有脚注或未识别标记 {main['notes']} 格，未识别单位 {main['unknown_units']} 格。两项可能与其他问题重合。",
           '有效按数值判定。可用另排除缺键、冲突及完全重复的后续记录。','','|状态|格数|','|---|---:|']
    lines+=[f'|{cell(k)}|{n}|' for k,n in sorted(status.items())]
    lines+=['','[全表](clean.csv) · [可用表](usable.csv) · [逐格证据](cells.jsonl) · [按指标和键复核](qc.json) · [变化](changes.json)',
            '逐格证据含原表位置、物理行、脚注、限定方向与换算后的界值。字典和注释记录号从表头为 1 起算。']
    lines+=['','|指标|行|有效|非有效占比|可用|限定值|单位待核|','|---|---:|---:|---:|---:|---:|---:|']
    for metric,r in stats.items():
        name=cell(metric) if metric.strip() else '（未标明）'
        lines.append(f"|{name}|{r['rows']}|{r['valid']}|{r['unavailable_rate']:.2%}|{r['usable']}|{r['qualified']}|{r['unit_issues']}|")
    lines+=['','非有效占比按指标内未得到合格点值的行数除以总行数，包含限定值和需核实记录。单位待核可与其他状态重合。','']
    lines+=['## 有效读数的去向','',
            '|指标|有效|保留|复本排除|同键冲突|缺键|目标单位下保留的零值|',
            '|---|---:|---:|---:|---:|---:|---:|']
    for m, f in membership.items():
        name=cell(m) if m.strip() else '（未标明）'
        lines.append('|'+name+'|'+'|'.join(str(f[k]) for k in ('valid','usable','repeat','conflict','missing','retained_zero'))+'|')
    lines+=['','有效读数分为保留、复本排除、同键冲突和缺键四类。冲突按行计数。零值按换算后的目标单位统计，已计入保留项。原始读数另见逐格证据。']
    lines+=['','|指标|原生空白|字典码|字典码占比|公式待核|','|---|---:|---:|---:|---:|']
    for metric,r in stats.items():
        name=cell(metric) if metric.strip() else '（未标明）'
        lines.append(f"|{name}|{r['blank']}|{sum(r['coded'].values())}|{r['coded_rate']:.2%}|{r['formula_review']}|")
    lines+=['','字典码占比按该指标的所有转录行计算。空白不计入字典码。字典码按含义分别列在 qc.json 的 coded 项，不能据此认定均为未检测。','']
    if local:
        lines+=['仅对 '+cell(v)+' 列按原指标判码。先处理注记，换算前比对原值。通用码见 plan.json，逐格匹配见 cells.jsonl。','',
                '|指标|来源|局部文本码|局部十进制码|命中含义及格数（含通用码）|','|---|---|---|---|---|']
        def show(mapping):return cell(json.dumps(mapping,ensure_ascii=False,sort_keys=True))
        for m,r in stats.items():
            rule=p['by_metric'][m][v]
            lines.append('|'+ '|'.join([cell(m),cell(rule['source']),show(rule.get('sentinels',{})),
                          show(rule.get('numeric_sentinels',{})),show(r['coded'])])+'|')
        lines+=['','无数值界限的字典码只报告字典含义，不推算阈值。','']
    lines+=['[原始转录](transcribed.json) · [逐格原始坐标](origins.jsonl)',
            '物理行与工作表坐标见原始坐标表。record 以转录表表头为 1。公式或错误单元格仅留证，缓存不作为测量。',
            ('复本编号按 '+cell(json.dumps(p['key_ops']))+' 规范化判同。' if normalize_id else '编号仅在分组时规范化，复本判同仍核原文。'),
            ('读数仅在有效、注记一致且同目标单位的十进制值完全相等时可判同。工单依据 '+cell(equivalence['quote']) if equivalence else '读数及原单位按原文判同。'),
            '逐字判同字段 '+cell(json.dumps(exact_fields,ensure_ascii=False))+'，授权忽略 '+cell(json.dumps(ignored,ensure_ascii=False))+'。',
            '行去向 '+'，'.join(f'{a} {qc["action_counts"][a]}' for a in ('use','copy','review','hold'))+'。','']
    for r in reviews:
        lines.append(f"- {r['kind']} 记录 {r['records']}"+(f"，首条 {r['retained']}" if r['retained'] else '，待核'))
    limits=['仅核对汇总转录值，不补缺或推算个体。限定值不作为点估计。冲突键须回原表确认。']
    (out/'report.md').write_text('\n'.join(lines+['',*limits])+'\n')
    exc=[dict(record=j,reason=e['status'],action=e['action'],unit_unknown=e['unknown_unit'],marks=e['marks'],
              key=e['key'],source_ref=e['source_ref'],column=e['column'],key_kind=e['key_kind'],copy_of=e['copy_of'],
              address=e['origin']['address'],file=e['source_file'],sheet=e['origin']['sheet']) for j,e in values.items()
         if e['action']!='use' or e['marks']]
    return main,limits,exc,[dict(path='changes.json',count=len(delta))],'complete',{}

def analyse(src,out,p):
    # A rejected input plan may leave only source evidence. Never present it as a usable table.
    from zipfile import BadZipFile
    from xml.etree.ElementTree import ParseError
    import csv
    try:
        return clean_table(src,out,p)
    except (ValueError,InvalidOperation,KeyError,BadZipFile,ParseError,csv.Error) as exc:
        if any((out/name).exists() for name in ('usable.csv','clean.csv','qc.json')):
            raise
        reason=str(exc) or 'review decimal notation, conversion factors and limits'
        repair='核对来源、表头、编号与字典授权，修正工作计划，在新目录重跑。'
        issue=dict(error=type(exc).__name__,reason=reason,recovery=repair)
        save(out/'failure.json',dict(status='partial',**issue))
        (out/'report.md').write_text('# 清洗暂停\n\n未生成可用表。详见 [失败记录](failure.json)。'+repair+'\n',encoding='utf8')
        return dict(usable=None,artifacts=['failure.json','report.md'],reason=reason),[repair],[issue],[],'partial',{}

if __name__=='__main__':run(analyse)
