"""Grouped descriptive summaries of several columns of a signed SQLite table.

No free-form SQL, implicit joins, case-specific constants, selection or deletion.
Read the order and dictionary before writing the plan. See survey.md.
"""
import argparse, json, math, re, shutil, sys, tempfile, warnings
from pathlib import Path
from collections import defaultdict
from contextlib import closing
from decimal import Decimal, localcontext
from fractions import Fraction as Q
from table import load, snapshot, connect, schemas, digest, require, word, is_db
from run import quote_ident as quote, DEC_RE

def dump(p,x):
    p.write_text(json.dumps(x,ensure_ascii=False,allow_nan=False,indent=2)+'\n',encoding='utf-8')

def decimal(x):
    raw=str(x)
    require(len(raw)<96 and DEC_RE.fullmatch(raw),'须为明确的十进制值')
    v=Decimal(raw)
    require(v.is_finite() and abs(v.adjusted())<=140,'读数超出可显示范围')
    return Q(v)

def cell(v):
    return json.dumps(v,ensure_ascii=False,allow_nan=False)

def number(q):
    if q is None:return None
    v=float(q)
    require(math.isfinite(v) and (not q or v!=0),'显示精度不足，核对量尺')
    return v

def fmt(x):
    return '未定义' if x is None else format(x,'.10g')

def valid_id(x):
    return type(x)is int or type(x)is str and word(x) and x.isprintable()

def rules(src,p,case,hashes):
    require(set(p)-{'identity','context'}=={'case_id','sources','file','table','key','source','group','levels','metrics','evidence'},
            '计划有缺项或额外设置，核对 survey.md')
    require(p['case_id']==case['case_id'] and p['sources']==hashes,'复核工单号及全部来源版本')
    require(p['file'] in hashes and is_db(src/p['file']),'待核 SQLite 主文件')
    require(not any(Path(str(src/p['file'])+s).exists()for s in ('-wal','-shm','-journal')),
            '只接受已签发的单文件静态快照')
    ev=p['evidence']
    require(isinstance(ev,dict)and 'task.md'in ev and len(ev)>=2,'须引用任务书与字典')
    citations=[]
    for name,lines in ev.items():
        require(name in hashes and name.endswith(('.md','.txt'))and type(lines)is list and lines,
                '核对原文文件和引用')
        raw=(src/name).read_text(encoding='utf-8-sig').splitlines()
        for i in lines:
            require(type(i)is int and 1<=i<=len(raw)and raw[i-1].strip(),f'{name} 第 {i} 行无内容')
            citations.append(dict(file=name,line=i,text=raw[i-1]))
    opts=p.get('identity',{})
    require(isinstance(opts,dict)and set(opts)<={'key_type','source_range','source_min'},'核对标识列要求')
    if 'source_min'in opts:
        require(type(opts['source_min'])is int and 'source_range'not in opts,'来源下界须为整数，不能同时要求连续')
    if 'source_range'in opts:
        limits=opts['source_range']
        require(type(limits)is list and len(limits)==2 and all(type(t)is int for t in limits)
                and limits[0]<=limits[1],'须提供来源号首末整数，包含端点')
        for cite in citations:
            for lo,hi in re.findall(r'覆盖\s*([0-9]+)\s*至\s*([0-9]+)',cite['text']):
                require(limits==[int(lo),int(hi)],'来源号范围与核准引文相反')
    require(opts.get('key_type','text')in ('integer','text'),'核对记录编号类型')
    levels=p['levels']
    require(type(levels)is list and 1<=len(levels)<=15 and all(valid_id(t)and type(t)==type(levels[0])for t in levels)
            and len(set(levels))==len(levels),'分组值须为同型文本或整数，且不重复')
    cols=[p[x]for x in ('key','source','group')]
    require(type(p['metrics'])is list and 1<=len(p['metrics'])<=12,'须指定 1 至 12 个指标')
    context=p.get('context',[])
    require(type(context)is list and len(context)<=15,'核准随行字段清单')
    for c in context:
        require(type(c)is dict and 'column'in c and not set(c)-{'column','allowed'},'随行字段只支持非空文本及可选枚举')
        if 'allowed'in c:
            vals=c['allowed']
            require(type(vals)is list and vals and all(type(a)is str and valid_id(a)for a in vals)and len(set(vals))==len(vals),'核准不重复的可用文本值')
        cols.append(c['column'])
    units=[]
    for m in p['metrics']:
        require(type(m)is dict and set(m)-{'direction','minimum','format','show_range'}in ({'column','unit','missing'},{'column','unit','missing','unit_column'})
                and word(m['unit'])and m['unit'].isprintable() and type(m['missing'])is list,
                '逐项核对指标、单位与缺测码')
        require(type(m.get('minimum',0))is int and m.get('minimum',0)>=0,'有效数门槛为非负整数')
        require(m.get('format','auto')in ('auto','decimal_text'),'格式应为 auto 或 decimal_text')
        if m.get('format')=='decimal_text':require(all(type(z)is str for z in m['missing']),'原文缺测码必须为文本')
        if 'direction'in m:require(word(m['direction']) and m['direction'].isprintable(),'核准读数方向')
        require(type(m.get('show_range',False))is bool,'量程显示选项应为布尔值')
        cols.append(m['column'])
        if 'unit_column'in m:units.append(m['unit_column'])
        for x in m['missing']:
            require(x is None or type(x)in (int,float,str),'缺测码类型不受支持')
            if type(x)in (int,float):decimal(x)
    require(all(word(c)and c.isprintable()for c in cols+units+[p['table']])and
            len(set(cols))==len(cols)and not set(cols)&set(units),'字段名不全或一列多用')
    return cols+list(dict.fromkeys(units)),citations

