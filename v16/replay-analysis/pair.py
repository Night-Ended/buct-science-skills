"""Complete matched units in a two-occasion CSV. No inference or imputation."""
import csv
from collections import defaultdict
from decimal import Decimal, localcontext
from fractions import Fraction as F
import math
from pathlib import Path
import re
import warnings

import run as core

def check(ok,reason):
    if not ok:
        raise ValueError(reason)

def text(s):
    return type(s) is str and s and s.strip()==s and s.isprintable()

def dec(x):
    if isinstance(x,Decimal):return x
    with localcontext() as ctx:
        ctx.prec=48
        return Decimal(x.numerator)/Decimal(x.denominator)

def label(x):
    if x is None: return '未定义'
    with localcontext() as ctx:
        ctx.prec=16
        return core.dec_text(+dec(x))


def missing_evidence(src,p):
    # Verify only self-contained declarations for the selected reading.
    # Other language, nonadjacent declarations and conditions require human review.
    col=re.escape(p['fields']['value'])
    literal=r'(?:“[^”\n]*”|"[^"\n]*"|‘[^’\n]*’|空字符串|空串)'
    number=r'数值\s*(?:等于|为|=)\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)'
    def parse(clause):
        prefix=r'(?:'+col+r'列?的?|该列中?的?|其中)?\s*(?:另将|另有|另|此外，?)?\s*'
        x=re.fullmatch(prefix+r'('+literal+r'(?:\s*(?:和|或|与|及|、|,|，)\s*'+literal+
                r')*)\s*按原文(?:精确)?匹配\s*[，,]?\s*(?:表示有记录但无有效读数|(?:也|均)?(?:视)?为缺测|表示缺测)',clause)
        if x:return {'' if s in ('空串','空字符串')else s[1:-1]for s in re.findall(literal,x[1])},set()
        if not re.fullmatch(r'记录.+的读数均为缺测',clause):return
        token=r'(?:'+literal+r'|'+number+r'|[一-龥a-zA-Z]{1,12}?)'
        items=clause[2:-len('的读数均为缺测')].strip()
        words=set();nums=set()
        while items:
            m=re.match(token+r'\s*(?:[、及和或]\s*|$)',items)
            if m is None:return
            term=m[0].strip()
            if term[-1] in '、及和或':term=term[:-1].strip()
            if m[1]:nums.add(Decimal(m[1]))
            elif term in ('空串','空字符串'):words.add('')
            elif re.fullmatch(literal,term):words.add(term[1:-1])
            else:words.add(term)
            items=items[m.end():]
        if nums:return words,nums
    typed={s for s in p['missing']if type(s)is str}
    numeric={Decimal(str(s))for s in p['missing']if type(s)is not str}
    for k in p['sources']:
        if not k.lower().endswith(('.md','.txt')):continue
        # A declaration applies to the named field and directly adjacent
        # supplements only. Stop when a new subject or paragraph begins.
        anchor=re.compile(col+r'(?:的)?(?:量纲|单位)[^，,]*?(?:[，,]\s*(.*))?$')
        lines=(src/k).read_text(encoding='utf-8-sig').splitlines()
        active=False;matches=[]
        for i,line in enumerate(lines,1):
            if not line.strip():active=False
            for clause in re.split(r'[。；;]',line):
                clause=clause.strip()
                if not clause:continue
                head=anchor.fullmatch(clause)
                if head:
                    active=True
                    clause=head[1]
                    if not clause:continue
                if not active and not re.match(col+r'列?的',clause):continue
                decl=parse(clause)
                active=decl is not None
                if active:matches.append((i,decl))
        if not matches:continue
        words=set();nums=set()
        for i,(w,n) in matches:
            check(i in p['evidence'].get(k,[]),f'{k} 第 {i} 行缺测声明须逐行引用')
            words.update(w);nums.update(n)
        loc=k+' 第 '+','.join(map(str,sorted({i for i,_ in matches})))+' 行'
        check(typed==words and numeric==nums,loc+' 缺测码清单或类型与原文冲突，逐一核准文本、空串和数值')

