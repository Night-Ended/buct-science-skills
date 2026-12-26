"""One local CSV, equal-width time windows. Human attestation is mandatory.
No interpretation of arbitrary approval wording or physical-unit conversion."""
import re
import countercheck
import argparse, csv, hashlib, json, shutil, sys, tempfile
from collections import Counter, defaultdict
from decimal import Decimal
from fractions import Fraction as F
from pathlib import Path
import run as core
from table import require, word, load, digest, snapshot, as_observations, verify_weights, prioritize

HERE = Path(__file__).resolve().parent
CODE = ('window.py','table.py','run.py','countercheck.py')
PATHS = dict(trace='trace.json', subjects='subjects.json', stats='stats.json',
             figure='figure.png', report='report.md', qa='qa.json', script='replay/window.py')

def save(path, obj):
    with path.open('x', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, allow_nan=False)

def token(plan):
    return hashlib.sha256(json.dumps(plan, ensure_ascii=False, sort_keys=True,
                           separators=(',',':'), allow_nan=False).encode()).hexdigest()

def num(text, loc):
    valid, v, _ = core.parse_num(text)
    require(valid and len(text)<=120 and abs(v.as_tuple().exponent)<=150,
            f'{loc}={text!r} 不是支持范围内的有限十进制数，请核对缺测和单位。')
    return v

def inventory(src, case):
    hashes=snapshot(src)
    require(set(hashes)=={p.name for p in src.iterdir()},'有未列入清单的文件，请核准完整附件。')
    files=[s for s in hashes if s.lower().endswith('.csv')]
    notes={s for s in hashes if s.lower().endswith(('.md','.txt'))}
    require(len(files)==1 and 'task.md' in notes and len(notes)>=2 and len(hashes)==len(notes)+2,
            '须一张 CSV、任务和独立字典或说明，不能跳过未识别的附件。')
    require(set(case)<={'case_id','input_files','output_contract','constraints'}
            and case.get('constraints',{}) in ({},{'allow_inference':False}),
            '存在额外合同限制，先人工核对。')
    spec=case.get('output_contract')
    require(isinstance(spec,list) and {'case_id','status'}<=set(spec)<=core.SUPPORTED,
            '不支持指定路径、缺少标识或额外交付的合同。')
    return files[0],hashes,{s:(src/s).read_text(encoding='utf-8-sig').splitlines() for s in sorted(notes)}

def review(opt, docs, hashes, data):
    require(all(word(v) for v in [opt.x,opt.y,opt.unit]) and opt.x!=opt.y and
            opt.unit_column not in (opt.x,opt.y),'选定不同的时点、指标、单位列，并明确单位。')
    evidence=None
    if opt.time_unit is not None or opt.time_source is not None:
        require(opt.time_unit and opt.time_source and word(opt.time_unit) and 0<len(opt.time_unit)<=20,
                '请一起提供时间单位及其原文来源。')
        path,n=opt.time_source.rsplit(':',1)
        require(path in docs and n.isdigit() and 1<=int(n)<=len(docs[path]), '无效的时间单位来源。')
        quote=docs[path][int(n)-1]
        require(re.search(r'(?<![A-Za-zµμ])'+re.escape(opt.time_unit)+r'(?![A-Za-zµμ])',quote) is not None,
                '核准行未出现这个完整的时间单位。')
        evidence=quote
    clauses=[]
    for arg in opt.vote:
        target,mode=arg.rsplit('=',1)
        src,n=target.rsplit(':',1)
        require(src in docs and n.isdigit() and 1<=int(n)<=len(docs[src]) and
                mode in ('point','row','context','stop'),f'核对来源及原文行号 {target}。')
        line=docs[src][int(n)-1]
        require(bool(line.strip()),f'{target} 对应空行。')
        clauses.append(dict(file=src,line=int(n),mode=mode,quote=line))
    require({z['file'] for z in clauses}==set(docs),'必须逐份复核任务、字典与每个附注。')
    return dict(single=opt.single,tied=opt.tied,data=data,sources=hashes,code={k:digest(HERE/k) for k in CODE},
                x=opt.x,y=opt.y,unit=opt.unit,unit_column=opt.unit_column,
                bins=opt.bins,rank=opt.rank,clauses=clauses,second_read=opt.second_read,time_unit=opt.time_unit,
                time_source=opt.time_source,time_quote=evidence)