def read_rows(db,p,cols):
    t=p['table'];available=schemas(db)
    require(t in available,'找不到指定原生表 '+t)
    names=available[t]
    require(not {n.lower()for n in names}&{'rowid','_rowid_','oid'},'原表含遮蔽 rowid 的列')
    require(set(cols)<=set(names),'查无字段 '+str(sorted(set(cols)-set(names))))
    desc=[r for r in db.execute('PRAGMA table_list') if r[0]=='main' and r[1]==t and r[2]=='table']
    require(len(desc)==1,'必须是可核准的物理表')
    without=bool(desc[0][4])
    if without:
        pk=[r[1] for r in db.execute('PRAGMA table_info('+quote(t)+')') if r[5]]
        require(pk==[p['key']], '无 rowid 时，登记号须是原表唯一的单列主键')
        sql='SELECT '+', '.join(map(quote,cols))+' FROM main.'+quote(t)+' ORDER BY '+quote(p['key'])
    else:
        sql='SELECT rowid, '+', '.join(map(quote,cols))+' FROM main.'+quote(t)+' ORDER BY rowid'
    opts=p.get('identity',{})
    limits=opts.get('source_range')
    total=db.execute('SELECT COUNT(*) FROM main.'+quote(t)).fetchone()[0]
    keys={};sources={};records=[];bags=defaultdict(list)
    seen=[];issues=[];valid_sources=set()
    def record(text):
        issues.append(text)
    for row in db.execute(sql):
        if without:rid=None
        else:rid,*row=row
        raw=dict(zip(cols,row))
        k=p['key'];z=p['source'];g=raw[p['group']]
        anchor='原表主键' if without else f'rowid={rid}'
        loc=f"{p['file']} · {t} · {anchor} · {k}={raw[k]!r} · {z}={raw[z]!r} · {p['group']}={g!r}"
        if 'key_type'in opts:
            kind=int if opts['key_type']=='integer'else str
            if type(raw[k])is not kind:record(loc+' 记录编号类型不符')
        if 'source_min'in opts and (type(raw[z])is not int or raw[z]<opts['source_min']):
            record(loc+f" {z} 应为不低于 {opts['source_min']} 的整数")
        for c in p.get('context',[]):
            field=c['column'];w=raw[field]
            if type(w)is not str or not valid_id(w) or ('allowed'in c and w not in c['allowed']):
                record(loc+f' {field}={w!r} 与字典不符')
        if limits:
            if type(raw[z])is not int or not limits[0]<=raw[z]<=limits[1]:
                record(loc+f' 来源号应为整数且在 {limits} 内')
            else:valid_sources.add(raw[z])
        for role,index in [('key',keys),('source',sources)]:
            name=p[role];v=raw[name]
            if not valid_id(v):record(loc+' '+name+' 编号不可用')
            elif v in index:record(loc+f' {name} 与 {index[v]} 重复')
            else:
                if index and type(v)!=type(next(iter(index))):record(loc+' '+name+' 编号类型变化')
                index[v]=loc
        if type(g)!=type(p['levels'][0])or g not in p['levels']:record(loc+' 未声明组别')
        seen.append((rid,raw,g,loc))
    if limits:
        lo,hi=limits
        if len(valid_sources)!=hi-lo+1:
            gaps=[]
            for i in range(lo,hi+1):
                if i not in valid_sources:gaps.append(i)
                if len(gaps)==10:break
            record(f"{p['source']} 应完整覆盖 {lo} 至 {hi}，共缺 {hi-lo+1-len(valid_sources)} 号，前十个以内的缺号为 {gaps}。请核对原件。")
    if issues:raise ValueError(f"{t} 全表 {total} 行，{len(issues)} 项标识或组别问题。"+'。'.join(issues[:8]))
    for rid,raw,g,loc in seen:
        loc+=f' · 全表 {total} 行'
        for m in p['metrics']:
            name=m['column'];v=raw[name];u=m.get('unit_column')
            if u:require(raw[u]==m['unit'],loc+f' {u}={raw[u]!r} 与 {name} 规定单位 {m["unit"]} 不符')
            missing=any(type(v)==type(a)and a==v for a in m['missing'] if a is None or type(a)is str)
            value=None
            if not missing:
                if m.get('format')=='decimal_text':
                    require(type(v)is str and re.fullmatch(r'[+-]?[0-9]+(?:\.[0-9]+)?',v),
                            loc+f' {name}={v!r} 须为完整十进制原串或指定缺测码')
                try:value=decimal(v)
                except (TypeError,ValueError,ArithmeticError):
                    raise ValueError(loc+f' {name}={v!r} 不是允许的读数或缺测码')from None
                if any(value==decimal(a)for a in m['missing']if type(a)in(int,float)):value=None
            if value is not None:bags[g,name].append(value)
            records.append(dict(rowid=rid,key=raw[p['key']],source=raw[p['source']],group=g,column=name,
                                unit=m['unit'],raw=v,value=value))
            if without:records[-1].pop('rowid')
            if p.get('context'):records[-1]['context']={c['column']:raw[c['column']]for c in p['context']}
    require(keys,'原表为空，须复核来源')
    require(len(keys)==db.execute('SELECT COUNT(*) FROM main.'+quote(t)).fetchone()[0],'读取不完整')
    counts=[];short=[]
    for g in p['levels']:
        for m in p['metrics']:
            name=m['column'];n=len(bags[g,name]);need=m.get('minimum',0)
            counts.append(dict(group=g,column=name,n=n,minimum=need))
            if n<need:short.append(counts[-1])
    if short:
        raise TooFew(t,counts,short)
    return sql,records,bags

