"""Independent continuous outcomes, one explicitly approved family. Python 3.11 + SciPy."""
from pathlib import Path
from itertools import combinations
from fractions import Fraction
from collections import Counter
import sys, platform, argparse, sqlite3, csv
import run, inference, present
from contract import require, Conflict, digest, check_dest
from mapping import inside

def fields(x, names, optional=()):
    required=set(names.split())
    require(type(x) is dict and required<=set(x)<=required|set(optional),
            '核对计划字段 '+str(sorted(required))+' 与可选字段 '+str(sorted(optional)))

def inputs(src, task, records):
    p=inside(src,'case.json')
    case=run.document(p.read_bytes(),'case.json')
    require(case.get('case_id') and type(case['case_id']) is str,'缺少 case_id')
    bound={'case.json':digest(p.read_bytes())}
    for it in case['input_files']:
        key=it['path']
        require(key not in bound,'重复输入声明 '+key)
        f=inside(src,key)
        data=f.read_bytes()
        require(it.get('sha256')==digest(data) and len(data)==it.get('bytes',len(data)),
                key+' 与本次清单不一致')
        bound[key]=digest(data)
    require(all(n in bound for n in records),'任务、字典或数据库未在清单列出')
    if task is not None:
        require(bound==task,'重放输入摘要与首次运行不一致')
    return case,bound

def plans(cfg):
    fields(cfg,'file dictionary id locator group groups rows outcomes alpha design family pairs', ('group_excerpt','table'))
    require(cfg['design']=='independent' and cfg['family']=='joint-holm-bonferroni',
            '只接受明确批准的多结局联合族和独立单位')
    if 'table' not in cfg:
        require(Path(cfg['file']).suffix.lower()=='.csv','多指标文件需指定 SQLite 表或使用 CSV')
        require(all(type(g)is str for g in cfg['groups']),'CSV 分组保留原串，勿将组号转数值')
    require(isinstance(cfg['groups'],list) and 2<=len(cfg['groups'])<=20,'核对组序')
    require(type(cfg['outcomes']) is list and len(cfg['outcomes'])>=2,'核对多列指标清单')
    bounds=cfg['rows']
    require(type(bounds)is list and len(bounds)==2 and all(type(v)is int for v in bounds)
            and bounds[0]<=bounds[1],'来源上下界应为两个整数')
    pairs=cfg['pairs']
    if pairs=='all-in-order':
        pairs=[list(t)for t in combinations(cfg['groups'],2)]
    # validate() checks orientation, types, membership and symmetric duplicates.
    require(type(pairs)is list and pairs,'请逐对列出预设比较，或用 all-in-order')
    require(all(('threshold' in z)==('threshold' in cfg['outcomes'][0])
                for z in cfg['outcomes']),'实际幅度需按指标全部给定或全部省略')
    columns=[];mapped=[];units=[]
    for spec in cfg['outcomes']:
        fields(spec,'value unit missing',('metric','unit_column','threshold'))
        p={k:cfg[k] for k in ('file','id','locator','group','groups','alpha','design')}
        if 'table'in cfg:
            require(None in spec['missing'],'必须先确认 NULL 是缺测')
            p['table']=cfg['table']
        p.update(**spec, invalid_policy="stop", missing_policy="exclude", comparisons=pairs, review=dict(omnibus=False,dispersion=True,
                                                      standardize=True,simultaneous=False))
        cols=run.validate(p)
        columns.append(p['value'])
        if 'unit_column'in p:units.append(p['unit_column'])
        mapped.append((p,cols))
    used=cfg['id']+[cfg['group'],cfg['locator']]+columns
    require(len(set(used))==len(used) and not (set(used)&set(units)),'重复指标、元数据或标识列相互冲突')
    return mapped