def read_evidence(src,p,hashes):
    check(set(p)=={'case_id','sources','file','unit','fields','basis','missing','subtract',
                   'priority','minimum','evidence'},'配对计划有缺项或额外设置，查 pairs.md')
    check(p['sources']==hashes and p['file'] in hashes and p['file'].lower().endswith('.csv'),
          '计划所引原表或摘要不符，核准来源')
    f=p['fields']
    check(type(f) is dict and set(f)-{'units'}=={'id','subject','group','time','value'} and
          all(text(s)for s in f.values()) and len(set(f.values()))==len(f),'列名必须非空、不重名，不能一列多用')
    check(text(p['unit']) and type(p['missing']) is list and
          all(type(s) in (str,int,float) for s in p['missing']),'核实单位、缺测列表')
    sub=p['subtract']
    check(type(sub) is list and len(sub)==2 and all(text(s)for s in sub)
          and sub[0]!=sub[1],'subtract 顺序须为两个不同的原始时点名，左减右')
    check(type(p['minimum']) is int and p['minimum']>=1 and p['priority'] in ('max_mean','min_mean'),
          '明确最低完整对数和均差顺序')
    ev=p['evidence']
    check(type(ev) is dict and 'task.md'in ev and len(ev)>1,'须逐项引用任务与数据字典的行号')
    refs=[]
    for k,rows in ev.items():
        check(k in hashes and k not in (p['file'],'case.json') and type(rows) is list and rows,
              '核对来源及行号 '+str(k))
        lines=(src/k).read_text(encoding='utf-8-sig').splitlines()
        for i in rows:
            check(type(i) is int and 1<=i<=len(lines)and lines[i-1].strip(),f'{k} 第 {i} 行无引用')
            refs.append(dict(file=k,line=i,quote=lines[i-1]))
    # Detect explicit contradictory arithmetic. Other wording still needs human review.
    for ref in refs:
        line=''.join(ref['quote'].split())
        loc=f"{ref['file']} 第 {ref['line']} 行"
        a,b=(re.escape(s)for s in sub)
        check(not re.search(b+r'(?:减去?|[-−－])'+a,line),loc+' 的减数方向与计划冲突')
        for n in re.findall(r'(?:最低完整对数为?|至少|完整[片对]数小于)([0-9]+)(?:个?完整|对|就整单)',line):
            check(int(n)==p['minimum'],loc+' 最低完整对数与计划冲突')
        counts={'一':1,'二':2,'两':2,'三':3,'四':4,'五':5,'六':6,'七':7,'八':8,'九':9,'十':10}
        for n in re.findall(r'每组(?:至少|最少)(?:须有|有|需有)?([一二两三四五六七八九十]|[0-9]+)(?:个)?(?:完整|有效)?对',line):
            check((counts[n] if n in counts else int(n))==p['minimum'],loc+' 最低完整对数与计划冲突')
        for u in re.findall(r'量纲(?:始终)?为([a-zA-ZμµΩ°%]+)(?=[。；，,]|$)',line):
            check(u==p['unit'],loc+' 量纲与计划冲突')
        if re.search('未舍入(?:的)?(?:平均[^。，；,]{0,5}量|均值)',line):
            check(not re.search('(?:从小到大|由小到大|升序)'if p['priority']=='max_mean'else
                  '(?:从大到小|由大到小|降序)',line),loc+' 复核优先次序')
        check(not re.search('均差从' +('小到大' if p['priority']=='max_mean'else '大到小'),line),
              loc+' 均差排序与计划冲突')
    missing_evidence(src,p)
    return refs

