"""Optional descriptive comparison at equal weights on observed condition cells.
A shared key identifies an observed condition, never an individual or randomized pair.
"""
from collections import defaultdict,Counter
from fractions import Fraction
from pathlib import Path
from decimal import Decimal
import re, math
from contract import require,digest
from mapping import inside
from inference import exact
from present import md

def request(root,plan,fields,binding,parse,override=None):
    name='sensitivity.json'
    file=root/name
    supplied=file.exists()or file.is_symlink()
    if not supplied and override is None:
        raw_task=inside(root,binding['task']).read_text(encoding='utf-8-sig')
        # Work orders may explain why a comparison would be inappropriate.
        # Do not let a limitation, or an explicit opt-out, require a new plan.
        for clause in re.split(r'[。；，\n]',raw_task):
            clause=clause.strip()
            if not re.search('共同条件|共有条件|各条件等权|相同配方|条件内等权',clause):continue
            if re.fullmatch(r'(?:不做|不要|不需要|无需|不要求|禁止)(?:补充报告|补充描述|另作)?(?:各条件等权[和与]两组)?(?:共同条件|共有条件|条件内等权)(?:分析|核对|描述|等权的均差)',clause):continue
            if re.fullmatch(r'(?:相同配方|共同条件)(?:不能证明|不能说明|不代表|不意味着)(?:来自)?同一?(?:批次|试件|样本)',clause):continue
            require(False,'检测到条件范围要求，缺少条件映射，先确认补充步骤')
        return None
    require(not supplied or override is None,'已有条件映射，不允许外部覆盖')
    data=inside(root,name).read_bytes() if supplied else override.encode('utf-8')
    cfg=parse(data,name)
    require(set(cfg)=={'keys','mode','dict_quote','task_quote'} and cfg['mode']=='common_means',
            '仅支持明确请求的等权描述，不推断试件配对')
    keys=cfg['keys']
    require(plan['design']=='independent'and type(keys)is list and keys and
            all(type(k)is str and k and k.strip()==k and not re.search(r'[\x00-\x1f、，。]',k)for k in keys)
            and len(set(keys+fields))==len(keys)+len(fields),'条件列为空、重复、与主键或统计列冲突')
    doc=inside(root,binding['dictionary']).read_text(encoding='utf-8-sig')
    task=inside(root,binding['task']).read_text(encoding='utf-8-sig')
    distinct_docs=[doc] if binding['task']==binding['dictionary'] else [doc,task]
    declarations=[ln for data_text in distinct_docs for ln in data_text.splitlines()if re.search(r'共同条件列|核对条件|条件键|匹配列',ln)]
    require(declarations==[cfg['dict_quote']], '字典有多项或不明确的条件声明')
    combined='\n'.join(distinct_docs)
    # Account for all remaining clauses about the supplement. A second,
    # unconsumed instruction may override the original regardless of wording.
    topic=r'补充|共同条件|共有条件|相同配方|条件列|条件内|各条件|等权的均差|条件等权|敏感性'
    approved={
        '各条件内对全部有效行取算术平均，不合并完全相同的原始记录',
        '各条件内对全部有效行取算术平均',
        '只用各对共有的有效条件，列出无共同条件的对比，不得按同一试件另做推断',
        '解释共同范围的限制'}
    for ln in combined.splitlines():
        if ln in (cfg['dict_quote'],cfg['task_quote']):continue
        for fragment in re.split('[。；]',ln):
            clause=fragment.strip()
            if clause in approved:continue
            require(not re.search(topic,clause),'另有未核准的条件要求，复核原件')
    policy='各条件内对全部有效行取算术平均'
    require(sum(line.startswith(policy) for line in re.split('[。\\n]',doc))==1,
            '缺少条件内对全部有效行取算术平均的明确依据')
    claims=[(doc,cfg['dict_quote']),(task,cfg['task_quote'])]
    for content,ref in claims:
        require(type(ref)is str and ref.strip() and content.splitlines().count(ref)==1,
                '条件映射依据须与一整行原文唯一对应')
    declaration=cfg['dict_quote']
    require(declaration in doc.splitlines(),'条件依据不在字典内')
    require(re.fullmatch(r'(?:共同条件列|核对条件)（按原存储类型精确匹配）(?:为|包括)'+
                         re.escape('、'.join(keys))+r'。?',declaration),'条件列顺序或精确匹配依据不符')
    require(re.fullmatch(r'(?:另请|请)?(?:补充描述|另列|补充报告)各条件等权[和与]两组共同条件等权的均差(?:，保留每组每个条件的所有来源记录号)?。?',cfg['task_quote']),
            '未找到明确的补充均差要求')
    # Require an unambiguous final instruction. An unrecognized postscript
    # may rescind it without repeating the statistical term.
    after=task.splitlines()[task.splitlines().index(cfg['task_quote'])+1:]
    for ln in after:
        for clause in re.split('[；。]',ln):
            if not clause.strip():continue
            require(re.fullmatch(r'(?:(?:请)?(?:说明|解释)(?:独立性假设|共同范围|主分析)的(?:影响|限制)|独立性假设必须在报告中明确)',clause.strip()),
                    '补充说明之后还有未核对的指示，请逐句复核')
    require(not re.search(r'作废|已撤销|撤回|暂缓|搁置|不再执行|取消上一|以下无效',combined),
            '存在撤销或暂停说明，请核实范围')
    return dict(keys=keys,mode=cfg['mode'],sha256=digest(data),bytes=len(data),origin='file'if supplied else'argument',
                basis=[dict(line=txt.splitlines().index(quote)+1,quote=quote)for txt,quote in claims])

def mean(values):
    return sum(values,Fraction())/len(values) if values else None

def difference(x,y):
    return x-y if x is not None and y is not None else None