class TooFew(ValueError):
    def __init__(self,table,counts,short):
        super().__init__(table+' 有效数不足。'+cell(short))
        self.counts=counts
        self.short=short


def summarize(p,records,bags):
    stats=[]
    for m in p['metrics']:
        name=m['column']
        for g in p['levels']:
            vals=sorted(bags[g,name]);n=len(vals)
            rows=[r for r in records if r['column']==name and r['group']==g]
            require(rows,f'{name} 缺少已声明组 {g} 的原始记录')
            require(n==sum(r['value']is not None for r in rows),'分母不一致')
            def quant(i):
                j,r=divmod((n-1)*i,4)
                return vals[j]+(vals[j+1]-vals[j])*r/4 if r else vals[j]
            mean=sd=q1=q2=q3=low=high=None
            if n:
                mean=sum(vals,Q())/n
                if n>1:
                    var=sum((v-mean)**2 for v in vals)/(n-1)
                    require(var==(sum(v*v for v in vals)-n*mean*mean)/(n-1),'方差复算不一致')
                    with localcontext()as ctx:
                        ctx.prec=45;sd=(Decimal(var.numerator)/Decimal(var.denominator)).sqrt()
                q1,q2,q3=[quant(i) for i in (1,2,3)]
                low,high=q1-(q3-q1)*Q(3,2),q3+(q3-q1)*Q(3,2)
            flags=[]
            for r in rows:
                v=r.pop('value')
                r['included']=v is not None
                r['flagged']=v is not None and (v<low or v>high)
                r['reason']='字典缺测'if v is None else '界外标记，仍计入' if r['flagged']else '有效，计入'
                if r['flagged']:flags.append(r['source'])
            stats.append(dict(column=name,unit=m['unit'],group=g,n=n,missing=len(rows)-n,
                        mean=number(mean),sd=number(sd),q1=number(q1),median=number(q2),q3=number(q3),
                        low=number(low),high=number(high),flagged_sources=flags))
            if m.get('direction'):stats[-1]['direction']=m['direction']
            stats[-1]['total']=len(rows)
            if m.get('show_range'):
                stats[-1]['range']=[number(vals[0]),number(vals[-1])] if n else []
    return stats