def collect(src,p):
    cols=p['fields'];plus,minus=p['subtract']
    codes={s for s in p['missing'] if type(s) is str}
    nums={Decimal(str(s))for s in p['missing']if type(s)is not str}
    records=[];by={};ident={};groups=[]
    with (src/p['file']).open(encoding='utf-8-sig',newline='')as f:
        reader=csv.reader(f,strict=True)
        header=next(reader,[])
        check(header and all(text(x)for x in header)and len(set(header))==len(header)and
              set(cols.values())<=set(header),p['file']+' 第1行表头缺失、重名或列名有误')
        for fields in reader:
            line=reader.line_num;loc=p['file']+' 第'+str(line)+'行'
            check(len(fields)==len(header)and all(t=='' or t.isprintable()for t in fields),loc+' 列数或字符异常')
            row=dict(zip(header,fields))
            e={k:row[name]for k,name in cols.items()}
            rid,g,s,t,v=(e[k] for k in ['id','group','subject','time','value'])
            check(all(text(a)for a in [rid,g,s,t]),loc+' 联合键缺失或有边缘空白')
            check(t in (plus,minus),loc+' 未定义时点 '+repr(t))
            check(e.get('units',p['unit'])==p['unit'],loc+' 单位有异 '+str(e.get('units')))
            pair=by.setdefault((g,s),{})
            current=dict(line=line,id=rid,group=g,subject=s,time=t,raw=v,unit=p['unit'])
            conflicts=[]
            for reason,prior in (('流水',ident.get(rid)),('组、对象、时点',pair.get(t))):
                if prior is None:continue
                first={k:prior[k]for k in current}
                msg=f"{reason}重复，第 {first['line']} 行流水 {first['id']!r} 与第 {line} 行流水 {rid!r}"
                issue=core.issue(p['file'],reason,msg,
                     '逐项核对原始登记与对象身份，不自动去重或改写。核准两个来源后重签原表并整单重跑。')
                issue['conflicts']=[first,current]
                conflicts.append(issue)
            if conflicts:raise core.Blocked(conflicts)
            ident[rid]=current
            if g not in groups:groups.append(g)
            value=None;why='文本缺测'
            if v not in codes:
                check(len(v)<=220 and core.DEC_RE.fullmatch(v),loc+' 读数未定义 '+repr(v))
                n=Decimal(v)
                check(abs(n.adjusted())<=120 and abs(n.as_tuple().exponent)<=250,loc+' 读数量级超出范围')
                if n in nums:why='数值缺测'
                else:value=F(n);why='有效'
            hit=dict(line=line,id=rid,group=g,subject=s,time=t,raw=v,unit=p['unit'],reason=why,value=value)
            pair[t]=hit;records.append(hit)
    check(by,'无记录可核对')
    return records,by,groups

def compute(p,records,by,groups):
    plus,minus=p['subtract'];rows=[];complete=defaultdict(list)
    missing=defaultdict(int);incomplete=defaultdict(int);count=defaultdict(int)
    for e in records:
        if e['value'] is None:missing[e['group']]+=1
        count[e['group']]+=1
    for (g,s),pair in by.items():
        left,right=(pair.get(t,{})for t in (plus,minus))
        bad=[t+'无记录' if not v else t+v['reason'] for t,v in ((plus,left),(minus,right)) if v.get('value') is None]
        for e in pair.values():e['action']='完整配对'if not bad else '排除整对'
        diff=None
        if bad:incomplete[g]+=1
        else:
            diff=left['value']-right['value'];complete[g].append(diff)
        rows.append(dict(group=g,subject=s,plus_time=plus,plus_line=left.get('line',''),plus_id=left.get('id',''),
                         plus_raw=left.get('raw',''),minus_time=minus,minus_line=right.get('line',''),
                         minus_id=right.get('id',''),minus_raw=right.get('raw',''),unit=p['unit'],
                         difference_exact='' if bad else str(diff),difference='' if bad else label(diff),
                         status='；'.join(bad)if bad else '完整配对'))
    failures=[f"{g} 完整对 {len(complete[g])} 小于最低 {p['minimum']}，不完整对象 {incomplete[g]}"for g in groups if len(complete[g])<p['minimum']]
    if failures:
        issues=[core.issue(p['file'],p['fields']['group'],'；'.join(failures),
               '补齐缺少的有效测次、重新签发原件后，从原始表核准。整单未发布统计、图和排序。')]
        issues[0].update(minimum=p['minimum'],records=len(records),objects=len(by),
            groups=[dict(group=g,n=len(complete[g]),subjects=len(complete[g])+incomplete[g],
                    records=count[g],missing=missing[g],absent=2*(len(complete[g])+incomplete[g])-count[g])
                    for g in groups],
            lines=[{k:v for k,v in e.items() if k!='value'} for e in records])
        raise core.Blocked(issues)
    stats={};audit={};mean=lambda vs:sum(vs,F(0))/len(vs)
    for g in groups:
        a=complete[g];n=len(a);m=mean(a);sd=None;variance=None
        if n>1:
            variance=sum(((x-m)**2 for x in a),F(0))/(n-1)
            check(variance==(sum(x*x for x in a)-n*m*m)/(n-1),'平方和复核失败')
            with localcontext()as ctx:
                ctx.prec=42;sd=dec(variance).sqrt()
        stats[g]=dict(group=g,n=n,mean=dec(m),sd=sd)
        audit[g]=dict(records=count[g],missing=missing[g],incomplete=incomplete[g],subjects=n+incomplete[g],
                      n=n,mean_exact=str(m),variance_exact=None if variance is None else str(variance),
                      absent=2*(n+incomplete[g])-count[g])
    order=lambda g:F(audit[g]['mean_exact'])
    ordered=sorted(groups,key=order,reverse=p['priority']=='max_mean')
    check(len({label(order(g))for g in groups})==len({order(g)for g in groups}),'均差显示精度不足，核对原值')
    for i,g in enumerate(ordered):
        if not i or order(g)!=order(ordered[i-1]):rank=i+1
        audit[g]['rank']=rank
    check_total=defaultdict(F)
    for e in records:
        if e['action']=='完整配对':
            w=F(1 if e['time']==plus else -1,len(complete[e['group']]))
            check_total[e['group']]+=e['value']*w
        else:w=F(0)
        e['coefficient']=str(w)
    check(all(check_total[g]==order(g) for g in groups),'按原流水回算均差不符')
    return rows,[stats[g]for g in ordered],audit