def authorization(p):
    verdict={z['mode'] for z in p['clauses']}-{'context'}
    if verdict not in ({'row'},{'point'}):
        detail=' / '.join(f"{z['file']} 第{z['line']}行 [{z['mode']}] {z['quote']}"
                         for z in p['clauses'] if z['mode']!='context')
        raise ValueError('计票依据冲突、停止或不明确。'+detail)
    if p['single']:return verdict.pop()
    require(p['second_read'] is not None,'尚未单独复读计票依据，先运行 countercheck.py。')
    countercheck.agree(p['second_read'],p['clauses'])
    return verdict.pop()

def grid(p):
    a,b,w=[num(t,'时间窗') for t in p['bins']]
    require(w>0 and a<b,'窗口须由小到大，宽度为正。')
    length=(F(b)-F(a))/F(w)
    require(length.denominator==1 and 2<=length<=24,'仅支持范围内 2–24 个完整等宽窗。')
    # Exact integral and fractional boundaries, including negative offsets.
    from decimal import localcontext
    with localcontext() as c:
        c.prec=600
        edges=[a+i*w for i in range(int(length)+1)]
    pad=len(str(int(b))) if a>=0 and all(v==int(v) for v in edges) else 0
    names=[core.dec_text(v).zfill(pad) for v in edges]
    if p.get('time_unit'):
        plain=[core.dec_text(v) for v in edges]
        return list(map(F,edges)),[f'[{s}, {t})' for s,t in zip(plain,plain[1:])]
    return list(map(F,edges)),[s+'–'+t for s,t in zip(names,names[1:])]

def read(path,p,edges,names):
    x,y,u=p['x'],p['y'],p['unit_column']
    items=[];seq=Counter();ids={}
    with path.open(encoding='utf-8-sig',newline='') as src:
        r=csv.reader(src,strict=True);head=next(r,[])
        require(r.line_num==1 and all(word(t) for t in head) and len(set(head))==len(head)
                and {x,y}<=set(head) and (u is None or u in head),'列名、单位列或首行不唯一。')
        for j,row in enumerate(r,2):
            loc=f'{path.name} 第{j}行'
            require(len(row)==len(head) and r.line_num==j,loc+' 列数或物理行结构异常。')
            orig=dict(zip(head,row))
            if u:require(orig[u]==p['unit'],f"{loc} {u}={orig[u]!r} 与核准单位 {p['unit']} 不符。")
            t=num(orig[x],loc+' '+x);v=num(orig[y],loc+' '+y)
            require(edges[0]<=F(t)<edges[-1],f'{loc} {x}={orig[x]} 越出授权时间窗。')
            k=(F(t)-edges[0])//(edges[1]-edges[0])
            key=core.dec_text(t);seq[key]+=1
            ids[key]=dict(subject=key,group=names[k],state='use')
            items.append(dict(id=str(j),loc=loc,subject=key,group=names[k],num=v,state='use',
                              missing=False,action='use',occurrence=seq[key],original=orig))
    require(items,'无原始记录。')
    return items,ids