def chart(d,i,rows):
    import matplotlib
    matplotlib.use('Agg')
    from matplotlib import pyplot as plt,font_manager as fm
    warnings.filterwarnings('error',message='Glyph .* missing from .*font.*')
    name=rows[0]['column'];u=rows[0]['unit']
    opts=sorted({f.name for f in fm.fontManager.ttflist if re.search('Noto Sans CJK|Source Han Sans|WenQuanYi|SimHei|PingFang',f.name)})
    require(opts,'缺少中文字库，核对系统环境')
    plt.rcParams.update({'font.family':[opts[0],'DejaVu Sans'],'text.parse_math':False,'axes.unicode_minus':False})
    h=220+85*len(rows);fig=plt.figure(figsize=(12,h/100),dpi=100)
    ax=fig.add_axes([.235,94/h,.495,1-196/h])
    labels=[];bound=[0.]
    for r in rows:
        labels.append(f"{r['group']}    n={r['n']}")
        if r['n']:
            a=r['mean'];b=r['sd']or 0
            bound.extend([a-b,a+b])
            bound.extend(r.get('range',[]))
    extent=max(bound)-min(bound);pad=.075*(extent or 1)
    ax.set_xlim(min(bound)-pad,max(bound)+pad);ax.set_ylim(len(rows)-.5,-.5)
    ax.set_yticks(range(len(rows)),labels,fontsize=11)
    ax.spines[['top','right','left']].set_visible(False)
    ax.spines['bottom'].set_color('#9aadbf')
    ax.tick_params(axis='y',length=0,pad=16);ax.tick_params(colors='#263c50')
    ax.grid(axis='x',color='#dce5ea',linewidth=.8)
    ax.set_axisbelow(True)
    ax.axvline(0,color='#526a82',linestyle='--',lw=1.1)
    ax.set_xlabel(f"{name} ({u})",labelpad=12,fontsize=11)
    fig.text(.035,1-38/h,name+'    /    '+rows[0].get('direction','各组读数'),fontsize=17,weight='bold',color='#113d58')
    key='菱形为均值，横线为均值 ± 1 个样本标准差，虚线为零。界外值保留。'
    if 'range'in rows[0]:key='菱形与横线为均值 ± 1 个样本标准差，虚线为零。橙线为全部有效读数的最小至最大值。'
    legend=fig.text(.035,1-70/h,key,fontsize=11,color='#304e65')
    fig.text(.77,1-70/h,'均值',fontsize=11,color='#304e65')
    fig.text(.886,1-70/h,'样本标准差',fontsize=11,color='#304e65')
    shapes=[]
    for j,r in enumerate(rows):
        a=r['mean'];b=r['sd']
        if a is not None:
            if b is not None and b>0:
                require(abs(ax.transData.transform((a+b,j))[0]-ax.transData.transform((a-b,j))[0])>=2,
                        name+' 误差线小于可读尺度，核查量尺及显示要求')
            if r.get('range'):
                ax.plot(r['range'], [j+.215]*2,color='#b45418',lw=1.6,marker='o',ms=4.7,zorder=2.5)
            ax.errorbar(a,j,xerr=b,fmt='D',color='#006e78',ms=8,capsize=6,lw=2.3,capthick=2,zorder=3)
        y=ax.transData.transform((0,j))[1]
        for cx,val in [(.77,a),(.886,b)]:
            fig.text(cx,y/h,'未定义' if val is None else format(val,'.6g'),fontsize=11,color='#12354a',va='center')
        xy=lambda x:round(ax.transData.transform((x,j))[0],6)
        shapes.append(dict(group=r['group'],y=round(h-y,6),middle=xy(a)if a is not None else None,
                           ends=[xy(a-b),xy(a+b)]if b is not None else None))
    fig.canvas.draw();rend=fig.canvas.get_renderer()
    require(legend.get_window_extent(rend).x1+10<fig.texts[2].get_window_extent(rend).x0,name+' 图例与表头冲突')
    for left,right in zip(fig.texts[4::2],fig.texts[5::2]):
        require(left.get_window_extent(rend).x1+4<right.get_window_extent(rend).x0,name+' 读数相邻列距离不足')
    for t in fig.texts+ax.get_xticklabels()+ax.get_yticklabels()+[ax.xaxis.label]:
        if not t.get_visible()or not t.get_text():continue
        box=t.get_window_extent(rend)
        if t in ax.get_xticklabels() and not ax.get_xlim()[0]<=t.get_position()[0]<=ax.get_xlim()[1]:continue
        require(min(box.x0,box.y0,1200-box.x1,h-box.y1)>2,name+' 文字超界，需调整布局')
    f=f'figure-{i}.png';fig.savefig(d/f,dpi=100);plt.close(fig)
    return dict(path=f,unit=u,column=name,zero=xy(0),points=shapes)