def plot(path,p,stats,groups):
    a,b=p['subtract'];caption=f'{a} − {b}'
    unit=p['unit']
    cfg=core.prepare_labels(stats,{'category':p['fields']['group'],'metric':caption,'unit':unit})
    check(not cfg['subs'],'图件缺字或符号，需补字体')
    import matplotlib.pyplot as plt
    from matplotlib.ticker import MaxNLocator, ScalarFormatter
    n=len(stats)
    check(1<=n<=30,'单页最多展示30组，改用授权的多页安排')
    with warnings.catch_warnings(),plt.rc_context({'text.parse_math':False,'axes.unicode_minus':False}):
        warnings.filterwarnings('error',message='Glyph .* missing.*')
        fig=plt.figure(figsize=(10.5,2.00+n*.62),dpi=150,facecolor='white')
        try:
            h=fig.get_figheight();ax=fig.add_axes([.245,.76/h,.55,n*.62/h])
            ax.set_ylim(n-.5,-.5)
            ax.axvline(0,color='#546879',lw=1.2,linestyle='--',zorder=2)
            fig.text(.036,1-.32/h,'同一对象的配对变化',fontsize=16,color='#15344a',weight='bold',va='center')
            fig.text(.036,1-.68/h,caption+'  ('+unit+')     |     ◆  均差     横线  ±1 样本标准差     虚线  零变化',fontsize=11,color='#234f62',va='center')
            fig.text(.824,1-1.12/h,'均差   /   标准差',fontsize=10,color='#536979',va='center')
            ax.spines[['left','right','top']].set_visible(False)
            ax.spines['bottom'].set_color('#94afbc')
            ax.set_axisbelow(True)
            ax.grid(axis='x',color='#e8eff1',lw=.7)
            ax.xaxis.set_major_locator(MaxNLocator(nbins=6))
            fmt=ScalarFormatter(useOffset=False);fmt.set_powerlimits((-4,5))
            ax.xaxis.set_major_formatter(fmt)
            ax.set_xlabel(caption+'  ('+unit+')',labelpad=8)
            labels=[];ends=[];means=set();items=[]
            check_labels=list(fig.texts)
            for i,s in enumerate(stats):
                g=s['group'];m=float(s['mean']);sd=s['sd'];size=None if sd is None else float(sd)
                check(math.isfinite(m)and (size is None or math.isfinite(size)),'数值超出绘图范围')
                check((not sd) or (m-size<m<m+size),'误差线精度不足，需另行核准显示方案')
                labels.append(f'{g}   n={s["n"]}')
                means.add(m)
                ax.errorbar(m,i,xerr=size,fmt='D',markersize=7,color='#006b70',ecolor='#277c88',
                            elinewidth=2,capsize=5,capthick=1.5,zorder=4)
                ends.extend([m-(size or 0),m+(size or 0)])
                sdtext='未定义'if sd is None else f'{size:.6g}'
                check_labels.append(ax.text(1.05,i,f'{m:.6g}  /  '+sdtext,transform=ax.get_yaxis_transform(),
                    fontsize=10,color='#193e50',va='center'))
                items.append((g,m,size,i))
            check(len(means)==len({g['mean_exact']for g in groups.values()})==len({f'{m:.6g}'for m in means}),'图上均值合并，需调整表示')
            ax.set_yticks(range(n),labels)
            ax.tick_params(axis='y',length=0,pad=9,colors='#23465a',labelsize=11)
            low=min([0,*ends]);high=max([0,*ends]);pad=(high-low)*.1 or 1
            ax.set_xlim(low-pad,high+pad)
            fig.canvas.draw();renderer=fig.canvas.get_renderer()
            for obj in check_labels+ax.get_yticklabels()+[ax.xaxis.label]:
                r=obj.get_window_extent(renderer)
                check(fig.bbox.contains(r.x0,r.y0) and fig.bbox.contains(r.x1,r.y1),'图文越界，需核准长标签')
            ticks=[t.get_window_extent(renderer) for t in ax.get_xticklabels() if t.get_visible()]
            check(not any(a.overlaps(b)for a,b in zip(ticks,ticks[1:])),'横轴读数重叠')
            height=fig.canvas.get_width_height()[1]
            def pixel(x,y):
                a,b=ax.transData.transform((x,y))
                return [round(float(a),3),round(height-float(b),3)]
            info=dict(size=list(fig.canvas.get_width_height()),zero_x=pixel(0,0)[0],
                      scale=[float(t)for t in ax.get_xlim()],box=list(map(float,ax.bbox.bounds)),
                      rows=[dict(group=g,mean=pixel(m,i),ends=[]if sd is None else
                             [pixel(m-sd,i),pixel(m+sd,i)])for g,m,sd,i in items])
            fig.savefig(path,dpi=fig.dpi,metadata={'Software':'paired analysis'})
        finally:
            plt.close(fig)
    return info