def rank(stats,p):
    direction,metric=p['rank'][0].split('_')
    require(direction in ('min','max') and metric in ('mean','sd'),'核对排序指标和方向。')
    thresh=F(num(p['rank'][1],'复查线'))
    if metric=='sd':
        require(thresh>=0,'SD 比较线不能为负。')
        thresh*=thresh
    col='mean_exact' if metric=='mean' else 'variance_exact'
    scores={g:F(s[col]) for g,s in stats.items()}
    order=sorted(scores,key=scores.get,reverse=direction=='max')
    # Ordered windows with exactly equal scores share the rank. Never invent a winner.
    ties=[[g for g in order if scores[g]==value]for value in dict.fromkeys(scores[g]for g in order)]
    ties=[tier for tier in ties if len(tier)>1]
    require(not ties or p['tied']=='share','有并列窗，须核准并列展示，否则暂停。')
    hit=[g for g in order if (scores[g]>thresh if direction=='max' else scores[g]<thresh)]
    info=prioritize(dict(priority=p['rank'][0],unit=p['unit']),stats)
    require(info['pause'] or F(info['gap'])>0,'差值太小，需核准显示精度。')
    return dict(order=order,hit=hit,ties=ties,gap=info['gap'],rule=p['rank'][0],limit=p['rank'][1])

def audit(path,p,edge,labels,d,mode):
    # Different traversal from the first pass. Check every physical line and
    # recompute point and window votes from source, not the derived statistics.
    trace=load(d/'trace.json');st=load(d/'subjects.json')
    groups=defaultdict(list);points=defaultdict(list);mean_by_group=defaultdict(dict)
    with path.open(encoding='utf-8-sig',newline='') as f:
        rd=csv.DictReader(f,strict=True)
        for j,r in enumerate(rd,2):
            where=f'{path.name} 第{j}行'
            x=F(r[p['x']]);y=F(r[p['y']])
            g=next(s for a,b,s in zip(edge,edge[1:],labels) if a<=x<b)
            points[x].append(y);groups[g].append(y)
            require(j-2<len(trace),where+' 未纳入原行表。')
            t=trace[j-2]
            require(t['line']==j and t['original']==r and t['group']==g and F(t['point'])==x
                    and t['occurrence']==len(points[x]),where+' 原文、时点内序号或窗不符。')
            mean_by_group[g][x]=None
    require(sum(map(len,groups.values()))==len(trace) and len(st)==len(points),'原行数或时点数有误。')
    pointmap={F(z['point']):z for z in st}
    require(set(points)==set(pointmap),'时点清单不同。')
    expected={}
    for g in labels:
        ticks=mean_by_group[g]
        for x in ticks:
            m=sum(points[x])/len(points[x]);ticks[x]=m;z=pointmap[x]
            require(g==z['group'] and z['n']==len(points[x]) and F(z['mean'])==m,f'{g} {x} 时点复算不同。')
        vals=list(ticks.values()) if mode=='point' else groups[g]
        n=len(vals);m=sum(vals)/n;v=sum((t-m)**2 for t in vals)/(n-1)
        expected[g]=dict(n=n,rows=len(groups[g]),times=len(ticks),mean_exact=str(m),variance_exact=str(v))
    for t in trace:
        votes=expected[t['group']]['n']*(len(points[F(t['point'])]) if mode=='point' else 1)
        require(F(t['weight'])==F(1,votes),f"原第{t['line']}行 权重不符。")
    return expected