def audit(src,d,p,cols):
    """Reread persisted results in key order, not through the extraction cursor."""
    from statistics import quantiles
    by_cell={}
    for line in (d/'trace.jsonl').read_text(encoding='utf-8').splitlines():
        rec=json.loads(line)
        tag=rec['key'],rec['column']
        require(tag not in by_cell,'原行追踪重复')
        by_cell[tag]=rec
    groups=defaultdict(list)
    sql=('SELECT '+', '.join(map(quote,cols))+' FROM main.'+quote(p['table'])+
         ' ORDER BY '+quote(p['key'])+' DESC')
    with closing(connect(src/p['file'])) as db:
        for data in db.execute(sql):
            raw=dict(zip(cols,data))
            key=raw[p['key']]
            for m in p['metrics']:
                col=m['column']
                at=f'{p["table"]} · {p["key"]}={key!r} · {col}'
                r=by_cell.pop((key,col),None)
                require(r is not None,at+' 缺少去留记录')
                value=raw[col]
                group=raw[p['group']]
                sid=raw[p['source']]
                unit=raw[m['unit_column']] if m.get('unit_column') else m['unit']
                require(cell([sid,key,group,value,unit])==cell([r[n] for n in ('source','key','group','raw','unit')]),
                        at+' 原值、标识、组别或量纲不一致')
                missing=any(a is None and value is None or isinstance(a,str) and a==value for a in m['missing'])
                x=None if missing else Q(Decimal(str(value)))
                if x is not None and any(x==Q(str(a)) for a in m['missing'] if type(a) in (int,float)):
                    x=None
                require(r['included']==(x is not None),at+' 去留与字典不一致')
                groups[group,col].append((sid,x,r['flagged']))
    require(not by_cell,'去留记录存在无来源项目')
    checks=[]
    for s in load(d/'stats.json'):
        g,col=s['group'],s['column']
        lines=groups.pop((g,col))
        xs=[x for _,x,_ in lines if x is not None]
        n=len(xs)
        centre=sum(xs,Q())/n if n else None
        var=(sum(x*x for x in xs)-n*centre**2)/(n-1) if n>1 else None
        spread=math.sqrt(float(var)) if var is not None else None
        qs=quantiles(xs,n=4,method='inclusive') if n>1 else [centre]*3
        fence=(qs[2]-qs[0])*Q(3,2) if n else None
        flagged=[sid for sid,x,_ in lines if x is not None and not qs[0]-fence<=x<=qs[2]+fence]
        require(s['n']==n and s['total']==len(lines) and s['missing']==len(lines)-n
                and [s[k] for k in ('mean','q1','median','q3')]==list(map(number,[centre,*qs]))
                and (s['sd'] is None if spread is None else math.isclose(spread,s['sd'],rel_tol=1e-12))
                and set(s['flagged_sources'])==set(flagged)=={i for i,_,b in lines if b},
                f'{g} · {col} 分母、统计或标记与原件不一致')
        checks.append(dict(group=g,column=col,unit=s['unit'],n=n,weight=str(Q(1,n)) if n else None,
                           mean_exact=str(centre) if n else None,
                           included=[i for i,x,_ in lines if x is not None],
                           excluded=[i for i,x,_ in lines if x is None],flagged=flagged))
    require(not groups,'统计遗漏了原始组别或指标')
    dump(d/'audit.json',dict(sql=sql,verified=checks))