def calculate(src,cfg,log):
    mapped=plans(cfg)
    require(inference.scipy is not None,'需要 scipy 支持本次诊断')
    tab=inside(src,cfg['file'])
    lo,hi=cfg['rows']
    vectors=[];summary=[];exact={};errors=[];ids=None
    for p,cols in mapped:
        label=p['value']
        t=dict(records=[],pairs=[],log=[],group_policy='strict')
        log[label]=t
        try:
            rows=run.collect(tab,p,cols,t,recovery=(
                "请按字典核对本列原文。只有已核准的缺测码可逐项填回本列 missing，"
                "并在新空目录重算全部比较。不可跳过非法值或临时删去组对。"
                "若缺测也须暂停，或需处理删失值，请另用符合委托的方法。"))
        except Conflict as ex:
            raise Conflict(*(str(label)+' '+str(x)for x in ex.issues))from ex
        invalid=[(v['source'],v['id'],v['value'])for v in t['records']if v['status']=='invalid']
        outside=[(v['source'],v['group'])for v in t['records']if v['status']=='outside']
        require(not invalid,f'{label} 非法原值 {invalid[:12]}')
        require(len(rows)==len(t['records']),f"{cfg['group']} 有未授权组 {outside[:12]}")
        # Python compares native int/float exactly across types without
        # coercing large integers to float. Text keys keep every character.
        locations={}
        for row in rows:
            k=tuple(v for _,v in row['key'])
            a=row['audit']
            if k in locations:
                b=locations[k]
                t['identity_conflict']=[b,a]
                raise Conflict(f"{cfg.get('table',cfg['file'])} 重复单位 {b['id']} 与 {a['id']}，"
                               f"{cfg['locator']}={b['locator']} 和 {a['locator']}。"
                               "请核对登记号与两处来源，不自动去重")
            locations[k]=a
        originals=[v['locator']for v in t['records']]
        if 'table' not in cfg:
            for record in t['records']:
                token=record['locator']
                require(type(token)is str and len(token)<=32 and token.isascii() and
                        token.lstrip('-').isdigit() and str(int(token))==token,
                        f"{record['source']} {cfg['locator']}={token!r} 应为不含前导零的十进制整数")
            originals=list(map(int,originals))
        require(all(type(i)is int for i in originals),cfg['locator']+' 来源号必须为整数')
        seen=set(originals)
        bad=[v for v in originals if not lo<=v<=hi]
        if bad or len(seen)!=hi-lo+1:
            from itertools import islice
            missing=list(islice((v for v in range(lo,hi+1)if v not in seen),12))
            raise Conflict(f"{cfg['locator']} 应覆盖 {lo} 到 {hi}，缺号 {missing}，越界 {bad[:12]}")
        identity={v['locator']:(v['id'],v['group'])for v in t['records']}
        if ids is not None:require(identity==ids,'不同列的样本键或组别不一致')
        ids=identity
        counts=Counter(x['status'] for x in t['records'])
        t['counts']=dict(counts)
        a=inference.analyze(p,rows,t)
        a['value']=label
        run.verify(a,p,counts)
        require(len(a['contrasts'])==len(p['comparisons']),'比较数不完整')
        for g in a['groups']:
            if g['shapiro_p'] is None:
                g['normality_note']='样本数不在 3 至 5000 之间或数值恒定，未作正态诊断'
            lst=[v['v']for v in rows if v['group']==g['group'] and v['v']is not None]
            require(len(lst)==g['n'],'有效数有误')
            if lst:exact[label,g['group']]=sum(lst,Fraction())/len(lst)
        # Discard all single-outcome adjustments. No column-level decisions survive.
        for c in a['contrasts']:
            c['value']=label
            c.pop('reject_holm',None);c.pop('p_holm',None)
            if c['p']is None or c.get('p_underflow') or c.get('standardized')is None:
                errors.append(f"{label} {c['left']} 与 {c['right']} "+c.get('reason','检验量或概率超出精度范围'))
            vectors.append(c)
        summary.append(a)
    if errors:raise Conflict(*errors)
    limits={p['value']:p.get('threshold') for p,_ in mapped}
    m=len(vectors);alpha=float(cfg['alpha']);last=0.
    for rank,c in enumerate(sorted(vectors,key=lambda x:x['p']),1):
        last=min(1.,max(last,c['p']*(m-rank+1)))
        c.update(p_holm=last,reject_holm=last<=alpha,holm_rank=rank)
        d=exact[c['value'],c['left']]-exact[c['value'],c['right']]
        width=inference.critical(alpha/m,c['df'])*c['se']
        limit=limits[c['value']]
        iv=inference.interval(d,width,limit)
        c['simultaneous']=dict(method='Bonferroni',alpha_each=alpha/m,m=m,ci=iv['ci'],half_width=width)
        if 'local'in iv:c['simultaneous']['local']=iv['local']
        if limit is not None:
            # Distances are evaluated about the exact contrast, before rounding either endpoint.
            radius=Fraction(str(width))
            nearest=min(abs(d+offset-bound) for offset in (-radius,radius)
                        for bound in (Fraction(limit),-Fraction(limit)))
            c['simultaneous'].update(threshold=limit,threshold_relation=iv['threshold_relation'],
                                     endpoint_gap=float(nearest),endpoint_gap_fraction=str(nearest))
    for a in summary:
        a.update(family_size=m,adjustment='Holm across all outcomes and pairs',status='complete')
    return dict(outcomes=summary,family_size=m,alpha=alpha,rejections=sum(c['reject_holm']for c in vectors))