def render(d,p,mode,stats,details,decision):
    data,unit,x,y=map(core.md,[p['data'],p['unit'],p['x'],p['y']])
    noun='时点' if mode=='point' else '读数'
    scale=p.get('time_unit')
    axis=p['x']+' 时窗'+(' ('+scale+')' if scale else '')
    labs=core.prepare_labels(stats,dict(metric=p['y'],category=axis,unit=p['unit']))
    require(not labs['subs'] and labs['font'],'缺少所需标签字形或中文字体，核准后再交图。')
    labs.update(records=mode=='row',count=noun)
    core.make_figure(d/'figure.png',stats,labs)
    direction,metric=decision['rule'].split('_')
    desc=direction=='max';op='样本标准差' if metric=='sd' else '均值'
    order='从大到小' if desc else '从小到大'
    compare='严格大于' if desc else '严格小于'
    line=[f'# {y} 分窗复查','',
          f"按{op}{order}复查，顺序为 {' → '.join(decision['order'])}。前两窗绝对差 {decision['gap']} {unit}。",
          f"{op}{compare} {decision['limit']} {unit} 的时窗为 {'、'.join(decision['hit']) or '无'}。按未舍入值判断。",'',
          f'{data}，按 {x} 的原始尺度左闭右开分窗。{sum(t["rows"] for t in details)} 条原始读数，{sum(t["times"] for t in details)} 个不同时间点。'
          +('每个时点内先求算术均值，再按时点等权。' if mode=='point' else '同一时点的每条记录分别计票，按读数等权。')
          +f'n 为{noun}数。读数密集的时点在逐笔口径中权重更大。两种口径都不代表时长平均，不能解释为独立试件数。',
          '',f'零和负值照录，相同记录按原行保留。未删行、未插补、未换算。均值与样本标准差使用 {unit}，时间沿用原刻度。只作描述，不作推断。','',
          '|时窗|读数|时点|n|均值|样本标准差|','|---|---:|---:|---:|---:|---:|']
    if decision['ties']:
        eq={g:tier for tier in decision['ties']for g in tier}
        show=[' ＝ '.join(eq[g])if g in eq else g for g in decision['order'] if g not in eq or g==eq[g][0]]
        line[2]=line[2].replace(' → '.join(decision['order']),' → '.join(show))+' 等号表示并列，组内仅按时间展示。'
    # Use compact figures but do not print a nonzero as zero or hide the threshold.
    def fmt(v):return str(float(v)) if v else '0'
    for z,s in zip(details,stats):
        line.append(f"|{s['group']}|{z['rows']}|{z['times']}|{s['n']}|{fmt(s['mean'])}|{fmt(s['sd'])}|")
    line+=['','![分窗图](figure.png)','',f'各窗均值上下各一倍样本标准差（分母 n−1）。图中 n 指{noun}数。原值见 [逐行](trace.json)、[各时点](subjects.json)、[统计](stats.json)、[精确复算](qa.json)。',
           '', '将原件放入 /input，在当前目录执行 python3 -B replay/window.py --replay --out /app/work/recheck。目标须为空。']
    if scale:
        line[2:2]=[f"横轴用 {core.md(scale)}，时窗含左端点、不含右端点。单位依据见 {core.md(p['time_source'])}。", '']
    (d/'report.md').write_text('\n'.join(line)+'\n',encoding='utf-8')