def build(src,d,plan,case,hashes):
    cols,cites=rules(src,plan,case,hashes)
    from table import check_counting_basis
    weight_checks=check_counting_basis(src,"records",set(plan["evidence"])|({"dictionary.md"} & hashes.keys()))
    with closing(connect(src/plan['file']))as db:
        sql,records,bags=read_rows(db,plan,cols)
    stats=summarize(plan,records,bags)
    dump(d/'stats.json',stats)
    with (d/'trace.jsonl').open('w',encoding='utf-8')as f:
        for r in records:f.write(cell(r)+'\n')
    audit(src,d,plan,cols)
    facts=dict(database=plan['file'],table=plan['table'],sql=sql,key=plan['key'],source=plan['source'],
        group=plan['group'],evidence=cites,basis_checks=weight_checks,row_count=len(records)//len(plan['metrics']),inputs=hashes)
    dump(d/'source.json',facts)
    lines=['# 分组读数核查','','来源与列含义依本单字典，原文和清单摘要见 source.json。','数据库 '+plan['file']+'，表 '+plan['table']+'。每行一票，共 '+str(facts['row_count'])+
           ' 行。按 '+plan['group']+' 分组，'+plan['key']+' 为记录号，'+plan['source']+' 为原始来源号，两者分别核对唯一性。相同测值不合并。',
           '各指标分别核对缺测，无效读数只退出本指标分母。样本标准差除以 n−1 后开方，少于两条时不报。四分位数在从零开始的 (n−1)p 位置线性插值，低于 Q1−1.5×IQR 或高于 Q3+1.5×IQR 只标记，等于边界不标记。所有界外值仍参与统计。均值图中的误差线表示离散程度。','']
    if plan.get('context'):
        lines+=['随行原文（'+ '、'.join(c['column']for c in plan['context'])+'）只反映原始登记。保留全部原值，与本次统计标记相互独立，不用于合并、覆盖或剔除记录。','']
    figures=[]
    for i,m in enumerate(plan['metrics'],1):
        rs=[r for r in stats if r['column']==m['column']]
        fig=chart(d,i,rs);figures.append(fig)
        lines+=['## '+m['column']+'（'+m['unit']+'）',m.get('direction',''),'','|组别|登记|有效|缺测|均值|样本标准差|Q1|中位数|Q3|下界|上界|界外数|',
                '|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|']
        for r in rs:
            g=str(r['group']).replace('|','&#124;')
            lines+=['|'+'|'.join([g,str(r['total']),str(r['n']),str(r['missing'])]+[fmt(r[t])for t in
                   ('mean','sd','q1','median','q3','low','high')]+[str(len(r['flagged_sources']))])+'|']
        if m.get('show_range'):
            lines+=['','橙线为原始有效读数范围，包含界外观测。']
            for t in rs:
                if t['range']:lines.append(str(t['group'])+' 为 '+fmt(t['range'][0])+' 至 '+fmt(t['range'][1])+' '+m['unit']+'。')
        defined=[r for r in rs if r['n']]
        if defined:
            lo=min(r['mean']for r in defined);hi=max(r['mean']for r in defined)
            members=lambda x:'、'.join(str(r['group'])for r in defined if r['mean']==x)
            lines+=['', f"本表组均值范围为 {fmt(lo)} 至 {fmt(hi)} {m['unit']}，最低为 {members(lo)}，最高为 {members(hi)}。" if hi>lo else f"已定义的组均值均为 {fmt(lo)} {m['unit']}。"]
        else:lines+=['','各组均无有效读数，不比较。']
        lines+=['','![分组读数]('+fig['path']+')','']
        for r in rs:
            if r['flagged_sources']:lines.append(str(r['group'])+' 的界外记录来源号为 '+cell(r['flagged_sources'])+'。')
        lines.append('')
    command='python3 -B replay/survey.py replay/plan.json --input /input --out /app/output'
    lines+=['仅描述这些记录，不据此判断因果或统计显著性。数值按数据库已保存的精度计算。原始行、未计入理由和异常标记见 trace.jsonl，查询及口径依据见 source.json，分组明细见 stats.json。按原始记录号重查的各列分母、来源与均值权重见 audit.json。',
            '','从交付目录执行下列命令。原件放在 /input，另备空输出目录 /app/output。依赖 Python 3.11、Matplotlib 与系统中文字库。','','~~~sh',command,'~~~']
    (d/'report.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    rp=d/'replay';rp.mkdir()
    for n in ['survey.py','table.py','run.py']:shutil.copyfile(Path(__file__).with_name(n),rp/n)
    dump(rp/'plan.json',plan)
    checkfiles={str(f.relative_to(d)):digest(f)for f in sorted(d.rglob('*'))if f.is_file()}
    require(snapshot(src)==hashes and load(d/'stats.json')==stats,'重读核验不一致')
    dump(d/'qa.json',dict(charts=figures,files=checkfiles,command=command))
    return dict(status='complete',report='report.md',stats='stats.json',trace='trace.jsonl',sql='source.json',
                qa='qa.json',audit='audit.json',script='replay/survey.py',figures=[c['path'] for c in figures])

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('plan',type=Path)
    ap.add_argument('--input',type=Path,default=Path('/input'))
    ap.add_argument('--out',type=Path,default=Path('/app/output'))
    a=ap.parse_args();src=a.input.resolve();out=a.out.resolve()
    require(src!=out and src not in out.parents and out not in src.parents,'输入和成品必须分开')
    out.mkdir(exist_ok=True,parents=True);require(not any(out.iterdir()),'成品目录须为空')
    r=dict(case_id='',status='blocked',sources={},uncertainty=['只支持单张物理表、每条记录等权的描述性分析。'],change_log=[])
    try:
        case=load(src/'case.json');r['case_id']=case['case_id'];r['sources']=snapshot(src)
        spec=case['output_contract']
        require(type(spec)is list and set(spec)<={'case_id','status','sources','change_log','uncertainty','report','stats','trace','script','figures','qa','sql'},
                '合同需另行适配，逐项核对再交付')
        with tempfile.TemporaryDirectory(dir=out) as t:
            d=Path(t);product=build(src,d,load(a.plan),case,r['sources'])
            for f in sorted(d.iterdir()):f.rename(out/f.name)
        r.update(product)
        r['change_log']=['按原文件核查唯一键和来源序号、分组与单位。逐指标处理缺测。异常只标记，未删除任何原行。']
    except Exception as e:
        if isinstance(e,TooFew):
            r.update(counts=e.counts,short=e.short)
        r['issues']=[dict(problem=str(e),fix='核对原件、字典、来源编号及计划字段，确认后在空目录重跑。')]
    dump(out/'result.json',r)
    return 0 if r['status']=='complete'else 2
if __name__=='__main__':sys.exit(main())