def reference(src,cfg):
    # Only restate a human-approved excerpt. Never use text as a grouping rule.
    if 'group_excerpt' not in cfg:
        return None
    import re
    text=cfg['group_excerpt']
    require(type(text)is str and 1<=len(text)<=240 and text.isprintable(),
            '分组引文应是已核准的单行原文，至多 240 字符')
    data=inside(src,cfg['dictionary']).read_text(encoding='utf-8-sig')
    require(data.count(text)==1, '请核对分组引文是否与本次字典唯一对应')
    identifiers=[cfg['group'],*cfg['groups']]
    for value in identifiers:
        t=str(value)
        require(re.search(r'(?<![a-zA-Z_0-9])'+re.escape(t)+r'(?![a-zA-Z_0-9])',text),
                '引文须包含分组字段和全部组号，请逐项核准')
    return cfg['dictionary'],data[:data.index(text)].count(chr(10))+1,text

def summary(analysis,cfg,cite):
    esc=present.md
    alpha=analysis['alpha']
    parts=['## 读数与判断']
    if cite is not None:
        file,n,q=cite
        parts.append(f"分组依据摘自 {esc(file)} 第 {n} 行。下文保持字典原始组号。")
        parts.append('> '+esc(q))
    else:
        parts.append(f"组别按 {esc(cfg['dictionary'])} 中的 {esc(cfg['group'])} 原值列示。组序为 "+'、'.join(esc(g)for g in cfg['groups'])+'。')
    supported=[];changed=[];missing=[]
    for metric in analysis['outcomes']:
        name=esc(metric['metric'])
        unit=esc(metric['unit'])
        n=sum(g['n_missing'] for g in metric['groups'])
        if n:missing.append(f'{name} {n} 项')
        for x in metric['contrasts']:
            L,R=esc(x['left']),esc(x['right'])
            if x['reject_holm']:
                direction='高' if x['effect']>0 else '低'
                supported.append(f"{name}，组 {L} 比组 {R} {direction} {abs(x['effect']):.5g} {unit}")
            elif x['p']<=alpha:
                changed.append(f"{name}，组 {L} 减组 {R} 的均差为 {x['effect']:.5g} {unit}，原始 p={x['p']:.5g}，调整后 p={x['p_holm']:.5g}")
    if supported:
        parts.append('全族调整后仍有差异证据的比较共 '+str(len(supported))+' 项。'+('下列为计划顺序的前六项，其余见明细。'if len(supported)>6 else''))
        parts.append(chr(10).join('- '+v+'。' for v in supported[:6]))
    else:parts.append('全族调整后，未见足够证据支持任一预设均差偏离零。')
    if changed:
        parts.append(f'有 {len(changed)} 项原始 p 值不超过 {alpha:g}，经 Holm 校正后证据不足。不能按未校正结果下结论。'+('下列为计划顺序的前四项。'if len(changed)>4 else''))
        parts.append(chr(10).join('- '+v+'。' for v in changed[:4]))
    if missing:parts.append('分指标未参与估计的读数包括'+'、'.join(missing)+'。同一登记可能缺多个读数，这些计数不能相加作为缺测的独立单位数。')
    if 'threshold' in cfg['outcomes'][0]:
        parts.append('实际幅度按各指标预设阈值和全族同时区间判断，与 Holm 显著性分开。整个区间超过正阈值或低于负阈值才支持达到预设幅度。落在两者之间也不代表做过正式等效性检验。')
    else:
        parts.append('这些方向描述的是本批数据的均值差异。缺少实际重要性阈值，不能凭显著性给干预排优先级。')
    return parts