def compute(src,p,mode,d):
    path=src/p['data'];edge,names=grid(p)
    rows,points=read(path,p,edge,names)
    precision,err=core.required_precision(rows);require(not err,str(err))
    subjects,stats=core.aggregate(rows,list(points.values()),points,precision)
    times=Counter(z['group'] for z in subjects)
    if mode=='row':
        rows,allrows=as_observations(rows)
        votes,stats=core.aggregate(rows,list(allrows.values()),allrows,precision)
    else:votes=subjects
    comp=verify_weights(rows,votes,stats)
    by={s['group']:s for s in stats}
    for g in names:
        require(g in by and by[g]['n']>=2,f'{g} 有效票不足两张，无法同时报告样本标准差及完整排序。')
    stats=[by[g] for g in names]
    trace=[dict(line=int(z['id']),point=core.dec_text(Decimal(z['original'][p['x']])),group=z['group'],
                original=z['original'],occurrence=z['occurrence'],weight=z['weight']) for z in rows]
    sums=defaultdict(F)
    for z in trace:sums[z['point']]+=F(z['original'][p['y']])
    pts=[dict(point=z['subject'],group=z['group'],n=z['n'],mean=str(sums[z['subject']]/z['n']))for z in subjects]
    save(d/'trace.json',trace);save(d/'subjects.json',pts)
    reference=audit(path,p,edge,names,d,mode)
    details=[]
    for s in stats:
        g=s['group'];c=comp[g];z=reference[g]
        require((z['n'],z['rows'],z['times'],z['mean_exact'],z['variance_exact'])==
                (s['n'],c['readings'],times[g],c['mean_exact'],c['variance_exact']),g+' 分母或原值复算不符。')
        details.append(dict(group=g,n=s['n'],mean=float(s['mean']),sd=float(s['sd']),rows=c['readings'],times=times[g]))
    comp={g:comp[g]for g in names}
    decision=rank(comp,p)
    # Avoid a rounded/underflowed result that contradicts a strict comparison.
    for metric in ('mean','sd'):
        ref='variance_exact' if metric=='sd' else 'mean_exact'
        levels={F(z[ref])for z in reference.values()}
        require(len(levels)==len({z[metric] for z in details}),'统计表精度掩盖不同值。')
        for t in details:
            q=F(reference[t['group']][ref]);v=t[metric]
            require(bool(q)==bool(v) and abs(v)<float('inf'),t['group']+' 数表输出范围不足。')
    order,col=p['rank'][0].split('_')
    visible=sorted(details,key=lambda z:z[col],reverse=order=='max')
    level=F(p['rank'][1])
    hit=[z['group']for z in visible if (F(str(z[col]))>level if order=='max' else F(str(z[col]))<level)]
    require([z['group']for z in visible]==decision['order'] and hit==decision['hit'],
            '舍入会改变排序或复查线判断，请按精确口径重审。')
    save(d/'stats.json',details)
    require(load(d/'stats.json')==details and decision==rank(reference,p),'表与复查结论不符。')
    # Ensure actual raw-row weights embody the reviewed vote.
    tally=1
    if not p['single']:
        anchor=p['second_read']['sample']
        ids=set(anchor['lines'])
        part=[z for z in trace if z['line'] in ids]
        require(len(part)==len(anchor['lines']) and all(F(z['point'])==F(anchor['point']) for z in part),'复读原行未完整进入统计。')
        tally=sum(F(z['weight']) for z in part)*reference[part[0]['group']]['n']
        require(all(x['items']=='-' or F(x['items'])==tally for x in p['second_read']['review']),'原行贡献与复读凭据不符。')
    render(d,p,mode,stats,details,decision)
    save(d/'qa.json',dict(inputs=p['sources'],evidence=p['clauses'],basis=mode,groups=reference,check_items=int(tally),second_read=p['second_read'],
                           check='原文件两次读取，原行、票数、时点及权重复核一致',decision=decision))
    return decision

