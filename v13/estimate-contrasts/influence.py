"""Conditional leave-one-unit-out diagnostics. Never select the retained sample by p."""
from fractions import Fraction as R
from inference import contrast, omnibus, root, small, interval, t_tail
from contract import require
from present import md, fmt

def moments(items):
    return len(items),sum(items,R()),sum((x*x for x in items),R())

def sample(totals,omit=None):
    n,total,sq=totals
    if omit is not None:
        n-=1
        total-=omit
        sq-=omit*omit
    m=total/n if n else None
    var=(sq-total*total/n)/(n-1) if n>1 else None
    return dict(n=n),m,var

def fit_pair(totals,x,alpha,threshold):
    # A one-sample t on differences. Reuse the ordinary two-sided interval.
    from inference import critical,location
    s,m,v=sample(totals,x)
    n=s['n']
    res=dict(n_left=n,n_right=n,effect=location(m) if n else None,p=None,ci=None)
    if not v:
        return dict(res,reason='完整对不足两对' if n<2 else '差值零方差')
    se=root(v/n)
    df=float(n-1)
    return dict(res|interval(m,critical(alpha,df)*se,threshold),p=t_tail(small(m)/se,df))

def sign(x):
    return None if x is None else int(x>0)-int(x<0)

def compute(plan,analysis,rows,trace):
    try:
        return calculate(plan,analysis,rows,trace)
    except ArithmeticError:
        # Do not report only the variants that happened to be representable.
        pair=plan['design']=='paired'
        n=sum(r["audit"]["status"]=="used" for r in rows)
        return dict(unit='pair' if pair else 'record',units=n//2 if pair else n,rows=n,
                    family_size=len(plan["comparisons"]),overall=None,omissions=[],contrasts=[],
                    reason='部分暂去样本超出可表示的数值范围，未发布这一组诊断。请按字典复核单位与精度')

def calculate(plan,analysis,rows,trace):
    paired=plan['design']=='paired'
    groups=plan['groups']; cc=plan['comparisons']
    alpha,threshold=plan['alpha'],plan.get('threshold')
    usable={r['index']:r for r in rows if r['audit']['status']=='used'}
    packs={g:[]for g in groups}
    units=[]
    if paired:
        a,b=cc[0]
        for p in trace['pairs']:
            if not p['complete']:continue
            refs={z['group']:z['record'] for z in p['sides']}
            diff=usable[refs[a]]['v']-usable[refs[b]]['v']
            units.append((p['index'],[refs[a],refs[b]],None,diff))
        differences=moments([v for _,_,_,v in units])
    else:
        for i,r in usable.items():
            g=r['group'];x=r['v']
            packs[g].append(x)
            units.append((i,[i],g,x))
    require(sorted(i for _,idx,_,_ in units for i in idx)==sorted(usable),'分析单位与纳入记录不一致')
    datum=dict(unit='pair' if paired else 'record',units=len(units),rows=len(usable),
               family_size=len(cc),overall=None,omissions=[],contrasts=[])
    if not units:
        return dict(datum,reason='没有可用于暂去诊断的完整分析单位')
    if len(units)*(len(cc)+len(groups))>60000:
        return dict(datum,reason='逐一复算超过本工具的工作量上限，未抽样或缩减比较族')
    mm={g:moments(x) for g,x in packs.items()}
    samples={g:sample(z)for g,z in mm.items()}
    original=analysis['contrasts']
    for ref,idx,g,x in units:
        one=dict(unit=ref,records=idx,group=g,tests=[],overall=None)
        tests=one['tests']
        if paired:
            tests.append(fit_pair(differences,x,alpha,threshold))
        else:
            alt=dict(samples)
            alt[g]=sample(mm[g],x)
            if analysis['omnibus'] is not None:one['overall']=omnibus(list(alt.values()))
            for (left,right),before in zip(cc,original,strict=True):
                alt_c=(contrast(left,right,alt,alpha,threshold=threshold)
                       if g in (left,right) else before)
                tests.append({k:alt_c[k] for k in ('n_left','n_right','effect','p','ci','reason','threshold_relation') if k in alt_c})
        one['complete_family']=all(t['p'] is not None for t in tests)
        for t in tests:
            t.update(p_holm=None,reject_holm=None)
            if t['p']==0:t['p_upper_bound']=1e-300
        if one['complete_family']:
            running=0.
            for j,t in enumerate(sorted(tests,key=lambda e:e['p'])):
                running=min(1.,max(running,(len(tests)-j)*t['p']))
                t.update(p_holm=running,reject_holm=running<=alpha)
        if one['overall'] and one['overall']['p']==0:one['overall']['p_upper_bound']=1e-300
        datum['omissions'].append(one)
    if analysis['omnibus']:
        start=analysis['omnibus']['p']
        ok=[(t['unit'],t['overall']['p'])for t in datum['omissions'] if t['overall']['p'] is not None]
        datum['overall']=dict(estimable=len(ok),original_estimable=start is not None,
          switches=[i for i,p in ok if start is not None and (p<=alpha)!=(start<=alpha)])
    for j,before in enumerate(original):
        ref=sign(before['effect'])
        flag=before['reject_holm']
        info=dict(index=j+1,original_direction=ref,original_reject=flag,
                  switch=[],indirect=[],reversed=[],zero_change=[],unknown=[],effect_missing=[],threshold_change=[])
        valid=[]
        for u in datum['omissions']:
            q=u['tests'][j];i=u['unit'];d=q['effect'];s=sign(d)
            if s is None:info['effect_missing'].append(i)
            else:
                valid.append((i,d))
                if ref is not None and ref!=s:
                    info['reversed' if ref*s<0 else 'zero_change'].append(i)
            if q['reject_holm'] is None or flag is None:
                info['unknown'].append(i)
            elif q['reject_holm']!=flag:
                info['switch'].append(i)
                if not paired and u['group'] not in cc[j]:info['indirect'].append(i)
            if before.get('threshold_relation') and q.get('threshold_relation') and before['threshold_relation']!=q['threshold_relation']:
                info['threshold_change'].append(i)
        for label,fn in [('min_effect',min),('max_effect',max)]:
            if not valid:info[label]=None;continue
            value=fn(d for _,d in valid)
            info[label]=dict(value=value,units=[i for i,d in valid if d==value])
        datum['contrasts'].append(info)
    return datum