def prose(analysis,cfg,cite):
    m=analysis['family_size'];alpha=analysis['alpha'];pct=f"{100*(1-alpha):g}%"
    paragraphs=[f"# {len(analysis['outcomes'])} 个指标共用一组判定",
        f"在记录相互独立的工作假设下，{m} 项预设比较中有 {analysis['rejections']} 项通过全族 Holm 校正（双侧 α={alpha:g}）。每项按左组减右组计算 Welch t。不同指标可能相关，不能把各指标分开重置校正。未做总体均值检验。",
        f"图中为普通 {pct} 区间，颜色按全族 Holm 判定。表内另列 Bonferroni 同时 {pct} 区间，每一项按 α/{m} 计算。区间与检验回答的问题不同。标准化差以两组样本方差平均值的平方根为分母，无小样本修正。",
        "缺测按列处理，不删去同一行的其他有效值。组内按 (n−1)p 线性分位数，只标记严格超出 1.5 倍四分位距围栏的读数，全部保留。来源和逐行处理见 trace.json。每组 Shapiro–Wilk 与按中位数中心的 Levene 只作诊断，不能证明独立、正态或等方差。"]
    paragraphs[2:2]=summary(analysis,cfg,cite)
    def num(x):return '未估' if x is None else f'{x:.6g}'
    def interval(seq):return '［'+', '.join(num(v)for v in seq)+'］'
    for a in analysis['outcomes']:
        diag=a['dispersion'];unit=present.md(a['unit'])
        paragraphs.append('## '+present.md(a['metric'])+'（'+unit+'）')
        paragraphs.append('、'.join(f"{present.md(str(g['group']))} 有效 {g['n']}/{g['n_total']}，缺测 {g['n_missing']}，均值 {num(g['mean'])}，样本标准差 {num(g['sd'])}，界外 {len(g['outliers'])}，W 检验 p {num(g['shapiro_p'])}"for g in a['groups'])+'。')
        paragraphs.append(f"Levene F({diag['df1']}, {diag['df2']}) = {num(diag['F'])}，p {num(diag['p'])}。"+diag.get('reason',''))
        drawbacks=[]
        if any(g['shapiro_p']is not None and g['shapiro_p']<alpha for g in a['groups']):drawbacks.append('部分组的正态诊断提示偏离，极端值可能影响均差与区间')
        if diag['p']is not None and diag['p']<alpha:drawbacks.append('组间离散程度存在差异，保留不要求方差相同的 Welch 方案')
        if drawbacks:paragraphs.append('。'.join(drawbacks)+'。')
        lines=['|左减右|均差|SE|t (df)|p|全族 Holm p|普通区间|同时区间|标准化差|解释|',
               '|---|---:|---:|---|---:|---:|---|---|---:|---|']
        for c in a['contrasts']:
            label=present.md(str(c['left']))+' 减 '+present.md(str(c['right']))
            msg=('支持左组较高' if c['effect']>0 else '支持左组较低')if c['reject_holm']else'证据不足，不能据此断言等效'
            si=c['simultaneous']
            if 'threshold' in si:
                wording={'beyond':'全区间高于正阈值' if c['effect']>0 else '全区间低于负阈值',
                         'inside':'全区间在两阈值之间','boundary':'端点接近阈值，需复核',
                         'crosses':'区间覆盖阈值，幅度未定'}
                msg+=f"。按同时区间对照 ±{si['threshold']} {unit}，"+wording[si['threshold_relation']]
                msg+=f"。端点距最近阈值 {num(si['endpoint_gap'])} {unit}，请复核"
            lines.append('|'+ '|'.join([label,num(c['effect']),num(c['se']),num(c['t'])+' ('+num(c['df'])+')',num(c['p']),num(c['p_holm']),interval(c['ci']),interval(c['simultaneous']['ci']),num(c['standardized']),msg])+'|')
        paragraphs.append('\n'.join(lines))
        paragraphs.append('['+present.md(a['value'])+' 区间图]('+a['plot']+')')
    paragraphs+=['当前数据无法排除选择偏倚、共变因素或未标明的重复取样。即使检验通过，也不能推论因果关系或实际价值。若独立单位或测量口径不成立，须回到原记录核查后重新建模。','从交付目录复跑，使用相同 Python、SciPy 和原始输入。先将整套交件与保存的原始摘要核对，再在新空目录执行下列命令。--match 同时核对原件、分析计划和程序版本。\n\n~~~sh\npython3 -B replay/family.py --plan replay/plan.json --input /input --output /app/work/recheck --match replay/inputs.json\n~~~']
    return '\n\n'.join(paragraphs)+'\n'

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--plan',type=Path,required=True)
    parser.add_argument('--input',type=Path,default=Path('/input'))
    parser.add_argument('--output',type=Path,default=Path('/app/output'))
    parser.add_argument('--match',type=Path)
    args=parser.parse_args()
    src=args.input.resolve()
    require(not args.output.is_symlink(),'输出目录不能为符号链接')
    dest=args.output.resolve();check_dest(src,dest)
    require(not dest.exists() or not any(dest.iterdir()),'请指定新空目录')
    result=dict(status='partial',sources=[],changes=[],uncertainties=[],artifacts=[])
    trace={};payload={};req=[]
    try:
        case=run.document(inside(src,'case.json').read_bytes(),'case.json')
        result['case_id']=case.get('case_id')
        req=case.get('output_contract')
        cfg=run.document(args.plan.read_bytes(),'plan',decimal=True)
        plans(cfg)
        names=['task.md',cfg['dictionary'],cfg['file']]
        require(len(set(names))==3,'工单、字典与原库必须分开')
        # Pin the exact saved recipe and scripts as well as the immutable input set.
        # The manifest detects accidental drift. Its origin must be trusted separately.
        replay_plan=run.encoded(cfg)
        tools={f:(Path(__file__).parent/f).read_bytes() for f in run.CODE+('family.py',)}
        recipe=dict(plan_sha256=digest(replay_plan.encode('utf-8')),
                    scripts={f:digest(b) for f,b in tools.items()})
        bound=None
        if args.match:
            match=run.document(args.match.read_bytes(),'复跑清单')
            require(type(match)is dict and set(match)=={'sources','recipe'},
                    '需使用本次带执行计划和程序摘要的完整复跑清单。旧版另用原交件核对')
            require(match['recipe']==recipe,'复跑计划或程序与首次记录不同，请核对组对、阈值和代码版本')
            bound=match['sources']
            require(type(bound)is dict and bound,'请核对原件摘要')
        case,chain=inputs(src,bound,names)
        result['sources']=[dict(path=p,sha256=h)for p,h in chain.items()]
        allowed={'status','case_id','changes','sources','uncertainties','artifacts','statistics','report','trace','figures'}
        require(type(req)is list and all(k in allowed for k in req),'需按实际输出合同另行适配')
        cite=reference(src,cfg)
        data=calculate(src,cfg,trace)
        inputs(src,chain,names)
        for i,t in enumerate(data['outcomes'],1):
            name='figures/contrast-%02d.svg'%i
            t['plot']=name
            payload[name]=present.forest(t)
            require(payload[name],'请检查区间图')
        data['software']=dict(python=platform.python_version(),backend=inference.BACKEND,randomness='none')
        for f,blob in tools.items():
            payload['replay/'+f]=blob
        payload['replay/plan.json']=replay_plan
        payload['replay/inputs.json']=run.encoded(dict(sources=chain,recipe=recipe))
        payload['statistics.json']=run.encoded(data)
        payload['report.md']=prose(data,cfg,cite)
        result.update(status='complete',trace='trace.json',statistics='statistics.json',report='report.md',
                      figures=[x['plot']for x in data['outcomes']],changes=['逐指标核对完整来源和单位，按列处理缺测，合并校正'],
                      uncertainties=['独立单位和样本代表性需由原研究确认。诊断不能证明假设。'])
    except (ValueError,ArithmeticError,KeyError,OSError,TypeError,sqlite3.Error,csv.Error)as e:
        issues=getattr(e,'issues',[str(e)])
        if isinstance(e,csv.Error):
            issues=[f"CSV 格式错误，请检查表头和引号：{e}"]
        result.update(status='partial',uncertainties=[str(s) for s in issues]+['请按原件核准记录、字段、设计和完整比较族，在新空目录从头复核。'],trace='trace.json')
        # Keep requested fields without inventing paths for missing products.
        missing=[]
        if isinstance(req,list):
            for key in req:
                if isinstance(key,str) and key not in result:
                    result[key]=[] if key=='figures' else None
                    missing.append(key)
        if missing:
            result['uncertainties'].append('以下字段未生成，暂留空值：'+'、'.join(missing))
        payload={}
    payload['trace.json']=run.encoded(trace)
    result['artifacts']=[dict(path=n,sha256=digest(v if type(v)is bytes else v.encode()))for n,v in sorted(payload.items())]
    for f,obj in payload.items():run.save(dest/f,obj)
    run.save(dest/'result.json',run.encoded(result))
    print(result['status'])
if __name__=='__main__':main()