def main():
    ap=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    ap.add_argument('--input',type=Path,default=Path('/input'))
    ap.add_argument('--out',type=Path,default=Path('/app/output'))
    act=ap.add_mutually_exclusive_group(required=True)
    act.add_argument('--draft',type=Path)
    act.add_argument('--use',type=Path)
    act.add_argument('--replay',action='store_true')
    ap.add_argument('--confirm')
    ap.add_argument('--check-file',type=Path)
    ap.add_argument('--tied',choices=['share'])
    ap.add_argument('--x');ap.add_argument('--y');ap.add_argument('--unit')
    ap.add_argument('--unit-column')
    ap.add_argument('--time-unit');ap.add_argument('--time-source')
    ap.add_argument('--bins',nargs=3,metavar=('START','END','WIDTH'))
    ap.add_argument('--rank',nargs=2,metavar=('DIRECTION_METRIC','STRICT_LIMIT'))
    ap.add_argument('--vote',nargs='+',metavar='doc:line=point|row|context|stop')
    opt=ap.parse_args()
    src=opt.input.resolve();dest=opt.out.resolve()
    require(src!=dest and dest not in src.parents and src not in dest.parents,'原料与输出必须分开。')
    if not opt.draft:
        dest.mkdir(parents=True,exist_ok=True)
        require(not any(dest.iterdir()),'输出位置非空，请更换目录。')
    result=dict(case_id='',status='partial',change_log=[],uncertainty=['人工核准文书与时间尺度，仅作描述性汇总。'])
    try:
        require((src/'case.json').is_file() and not (src/'case.json').is_symlink(),'缺少普通 case.json')
        case=load(src/'case.json');result['case_id']=case['case_id']
        data,hashes,docs=inventory(src,case);result['sources']=hashes
        if opt.draft:
            require(opt.confirm is None and opt.vote and opt.bins and opt.rank and src not in opt.draft.resolve().parents,
                    '预览需完整配置，不能提前传确认码或向原件写入。')
            sample,_=countercheck.source(src,opt.x)
            opt.single=len(sample['lines'])==1
            opt.second_read=None
            if opt.check_file:
                require(not opt.single,'原件无重复时刻，不需要第二轮计票文件。')
                require(opt.check_file.is_file()and not opt.check_file.is_symlink(),'复读文件缺失。')
                opt.second_read=countercheck.bind(sample,docs,load(opt.check_file))
            p=review(opt,docs,hashes,data);grid(p)
            with (src/data).open(encoding='utf-8-sig',newline='')as f:
                header=next(csv.reader(f,strict=True),[])
            require({t for t in [opt.x,opt.y,opt.unit_column] if t is not None}<=set(header),'选定列名与表头不符。')
            save(opt.draft,p)
            try:
                mode=authorization(p);key=token(p)
            except ValueError as e:
                mode=str(e);key=None
            print(json.dumps(dict(header=header,read_all=docs,review=p,basis=mode,confirm=key),ensure_ascii=False,indent=2))
            return 0
        require(not any((opt.check_file,opt.tied,opt.vote,opt.bins,opt.rank,opt.x,opt.y,opt.unit,opt.unit_column,opt.time_unit,opt.time_source)),'运行时只接受已核准文件。')
        if opt.replay:
            require(opt.confirm is None,'重放不能换确认码。')
            p=load(HERE/'review.json');key=load(HERE/'confirm.json')
        else:
            require(opt.use.is_file() and not opt.use.is_symlink(),'缺少普通计划文件。')
            p=load(opt.use);key=opt.confirm
        require(p['sources']==hashes and p['data']==data,'原件变更，请核查文书和原表并重新核准。')
        require(p['code']=={f:digest(HERE/f)for f in CODE},'运行代码与预览版本不同。')
        # Reconstruct each attestation from the immutable document bytes.
        votes=[f"{z['file']}:{z['line']}={z['mode']}"for z in p['clauses']]
        args=argparse.Namespace(**p,vote=votes)
        require(review(args,docs,hashes,data)==p,'行号、原句或字段与预览有异。')
        if key is not None:require(key==token(p),'核准摘要与执行口径不一致，须重新读原件。')
        sample,_=countercheck.source(src,p['x'])
        require(p['single']==(len(sample['lines'])==1),'复测结构变动。')
        if p['second_read'] is not None:
            countercheck.bind(sample,docs,p['second_read'])
        result['evidence']=p['clauses']
        replay=dest/'replay';replay.mkdir()
        for k in CODE:shutil.copyfile(HERE/k,replay/k)
        save(replay/'review.json',p);save(replay/'confirm.json',key)
        result['script']=PATHS['script']
        mode=authorization(p)
        require(key is not None,'请核完所有原件再传本次确认码。')
        with tempfile.TemporaryDirectory(dir=dest)as tmp:
            work=Path(tmp)
            choice=compute(src,p,mode,work)
            require(snapshot(src)==hashes,'执行过程中原件已变更。')
            require(all((work/v).is_file()for k,v in PATHS.items() if k!='script'),'成品不完整。')
            for f in work.iterdir():f.rename(dest/f.name)
        result.update(status='complete',basis=mode,decision=choice,**PATHS)
        result['change_log']=['按同一份原件审核文书和单位。','逐笔计次，按左闭右开窗口给票。','复读原件并验证计票、表、结论后生成图文。']
    except Exception as exc:
        if opt.draft:
            print(str(exc),file=sys.stderr);return 2
        result.update(issues=[type(exc).__name__+' '+str(exc)],next='核对原始行、单位、计票及所有有效文书，明确后重新预览并在新目录执行。')
    save(dest/'result.json',result)
    return 0 if result['status']=='complete'else 2

if __name__=='__main__':
    sys.exit(main())