def describe(analysis):
    data=analysis['influence'];paired=data['unit']=='pair'
    label='完整配对' if paired else '纳入记录'
    lines=['','## 单个分析单位对结论的影响','']
    if data.get('reason'):return '\n'.join(lines+[data['reason']+'。保留上面的全样本结果。',''])
    n=data['units']
    lines.extend([f'保留全样本主分析。依次暂去 {n} 个{label}中的一个，按原计划重算全部 {data["family_size"]} 项和 Holm 校正。'
                  '每次只改变一个单位。下列变化用来定位需要核对的来源，禁止据此筛选记录或更换检验。','',
                  '“反向”只计正负互换，另列进出零的次数。原检验族或暂去后的族不完整时，判断记为不可比。'
                  '未换向或判断相同不能证明无偏、稳健或等效。均差范围只列可算的点估计，不是置信区间。','',
                  f'|原对比序号|均差范围（{md(analysis["unit"])}）|均差缺失|反向|进出零|Holm 判断改变|其中仅受其他组影响|判断不可比|',
                  '|---|---|---:|---:|---:|---:|---:|---:|'])
    tips=[]
    for s in data['contrasts']:
        lo,hi=s['min_effect'],s['max_effect']
        extent='无法估计' if not lo else f"{fmt(lo['value'],9)} 至 {fmt(hi['value'],9)}"
        if lo and lo['value']!=hi['value'] and fmt(lo['value'],9)==fmt(hi['value'],9):
            extent=f"{lo['value']} 至 {hi['value']}"
        counts=[str(len(s[t]))for t in ['effect_missing','reversed','zero_change','switch','indirect','unknown']]
        lines.append('|'+str(s['index'])+'|'+extent+'|'+'|'.join(counts)+'|')
        for key,tag in [('reversed','均差反向'),('zero_change','均差进出零'),('switch','Holm 判断变化'),('indirect','由其他组经整族校正传递'),('threshold_change','与关注幅度的区间关系变化')]:
            ids=s[key]
            if not ids:continue
            head='、'.join(map(str,ids[:6]))+(' 等' if len(ids)>6 else '')
            tips.append(f"- 对比 {s['index']}，{tag}。涉及{label}编号 {head}，共 {len(ids)} 个。")
    if data['overall'] is not None:
        o=data['overall']
        extra=f"与主分析判断不同的有 {len(o['switches'])} 次" if o['original_estimable'] else '原总体检验不可估，无法比较'
        tips.append(f"- 另算 Welch 总体检验，{n} 次中 {o['estimable']} 次可算，{extra}。")
    loc='trace.json 的 pairs.index，每个编号回查两个原行' if paired else 'trace.json 的 records.index，按来源栏和联合键回查'
    lines.extend(['',*tips,'',f'编号对应 {loc}。analysis.json 的 influence.omissions 按编号列出原行、原序双侧检验、普通边际区间和整族判断。'
                 '上述诊断没有对多个暂去方案另做显著性推断。'])
    return '\n'.join(lines)+'\n'