def export(src,d,case,hashes,p,names):
    check(p['case_id']==case['case_id'],'任务编号变化')
    refs=read_evidence(src,p,hashes)
    records,by,groups=collect(src,p)
    subjects,stats,review=compute(p,records,by,groups)
    a,b=p['subtract'];ascending=p['priority']=='min_mean'
    check(all('\n' not in name for name in names.values()),'路径含换行')
    replay=Path(names['script']).parent
    check(not any(q==replay/'pair.py' or replay/'pair.py' in q.parents for q in map(Path,names.values())),
          '重放目录路径冲突')
    for name in names.values():(d/name).parent.mkdir(parents=True,exist_ok=True)
    def save_table(which,rows):
        cols=[k for k in rows[0]if k!='value']
        path=d/names[which]
        path.write_bytes(core.csv_bytes(cols,[[v[k]for k in cols]for v in rows]))
        with path.open(encoding='utf-8',newline='')as stream:
            check(list(csv.DictReader(stream))==[{k:str(v[k])for k in cols}for v in rows],which+' 文件回读不符')
    save_table('trace',records);save_table('subjects',subjects)
    (d/names['stats']).write_bytes(core.stats_json_bytes(stats))
    info=plot(d/names['figure'],p,stats,review)
    n=sum(s['n']for s in stats)
    missing=sum(t['value']is None for t in records)
    absent=2*len(subjects)-len(records)
    used=2*n
    def safe(t):
        from html import escape
        return re.sub(r'([\\\[\]*_|\x60])',r'\\\1',escape(str(t)))
    report=['# 同一对象两次测量的变化','',
        f"按组和对象原编号对齐，每对先算 **{safe(a)} 减 {safe(b)}**，单位为 {safe(p['unit'])}。完整对等权，按未舍入均差"+('升序'if ascending else'降序')+'排列，同值同名次。',
        f"读取 {safe(p['file'])} 共 {len(records)} 行，涉及 {len(subjects)} 个组内对象。完整 {n} 对共 {used} 行。不完整 {len(subjects)-n} 个对象，缺测 {missing} 行、缺行 {absent} 个时点，另有 {len(records)-used-missing} 行有效但未配齐。未填零或插补。",
        f"每组至少 {p['minimum']} 对。样本标准差使用 n−1 作分母，一对时不定义。图中菱形是均差，横线为均差加减一个样本标准差。零线是两端相同。结果仅用于本批描述，不表示显著性、因果关系或总体效应。",
        '',f"按原文识别的缺测码为 {'、'.join('空串' if v=='' else '「'+safe(v)+'」' for v in p['missing']if type(v)is str)or'无'}。按数值等价识别的缺测码为 {'、'.join(str(v)for v in p['missing']if type(v)is not str)or'无'}。其余有限读数按原值计算。",
        '','|顺位|组|原始行|完整对 / 对象|均差|样本标准差|','|---:|---|---:|---:|---:|---:|']
    for s in stats:
        g=s['group'];q=review[g]
        report.append(f"|{q['rank']}|{safe(g)}|{q['records']}|{s['n']} / {q['subjects']}|{label(s['mean'])}|{label(s['sd'])}|")
    report+=['','排在首位的组为 '+'、'.join(safe(g)for g in review if review[g]['rank']==1)+'。','',
             '## 口径复核','',
             '两端须同组同号。未配齐的读数不进入均差，不能用两端各自的总体均值差代替。']
    for s in stats:
        g=s['group'];q=review[g]
        report.append(f"- {safe(g)} 有 {q['incomplete']} 个未配齐对象，已登记但缺测 {q['missing']} 行，未登记 {q['absent']} 个时点。")
    import os
    def link(k):
        from urllib.parse import quote
        return quote(os.path.relpath(names[k],Path(names['report']).parent))
    report+=['',f"![成对均差及样本标准差]({link('figure')})",'',
        f"[原值和带符号的计算系数]({link('trace')}) · [配对与排除原因]({link('subjects')}) · [统计表]({link('stats')}) · [核查与引用]({link('qa')})",
        '',"在原输入目录不变的条件下重放，输出需指向新空目录。",'',
        '    python3 -B '+names['script']+' --input /input --out /app/work/rechecked','']
    (d/names['report']).write_text('\n'.join(report),encoding='utf-8')
    for key in ['pair.py','run.py','table.py']:
        (d/replay/key).write_bytes(Path(__file__).with_name(key).read_bytes())
    (d/replay/'plan.json').write_bytes(core.json_bytes(p))
    qa=dict(unit=p['unit'],subtract=p['subtract'],fields=p['fields'],minimum=p['minimum'],priority=p['priority'],
        records=len(records),objects=len(subjects),pairs=n,missing_rows=missing,absent_slots=absent,
        incomplete_subjects=len(subjects)-n,unmatched_valid_rows=len(records)-used-missing,
        groups=review,chart=info,ordered=[s['group']for s in stats],evidence=refs,
        input_sha256=hashes,checks=['unique observation id','unique group + subject + occasion',
        'signed weights recover mean','sum of squares recovers variance','CSV round trip'])
    qa['files']={f.relative_to(d).as_posix():core.sha256_file(f)[1]for f in sorted(d.rglob('*'))if f.is_file()}
    (d/names['qa']).write_bytes(core.json_bytes(qa))
    return [f"清点 {len(records)} 行，按原编号、组、时点核实唯一性及原单位。",
            f"{len(subjects)} 个对象中保留 {n} 对，逐行记录未配齐及缺测依据。",
            f"先算 {a} 减 {b}，各对等权。按原始行带正负系数重算，复核均差和样本方差。",
            "输出分组统计、零线图、报告、源行及脱包重放程序。"]