def number(x):
    return None if x is None else dict(decimal=exact(x),fraction=str(x))

def compute(plan,rows,trace):
    cfg=trace.get('sensitivity_request')
    if not cfg:return None
    keys=cfg['keys'];groups=plan['groups']
    blocks=defaultdict(list);types={};units={};members=[]
    for r in rows:
        a=r['audit'];values=a['conditions']
        for key in keys:
            val=values[key]
            require(type(val)in (str,int,float)and (type(val)is not float or math.isfinite(val))and
                    (type(val)is not str or (val.strip() and '\x00'not in val)),
                    f"{a['source']} 条件 {key} 为空或非法")
            prev=types.setdefault(key,(type(val),a['source']))
            require(prev[0]is type(val),f"{a['source']} 与 {prev[1]} 条件 {key} 的存储类型冲突，未合并")
        token=tuple(values[k]for k in keys)
        cell=units.setdefault(token,len(units)+1)
        a['condition_id']=cell
        blocks[r['group'],cell].append(r)
    results=[];means={};overlap={}
    for g in groups:
        weighted=[];data={}
        for key,cell in units.items():
            items=blocks.get((g,cell),[])
            if not items:continue
            valid=[r for r in items if r['v']is not None]
            value=mean([r['v']for r in valid])
            if valid:
                weighted.extend(r['v'] for r in valid)
                data[cell]=value
            members.append(dict(group=g,cell=cell,conditions=dict(zip(keys,key)),
                                records=[r['index']for r in items],contributors=[r['index']for r in valid],
                                excluded=[r['index']for r in items if r['v']is None],mean=number(value)))
        means[g]=data
        overlap[g]=mean(weighted),mean(list(data.values()))
        results.append(dict(group=g,rows=len(weighted),valid_cells=len(data),
                            observed_cells=sum(item['group']==g for item in members),
                            row_mean=number(overlap[g][0]),cell_mean=number(overlap[g][1])))
    trace['condition_cells']=members
    require(Counter(i for b in members for i in b['records'])==Counter(r['index'] for r in rows),
            '条件汇总与原始行不符')
    comps=[]
    for left,right in plan['comparisons']:
        first,second=means[left],means[right]
        both=sorted(first.keys() & second.keys())
        changes=[first[i]-second[i]for i in both]
        weighted= difference(overlap[left][0],overlap[right][0])
        balanced= difference(overlap[left][1],overlap[right][1])
        common=mean(changes)
        comps.append(dict(left=left,right=right,left_only=len(first)-len(both),right_only=len(second)-len(both),
                     common_cells=len(both),shared=both,row_effect=number(weighted),cell_effect=number(balanced),
                     common_effect=number(common),weight_shift=number(difference(balanced,weighted)),
                     restriction_shift=number(difference(common,balanced)),
                     weight_reversed=None if balanced is None else weighted*balanced<0,
                     direction_reversed=None if common is None else weighted*common<0,
                     positive=sum(v>0 for v in changes),negative=sum(v<0 for v in changes),ties=changes.count(0)))
    return dict(mode='descriptive',keys=keys,unit=plan['unit'],groups=results,comparisons=comps,
                all_group_intersection=len(set.intersection(*(set(means[g])for g in groups))))

def describe(a):
    def display(x):
        if x is None:return '缺少可用条件'
        return format(Decimal(x['decimal']),'.7g')
    lines=['## 对照各条件的重复次数与共同范围','',
           '按工单补充描述，条件列为'+'、'.join(md(k)for k in a['keys'])+'。每组每个条件内保留全部有效行，先求算术均值。再分别按各组全部有效条件等权、按两组共有条件等权计算左减右。',
           '两组共有的条件随比较而变。所有组都出现有效读数的条件有 '+str(a['all_group_intersection'])+' 个。'
           '同条件无法证明来自同一试件或同一批次。这里不新增配对检验，不改变主分析的区间或 Holm 校正。未测量的共同因素仍可能影响结果。','',
           '各均差的单位为 '+md(a['unit'])+'。','',
           '|左减右|按原行|各条件等权|双方共有条件数|仅左 / 仅右|共有条件等权|','|---|---:|---:|---:|---:|---:|']
    for t in a['comparisons']:
        common=display(t['common_effect']) if t['common_cells']else '无共同条件，无法估计'
        lines.append(f"|{md(t['left'])} − {md(t['right'])}|{display(t['row_effect'])}|{display(t['cell_effect'])}|{t['common_cells']}|{t['left_only']} / {t['right_only']}|{common}|")
    lines.append('')
    for t in a['comparisons']:
        if t['weight_reversed']:
            lines.append(f"- {md(t['left'])} − {md(t['right'])}　按原行和各条件等权的均差方向相反，结果对各条件的重复次数敏感。")
        if not t['common_cells']:continue
        msg='按行与按共有条件的均差方向相反。'if t['direction_reversed']else''
        if t['common_cells']==1:msg+='只有一个共同条件，无法判断条件间差异。'
        lines.append(f"- {md(t['left'])} − {md(t['right'])}　将条件改为等权后均差变化 {display(t['weight_shift'])}，再限于双方共有条件后变化 {display(t['restriction_shift'])}。"
                     +f"共同条件中左高 {t['positive']} 个，左低 {t['negative']} 个，相同 {t['ties']} 个。"+msg)
    if any(t['common_cells']==0 for t in a['comparisons']):
        lines.extend(['','无共同条件时，两组没有完全相同且双方均有有效读数的条件，不能据此说差异为零。'])
    lines.extend(['','按 trace.json 的 condition_cells 查每个条件的贡献行与排除行，再用 records 追溯。均差的精确分数见 analysis.json 的 sensitivity。',''])
    return '\n'.join(lines)
