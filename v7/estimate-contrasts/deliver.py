"""Run an explicitly directed family of comparisons from a table or SQLite query."""
from collections import Counter,defaultdict
from importlib.metadata import version
from pathlib import Path
from fractions import Fraction
import math,statistics,warnings
import numpy as np
from scipy import stats
from packet import run,resolve,save
from identity import order
from forest import render
from source import load, missing_test
from contrast import real,contrast,holm,describe

def describe_sample(x):
    if len(x)>1:return describe(x)
    return dict(n=len(x),mean=x[0] if x else None,sd=None,min=x[0] if x else None,max=x[0] if x else None,
                q1_median_q3=x*3 if x else [None]*3)

def center(x):
    if not x:return []
    ref=sorted(x)[len(x)//2]
    z=[v-ref for v in x]
    if not all(map(math.isfinite,z)):
        raise ValueError("rescale before diagnostics")
    return z

def inspect_sample(x, precision=0., fence_values=None):
    d=dict(n=len(x),normality_p=None,outliers=[],leave_one_out_mean=None)
    if len(x)>1:
        exact=[Fraction(v) for v in x]
        total=sum(exact)
        means=[float((total-v)/(len(x)-1)) for v in exact]
        d['leave_one_out_mean']=[min(means),max(means)]
    # A tiny floating-point spread after subtraction cannot support a
    # distributional diagnosis. Keep the observations and deletion range.
    if len(x)>1 and statistics.stdev(x)<=4*precision:
        d['resolution_limited']=True
        return d
    if len(x)>=4:
        # Exact linear interpolation on the round-trip decimal spellings.
        raw=[Fraction(str(v)) for v in x] if fence_values is None else fence_values
        ordered=sorted(raw)
        def quartile(q):
            i,f=divmod((len(raw)-1)*q,4)
            return ((4-f)*ordered[i]+f*ordered[i+1])/4
        low,high=quartile(1),quartile(3)
        fence=3*(high-low)/2
        d['outliers']=[i+1 for i,v in enumerate(raw) if v<low-fence or v>high+fence]
    x=center(x)
    if 3<=len(x)<=5000 and min(x)<max(x):
        p=float(stats.shapiro(x).pvalue)
        if math.isfinite(p):d['normality_p']=p
    return d

def diagnostics(x,y,paired):
    if paired:
        precision=max((math.ulp(v) for v in x+y), default=0.)
        exact=[Fraction(str(a))-Fraction(str(b)) for a,b in zip(x,y)]
        return dict(differences=inspect_sample([a-b for a,b in zip(x,y)],precision,exact),
                    variance='paired differences')
    z=dict(left=inspect_sample(x),right=inspect_sample(y),levene_p=None)
    if min(len(x),len(y))>=2:
        with warnings.catch_warnings():
            warnings.simplefilter('ignore',RuntimeWarning)
            v=float(stats.levene(center(x),center(y),center='median').pvalue)
            if math.isfinite(v):z['levene_p']=v
    return z

def fmt(v):
    if v is None:return '—'
    return format(v,'.10g')

def cell(value):
    """Keep literal group names in a single Markdown table cell."""
    text=str(value)
    # Numeric references survive pipe splits and inline Markdown syntax.
    special=set('|&<>*_~[]()!'+chr(92)+chr(96))
    return ''.join('&#'+str(ord(c))+';' if c in special or c.isspace() and
                   (i==0 or i==len(text)-1 or c!=' ') else c
                   for i,c in enumerate(text))

def prose(value):
    # A name can start a list/heading or contain HTML, emphasis or a link.
    text=str(value)
    if text.startswith(('#','+ ','- ','=','---',':','|')) or any(c in text for c in '<>*_~[]'+chr(92)+chr(96)+chr(10)+chr(13)) or '&' in text:
        return ''.join('&#'+str(ord(c))+';' if c in '#+=-:.' else cell(c) if c!=' ' else c for c in text)
    return text

def reading(row,p,display=False):
    est=row['estimate'];a,b=row['left'],row['right'];unit=p['unit']
    if display:a,b,unit=map(prose,(a,b,unit))
    start=f"{a} 减 {b}，样本数 {est['A']['n']} 和 {est['B']['n']}。"
    if 'effect' in est:start+=f"估计差 {fmt(est['effect'])} {unit}。"
    if est.get('ci') is not None:
        lo,hi=est['ci']
        start+=f"双侧 {100*(1-p['alpha']):g}% 边际均差区间 [{fmt(lo)}, {fmt(hi)}] {unit}。"
    elif min(est['A']['n'],est['B']['n'])<2:
        start+='至少一侧有效观测不足两个，暂停推断。'
    else:start+='方差为零或低于浮点分辨能力，暂停推断。'
    if row['reject_holm'] is None:start+='预定族不完整，不作校正决策。'
    elif row['reject_holm']:start+='Holm 校正后有均值差异的统计证据。'
    else:start+='Holm 校正后证据不足，不能据此判定等效。'
    if min(est['A']['n'],est['B']['n'])<5:start+='极小样本，分布判断不稳定。'
    return start

def analyse(src,out,p):
    s=p['source'];keys=p['keys'];alpha=p['alpha'];paired=p['design']=='paired'
    if 'wide' in p:
        p=dict(p,group=p.get('group','__condition__'),value=p.get('value','__reading__'))
    def versions():return {k:version(k) for k in ['numpy','scipy']}
    plot=p.get('plot','forest.svg')
    if not resolve(src,p['dictionary']).read_text(encoding='utf-8-sig').strip():raise ValueError('empty dictionary')
    if (not isinstance(keys,list) or not keys or not 0<alpha<1 or p['design'] not in ('paired','independent')
        or len(set(keys+[p['group'],p['value']]))!=len(keys)+2 or not p['unit'].strip()
        or not p['comparisons'] or not isinstance(p['missing'],list)):
        raise ValueError('unresolved design, units or columns')
    for key in ('invalid_policy','missing_policy'):
        if p.get(key,'exclude') not in ('exclude','stop'):
            raise ValueError('invalid or missing policy must be exclude or stop')
    is_missing=missing_test(p['missing'])
    if not isinstance(p['comparisons'],list) or any(
            not isinstance(pair,list) or len(pair)!=2 or
            any(type(g) not in (str,int) or not str(g).strip() for g in pair)
            for pair in p['comparisons']):
        raise ValueError('require ordered pairs of group labels')
    data,source=load(resolve(src,s['file']),s.get('sql'),s.get('params',[]),s.get('delimiter',','))
    if not data:raise ValueError('empty table')
    if s.get('sql') and not s.get('locator'):raise ValueError('require stable SQL locator')
    if s.get('locator') in [*keys,p['group'],p['value'],*(p.get('wide') or {}).values()]:
        raise ValueError("source locator must be distinct from analysis columns")
    audit=None
    if 'sampling' in p:
        from units import combine
        obs,alerts,changes,audit=combine(data,p)
    else:
        obs,alerts,changes=order(data,p)
        if not alerts and 'stop' in (p.get('missing_policy'),p.get('invalid_policy')):
            for loc,key,g,raw,original,column in obs:
                value=raw.strip() if isinstance(raw,str) else raw
                if is_missing(value):fault='missing'
                else:
                    try:real(value)
                    except ValueError:fault='invalid'
                    else:continue
                if p.get(fault+'_policy')=='stop':
                    alerts.append(dict(key=original,records=[loc],column=column,
                                       reason=fault+' reading requires review'))
    if audit:save(out/'units.json',audit)
    def note(summary,lines):
        if not audit:return
        summary.update(sampling={k:v for k,v in audit.items() if k!='units'})
        summary['files'].append('units.json')
        lines.extend(['',f"来自 {prose(s['file'])} 的 {audit['raw_count']} 行含 {audit['missing_rows']} 行缺测，覆盖 {audit['unique']} 个独立编号。"])
        if audit.get('invalid_readings'):
            lines.append(f"按字典隔离 {len(audit['invalid_readings'])} 条非法读数，详见单位对照。")
        if not alerts:
            lines.append({'single':'每个编号只允许一条记录。','same_export':'同组导出复本全部核对后，仅保留来源序号最小的记录。','technical_mean':'技术读数按编号排除缺测和非法值再求算术平均。各独立单位权重相等。'}[audit['rule']])
            for g in sorted({v['group'] for v in audit['units']}):
                part=[v for v in audit['units'] if v['group']==g]
                lines.append(f"{prose(g)} 组共 {len(part)} 个独立单位，有效 {sum(t['value'] is not None for t in part)}。")
        lines.append('[独立单位与原行对照](units.json)')
    if alerts:
        todo="需核验分析单位、编号空格、分组与重复授权。请核对下列来源位置和原始数据，确认后重跑。"
        if any('reading requires review' in a['reason'] for a in alerts):
            todo="当前规则不允许排除这些读数。请按字典核实原值和处置权限，确认后重跑。"
        lines=[f"# {prose(p['metric'])} · 暂停推断",todo,""]
        for alert in alerts:
            lines.append(f"- 键 {prose(alert['key'])}，记录 {prose(alert['records'])}，{alert['reason']}。")
            if 'column' in alert:lines.append(f"  涉及字段 {prose(alert['column'])}。")
            if 'origin' in alert:lines.append(f"  涉及 {prose(s['file'])} 来源序号 {alert['origin']}。")
        summary=dict(metric=p['metric'],unit=p['unit'],alpha=alpha,design=p['design'],source=source,rows=[],
                     planned=p['comparisons'],flow=dict(total=len(data),usable=None),conflicts=alerts,
                     files=['trace.json','analysis.json','report.md','provenance.json'])
        note(summary,lines)
        lines+=['','[原始记录](trace.json) · [核查明细](analysis.json)']
        (out/'report.md').write_text(chr(10).join(lines)+chr(10))
        save(out/'analysis.json',summary);save(out/'trace.json',data)
        return summary,[todo],alerts,changes+[dict(action='withhold',path='trace.json')],'partial',versions()
    all_keys=set();groups=defaultdict(dict);trace=[];exceptions=[]
    if audit:exceptions.extend(audit.get('invalid_readings',[]))
    ledger={tuple(x['key']):x for x in audit['units']} if audit else {}
    for locator,key,g,raw,original,column in obs:
        all_keys.add(key)
        t=raw.strip() if isinstance(raw,str) else raw
        reason='ok';x=None
        if (t is None if audit else is_missing(t)):reason='missing'
        else:
            try:x=real(t)
            except ValueError:reason='invalid'
        item=dict(record=locator,key=key,group=g,raw=raw,value=x,reason=reason,source_key=original,column=column)
        if audit:
            orig=ledger[key]['records']
            used=[v for v in orig if v['action']=='include']
            if (x is None)!= (not used):raise ValueError('unit membership mismatch')
            if used and used[0]['row']!=locator:raise ValueError('unverified source anchor')
            item.update(record=used[0]['row'] if used else None,
                        source_key=[used[0]['raw_row'][k] for k in keys] if used else None,
                        origin=used[0]['source'] if used else None,
                        raw=used[0]['raw'] if used else None,
                        aggregation=audit['rule'],unit_value=x,
                        contributing_rows=[v['row'] for v in used],
                        contributing_origins=[v['source'] for v in used],
                        raw_readings=[v['raw'] for v in used],
                        excluded_rows=[v['row'] for v in orig if v['action']!='include'],
                        unit_ledger='units.json')
            bad=[v for v in orig if v['action']=='exclude invalid']
            if bad:
                item['invalid_rows']=[v['row'] for v in bad]
                if not used:
                    reason='invalid'
                    item.update(reason=reason,record=bad[0]['row'],raw=bad[0]['raw'],
                                origin=bad[0]['source'],anchor='invalid reading, no contribution')
        trace.append(item)
        if x is not None:groups[g][key]=x
        elif not (audit and reason=='invalid'):
            issue=dict(record=locator,reason=reason,key=key,column=column,group=g)
            exceptions.append(issue);changes.append(dict(action='exclude reading',**issue))
    if len({tuple(map(type,k)) for k in all_keys})>1:raise ValueError('key types differ')
    group_types={type(g) for pair in p['comparisons'] for g in pair}
    if len(group_types | {type(row['group']) for row in trace})!=1:
        raise ValueError('check label types against the data dictionary')
    counts=Counter(x['reason'] for x in trace)
    flow=dict(total=len(trace),valid=counts['ok'],invalid=counts['invalid'],missing=counts['missing'])
    by_group=[]
    for g in sorted({x['group'] for x in trace}|{k for c in p['comparisons'] for k in c}):
        c=Counter(x['reason'] for x in trace if x['group']==g)
        by_group.append(dict(group=g,missing=c['missing'],invalid=c['invalid'],valid=c['ok'],
                             description=describe_sample(list(groups[g].values()))))
    rows=[];planned=set()
    for a,b in p['comparisons']:
        pair=frozenset([a,b])
        if len(pair)!=2 or pair in planned:raise ValueError('duplicate or reversed plan')
        planned.add(pair)
        aa,bb=groups[a],groups[b]
        ka,kb=sorted(aa),sorted(bb)
        if paired:
            ka=kb=sorted(aa.keys()&bb.keys())
            for k in sorted(aa.keys()^bb.keys()):
                exceptions.append(dict(comparison=[a,b],key=k,reason='unpaired valid value',side=a if k in aa else b))
        x,y=[aa[k] for k in ka],[bb[k] for k in kb]
        diag=diagnostics(x,y,paired)
        if min(len(x),len(y))<2:
            est=dict(A=describe_sample(x),B=describe_sample(y),p=None,ci=None,standardized=None,warning='fewer than two usable units')
        else:est=contrast(x,y,paired,alpha)
        if est['p'] is None:exceptions.append(dict(comparison=[a,b],reason=est['warning']))
        rows.append(dict(left=a,right=b,estimate=est,diagnostics=diag,pairs=ka if paired else [],
                         left_keys=ka,right_keys=kb,p_holm=None,reject_holm=None))
    complete=all(row['estimate']['p'] is not None for row in rows)
    if complete:
        for row,q in zip(rows,holm([r['estimate']['p'] for r in rows])):
            row.update(p_holm=q,reject_holm=q<=alpha)
    for row in rows:row['interpretation']=reading(row,p)
    summary=dict(metric=p['metric'],unit=p['unit'],alpha=alpha,design=p['design'],flow=flow,rows=rows,
                 intervals='marginal two-sided',correction='Holm',source=source,
                 files=['trace.json','analysis.json','report.md','provenance.json'])
    summary.update(groups=by_group,source_records=len(data),key_edits=changes)
    if paired:
        for row in rows:
            pool={r['key'] for r in trace if r['group'] in (row['left'],row['right'])}
            row.update(eligible=len(pool),lost_pairs=len(pool)-len(row['pairs']))
    figure=render(out,summary,plot);summary['files'].append(figure)
    save(out/'trace.json',trace)
    method='完整配对差值 t 检验' if paired else '独立样本 Welch t 检验'
    limits=['按给定方案假定试件独立。小样本与尾部极端值可能影响均差，诊断不用于临时换检验或删点。',
            '普通边际区间不保证同时覆盖。未给实际意义界值，统计证据不能证明实际重要性、因果或等效。']
    lines=[f"# {prose(p['metric'])} ({prose(p['unit'])})",method+f"，双侧 α={alpha}，预定比较 {len(rows)} 项。",
           f"来源 {len(data)} 行，核查 {len(trace)} 个读数，有效 {flow['valid']}，缺测 {flow['missing']}，非法 {flow['invalid']}。有效行还须按设计配对或分组。",
           '|左|右|效应|原 p|Holm p|','|---|---|---|---|---|']
    if audit:
        lines[2]=(f"来源 {len(data)} 行，原始缺测 {audit['missing_rows']} 行。按字典核成 {len(trace)} 个独立单位，"
                  f"有效 {flow['valid']}，全缺 {flow['missing']}。")
        if flow['invalid']:lines[2]+=f" 无有效读数且含非法记录 {flow['invalid']} 个。"
    for row in rows:
        e=row['estimate'];lines.append('|'+ '|'.join([cell(row['left']),cell(row['right']),fmt(e.get('effect')),fmt(e['p']),fmt(row['p_holm'])])+'|')
    note(summary,lines)
    save(out/'analysis.json',summary)
    lines+=['',f'[均差图与边际区间]({figure})','',
            '## 分组读数','按唯一键核算。配对推断另取完整对。','',
            '|组|有效|缺失|非法|均值|SD|最小|Q1|中位数|Q3|最大|','|---|---|---|---|---|---|---|---|---|---|---|']
    for g in by_group:
        v=g['description']
        cells=[g['valid'],g['missing'],g['invalid'],v['mean'],v['sd'],v['min'],*v['q1_median_q3'],v['max']]
        lines.append('|'+cell(g['group'])+'|'+'|'.join(map(fmt,cells))+'|')
    lines+=['','## 估计和检查','']
    for i,row in enumerate(rows,1):
        e=row['estimate'];d=row['diagnostics']
        lines+=[f"### 比较 {i}",reading(row,p,display=True),
                f"两侧均值 {fmt(e['A']['mean'])}、{fmt(e['B']['mean'])}，样本 SD {fmt(e['A']['sd'])}、{fmt(e['B']['sd'])}。",
                f"SE {fmt(e.get('se'))}，df {fmt(e.get('df'))}，t {fmt(e.get('t'))}。标准化差 {fmt(e.get('standardized'))}，分母为"+('配对差的样本 SD。' if paired else '两组样本方差等权平均的平方根。')]
        for k in ('left','right','differences'):
            if k not in d:continue
            z=d[k]
            sample={'left':'左组','right':'右组','differences':'配对差'}[k]
            if z.get('resolution_limited'):
                lines.append(sample+'没有可分辨的变异，跳过正态性和离群诊断。')
            else:
                lines.append(f"{sample}的 Shapiro–Wilk p 为 {fmt(z['normality_p'])}。" if z['normality_p'] is not None
                             else sample+'不满足本流程正态性检查条件。')
                if z['n']>=4:lines.append(f"四分位距规则标记 {len(z['outliers'])} 个值，保留原观察。")
            if z['leave_one_out_mean'] is not None:
                lo,hi=z['leave_one_out_mean']
                lines.append(f"{sample}逐一删除后的均值范围 [{fmt(lo)}, {fmt(hi)}] {prose(p['unit'])}。")
        if paired:
            lines.append(f"候选试件 {row['eligible']}，完整对 {len(row['pairs'])}，损失 {row['lost_pairs']} 对。")
        elif e['p'] is None:lines.append("本项暂停 Welch 推断。未以方差诊断取代样本或精度要求。")
        else:lines.append(f"中位数中心 Levene p 为 {fmt(d['levene_p'])}。保留预定 Welch 估计。")
        for note in e.get('cautions',[]):
            if note.startswith('tiny sample'):continue
            if note.startswith('SD ratio'):note='两组样本标准差相差超过两倍，保留预定 Welch 估计。'
            if note.startswith('constant group'):note='有组内观测恒定，需复核测量分辨率。'
            lines.append(note)
        lines.append('')
    lines+=['破折号表示不可估计或不适用。原值、有效键顺序、逐一删除均值范围与异常索引见附件。',
            '[完整结果](analysis.json) · [记录号与键](trace.json) · [版本](provenance.json)',*limits]
    (out/'report.md').write_text('\n'.join(lines)+'\n')
    return summary,limits,exceptions,changes+[dict(path='trace.json',flow=flow)],'complete' if complete else 'partial',{k:version(k) for k in ['numpy','scipy']}

if __name__=='__main__':run(analyse)
