"""Run an explicitly directed family of comparisons from a table or SQLite query."""
from collections import Counter,defaultdict
from importlib.metadata import version
from pathlib import Path
from fractions import Fraction
import math,statistics,warnings
import numpy as np
from scipy import stats
from packet import run,resolve,save
from source import load, missing_test
from contrast import real,contrast,holm,describe

def describe_sample(x):
    if len(x)>1:return describe(x)
    return dict(n=len(x),mean=x[0] if x else None,sd=None)

def center(x):
    if not x:return []
    ref=sorted(x)[len(x)//2]
    z=[v-ref for v in x]
    if not all(map(math.isfinite,z)):
        raise ValueError("rescale before diagnostics")
    return z

def inspect_sample(x, precision=0.):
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
        raw=[Fraction(str(v)) for v in x]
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
        return dict(differences=inspect_sample([a-b for a,b in zip(x,y)],precision),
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

def reading(row,p):
    est=row['estimate'];a,b=row['left'],row['right'];unit=p['unit']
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
    if not resolve(src,p['dictionary']).read_text(encoding='utf-8-sig').strip():raise ValueError('empty dictionary')
    if (not isinstance(keys,list) or not keys or not 0<alpha<1 or p['design'] not in ('paired','independent')
        or len(set(keys+[p['group'],p['value']]))!=len(keys)+2 or not p['unit'].strip()
        or not p['comparisons'] or not isinstance(p['missing'],list)):
        raise ValueError('unresolved design, units or columns')
    is_missing=missing_test(p['missing'])
    if not isinstance(p['comparisons'],list) or any(
            not isinstance(pair,list) or len(pair)!=2 or
            any(type(g) not in (str,int) or not str(g).strip() for g in pair)
            for pair in p['comparisons']):
        raise ValueError('require ordered pairs of group labels')
    data,source=load(resolve(src,s['file']),s.get('sql'),s.get('params',[]),s.get('delimiter',','))
    if not data:raise ValueError('empty table')
    if s.get('sql') and not s.get('locator'):raise ValueError('require stable SQL locator')
    seen=set();all_keys=set();groups=defaultdict(dict);trace=[];exceptions=[];locs=set()
    for j,r in enumerate(data,2):
        key=tuple(r[k] for k in keys);g=r[p['group']]
        locator=r[s['locator']] if 'locator' in s else j
        if (type(locator) not in (int,str) or not str(locator).strip() or locator in locs or
            any(type(k) not in (str,int) or not str(k).strip() for k in (*key,g))
            or (g,key) in seen or (not paired and key in all_keys)):
            raise ValueError('ambiguous key or source record')
        locs.add(locator);seen.add((g,key));all_keys.add(key)
        raw=r[p['value']];t=raw.strip() if isinstance(raw,str) else raw
        reason='ok';x=None
        if is_missing(t):reason='missing'
        else:
            try:x=real(t)
            except ValueError:reason='invalid'
        item=dict(record=locator,key=key,group=g,raw=raw,value=x,reason=reason)
        trace.append(item)
        if x is not None:groups[g][key]=x
        else:exceptions.append(dict(record=locator,reason=reason))
    if len({tuple(map(type,k)) for k in all_keys})>1:raise ValueError('key types differ')
    group_types={type(g) for pair in p['comparisons'] for g in pair}
    if len(group_types | {type(row['group']) for row in trace})!=1:
        raise ValueError('check label types against the data dictionary')
    counts=Counter(x['reason'] for x in trace)
    flow=dict(total=len(trace),valid=counts['ok'],invalid=counts['invalid'],missing=counts['missing'])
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
    save(out/'analysis.json',summary);save(out/'trace.json',trace)
    method='完整配对差值 t 检验' if paired else '独立样本 Welch t 检验'
    limits=['按给定方案假定试件独立。小样本与尾部极端值可能影响均差，诊断不用于临时换检验或删点。',
            '普通边际区间不保证同时覆盖。未给实际意义界值，统计证据不能证明实际重要性、因果或等效。']
    lines=[f"# {p['metric']} ({p['unit']})",method+f"，双侧 α={alpha}，预定比较 {len(rows)} 项。",
           f"输入 {len(trace)} 行，有效 {flow['valid']}，缺测 {flow['missing']}，非法 {flow['invalid']}。有效行还须按设计配对或分组。",
           '|左|右|效应|原 p|Holm p|','|---|---|---|---|---|']
    for row in rows:
        e=row['estimate'];lines.append('|'+ '|'.join([str(row['left']),str(row['right']),fmt(e.get('effect')),fmt(e['p']),fmt(row['p_holm'])])+'|')
    lines+=['','## 估计和检查','']
    for i,row in enumerate(rows,1):
        e=row['estimate'];d=row['diagnostics']
        lines+=[f"### 比较 {i}",row['interpretation'],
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
                lines.append(f"{sample}逐一删除后的均值范围 [{fmt(lo)}, {fmt(hi)}] {p['unit']}。")
        if not paired:lines.append(f"中位数中心 Levene p 为 {fmt(d['levene_p'])}。保留预定 Welch 估计。")
        for note in e.get('cautions',[]):
            if note.startswith('tiny sample'):continue
            if note.startswith('SD ratio'):note='两组样本标准差相差超过两倍，保留预定 Welch 估计。'
            if note.startswith('constant group'):note='有组内观测恒定，需复核测量分辨率。'
            lines.append(note)
        lines.append('')
    lines+=['破折号表示不可估计或不适用。原值、有效键顺序、逐一删除均值范围与异常索引见附件。',
            '[完整结果](analysis.json) · [记录号与键](trace.json) · [版本](provenance.json)',*limits]
    (out/'report.md').write_text('\n'.join(lines)+'\n')
    return summary,limits,exceptions,[dict(path='trace.json',flow=flow)],'complete' if complete else 'partial',{k:version(k) for k in ['numpy','scipy']}

if __name__=='__main__':run(analyse)
