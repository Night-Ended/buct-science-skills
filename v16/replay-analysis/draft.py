"""Produce proposed mappings, never treat a proposal as analytic authorization."""
import csv, json, hashlib, sqlite3, sys, argparse, itertools
from pathlib import Path
from contract import parse, digest
from reconcile import require,quote
from source import load
import deliver

ROOT=Path('/input')
OUT=Path('/app/output')
SCOPE='同批完整镜像，文本独立编号，原序连续，按原库每行一次，保留同测值，单指标同量纲，分组 n、均值、样本标准差、均值图和简报，逐格核对，不含缺测、筛选、推断及额外交付。请核对全文，包括否定、补充、修订、单位及维度，任何不清或不符均应退回。'
TYPES={'文本':'text','整数':'integer','十进制':'decimal','text':'text','integer':'integer','decimal':'decimal'}

def hashed(data):
    return hashlib.sha256(json.dumps(data,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()

def one(candidates,label):
    require(len(candidates)==1,f'{label} 需唯一，实得 {len(candidates)}。请检查所列原文和列名。')
    return candidates[0]

def words(line):
    token=''
    for ch in line+' ':
        if ch.isascii() and (ch.isalnum() or ch=='_'):
            token+=ch
        elif token:
            yield token
            token=''

def mentions(name,line):
    return name in set(words(line)) if name.isascii() and name.isidentifier() else name in line

def dictionary(lines):
    cells=[]
    for i,s in enumerate(lines,1):
        if s.strip().startswith('|') and s.strip().endswith('|'):
            a=[x.strip()for x in s.strip()[1:-1].split('|')]
            cells.append((i,a))
    return cells

def inventory(case,e):
    paths=[]
    for a in case['input_files']:
        n=a['path'];f=ROOT/n
        require(n and n==f.name and not f.is_symlink() and f.is_file() and n!='case.json' and f not in paths,'原料须为不重复的同层常规文件')
        require(digest(f)==a['sha256'] and f.stat().st_size==a['bytes'],n+' 摘要或字节数不符')
        paths.append(f)
    require(len(paths)==4 and set(paths+[ROOT/'case.json'])==set(ROOT.iterdir()),'需清单和四份无旁件原料')
    e['sources']={p.name:digest(p) for p in paths+[ROOT/'case.json']}
    require(isinstance(case['output_contract'],list) and set(case['output_contract'])=={'case_id','status'},'定制输出合同请另核')
    databases=[];texts={}
    for f in paths:
        with f.open('rb') as stream:header=stream.read(16)
        if header==b'SQLite format 3\0':databases.append(f)
        else:texts[f.name]=f.read_text(encoding='utf-8-sig').splitlines()
    db=one(databases,'SQLite 库')
    tabs,_=load(db,"SELECT name FROM pragma_table_list WHERE schema='main' AND type='table' AND name NOT LIKE 'sqlite_%'",[])
    e['tables']=[x['name'] for x in tabs]
    table=one(e['tables'],'物理表')
    col,_=load(db,'SELECT name,type FROM pragma_table_xinfo(?) WHERE hidden=0',[table])
    types={x['name']:x['type'].upper() for x in col}
    e['schema']=types
    author=one([n for n,w in texts.items() if dictionary(w)],'含独立字段对应表的字典')
    rows=dictionary(texts[author])
    e['dictionary']=dict(file=author,lines=texts[author])
    require(len(rows)>=3 and all(len(r)==3 for _,r in rows) and all(s.strip(':').strip('-')=='' for s in rows[1][1]),'需完整的三列 Markdown 字段表')
    choices=[]
    for n,lines in texts.items():
        if n==author or not lines:continue
        hdr=next(csv.reader([lines[0]],strict=True))
        if len(hdr)<2 or len(hdr)!=len(set(hdr)):continue
        for j,k,l in itertools.permutations(range(3)):
            pairs=rows[2:]
            if len(hdr)!=len(pairs) or set(hdr)!={r[k]for _,r in pairs}:continue
            if not all(r[j] in types and r[l] in TYPES for _,r in pairs):continue
            fields={r[j]:dict(alias=r[k],kind=TYPES[r[l]],line=i)for i,r in pairs}
            if len(fields)==len(hdr):choices.append((n,fields))
    wire,fields=one(choices,'字典、真实库列及导出表头的双射')
    task=one([s for s in texts if s not in (author,wire)],'委托原文')
    require(any(s.strip()for s in texts[task]),'任务原文为空')
    e.update(export=wire,fields=fields,task=dict(file=task,lines=texts[task]))
    return db.name,table,types,wire,fields,author,task

def possibilities(case,e):
    db,tab,types,wire,fields,doc,task=inventory(case,e)
    article=e['task']['lines']
    D={i:s for i,s in enumerate(e['dictionary']['lines'],1)if s.strip() and not s.strip().startswith('|')}
    gcols={c for c,f in fields.items()if f['kind']=='text'}
    xcols={c for c,f in fields.items()if f['kind']!='text'}
    # A candidate must be actually named. Never select by cardinality, order, or observed values.
    used={c:[i for i,s in enumerate(article,1)if mentions(c,s)or mentions(f['alias'],s)]
          for c,f in fields.items()}
    e['mentions']={c:v for c,v in used.items()if v}
    group=one(sorted(c for c in gcols if used[c]),'任务中明示的文本分组列')
    candidates=[]
    for i,line in enumerate(article,1):
        for left,right in [('（','）'),('(',')'),('[',']')]:
            for pos,ch in enumerate(line):
                if ch!=left:continue
                tail=line.find(right,pos+1)
                if tail<0:continue
                pre=line[:pos].rstrip();u=line[pos+1:tail].strip()
                for c in sorted(xcols):
                    alias=fields[c]['alias']
                    if not (pre.endswith(alias) or pre.endswith(c)):continue
                    # Keep the literal shared display name; do not translate or infer units.
                    cited=[j for j,s in D.items()if (mentions(c,s) or alias in s)and u and mentions(u,s)]
                    label=max((pre[-sz:]for sz in range(1,min(len(pre),80)+1)
                               if any(pre[-sz:]in s for s in D.values())),key=len,default='')
                    if label and cited:candidates.append(dict(column=c,label=label,unit=u,task_line=i,authority_lines=cited))
    e['outcomes']=candidates
    sel=one(candidates,'任务与字典共同指明的指标和单位')
    val=sel['column'];unit=sel['unit']
    e['ranges']=[]
    for i,s in D.items():
        # Only explicit range notation. Unrelated numbers, decimals and version numbers
        # on the same metadata line are not evidence of an inclusive sequence.
        nums=[int(w) for w in words(s) if w.isdigit()]
        if len(nums)!=2 or nums[0]>nums[1]:continue
        compact=''.join(s.split())
        if not any(str(nums[0])+join+str(nums[1]) in compact for join in ('至','到','-','—','–','~','～','…','..','to')):continue
        for c,t in types.items():
            if 'INT' in t and c!=val and mentions(c,s):
                e['ranges'].append(dict(column=c,bounds=nums,line=i))
    src=one(e['ranges'],'字典中明确两端的整数列')
    locator=src['column']
    if locator in fields:require(fields[locator]['kind']=='integer','原始序号类型矛盾')
    remain=sorted(gcols-{group})
    require(len(remain) in (1,2),'无法区分文本编号、逐行单位与其他文本列，请另核。')
    require(all(any(mentions(c,s)for s in D.values())for c in [*remain,group,val]),'需由字典正文说明各角色')
    for key in remain:
        roles=dict(id=key,group=group,value=val,locator=locator)
        if len(remain)==2:roles['unit']=next(c for c in remain if c!=key)
        mirror={k:fields[c]['alias']for k,c in roles.items()if k!='locator'}
        ref=f"{doc} L{src['line']}、{sel['authority_lines']} 与逐字段行号，{task} L{sel['task_line']} 及全文核准"
        base=dict(unit=unit,basis='One vote per original database record; repeated measurements and formulations retained')
        sql='SELECT '+', '.join(quote(c)for c in roles.values())+' FROM '+quote(tab)+' ORDER BY '+quote(locator)
        cross='SELECT '+quote(group)+' AS category, COUNT(*) AS observed, AVG('+quote(val)+') AS average FROM '+quote(tab)+' GROUP BY '+quote(group)+' ORDER BY '+quote(group)
        yield dict(mode='grouped',metric=sel['label'],missing=[],reference_files=[doc,task],**base,
            fact=dict(file=db,sql=sql,params=[],columns=roles,source=ref,**base),
            mirror=dict(file=wire,columns=mirror,source=ref,**base),verify_sql=dict(sql=cross),
            archive=dict(table=tab,source_range=src['bounds'],fields=fields,authority=doc,instruction=task,approved=False))

def main():
    args=argparse.ArgumentParser()
    mode=args.add_mutually_exclusive_group()
    mode.add_argument('--confirm',metavar='TOKEN')
    mode.add_argument('--decline',type=int,metavar='TASK_LINE')
    opt=args.parse_args()
    case=parse(ROOT/'case.json')
    e=dict(scope=SCOPE,options=[])
    def pending(reason):
        deliver.write(OUT/'review.json',e)
        result=dict(case_id=case['case_id'],status='partial',review='review.json',
          sources=[dict(path=n,sha256=h)for n,h in e.get('sources',{}).items()],
          exceptions=[reason],recovery='复核委托全文、字典行、未决列和原始量纲。取得唯一口径后在空目录重新核对，未获准不得统计。')
        deliver.write(OUT/'result.json',result)
        print(reason)
        for x in e['options']:print(x['columns'],x['confirm'])
        return 0
    try:
        plans=list(possibilities(case,e))
        for p in plans:
            key=hashed(dict(sources=e['sources'],scope=SCOPE,plan=p))
            e['options'].append(dict(columns=p['fact']['columns'],confirm=key,proposal=p))
        if opt.decline is not None:
            n=opt.decline
            require(1<=n<=len(e['task']['lines']),'未找到指定原文行')
            e['decline']=dict(line=n,text=e['task']['lines'][n-1])
            return pending(f"人工退回 {e['task']['file']} L{n}，不在核准范围。")
        if not opt.confirm:return pending('尚未签认。请在 review.json 对照全文、行号、每列语义与口径，再选择唯一正确的候选或退回。')
        x=one([x for x in e['options']if x['confirm']==opt.confirm],'当前全部原件、授权范围和方案对应的确认码')
        plan=x['proposal']
        plan['archive'].update(approved=True,witness=dict(token=x['confirm'],sources=e['sources'],scope=SCOPE))
    except (ValueError,KeyError,TypeError,OverflowError,sqlite3.Error,OSError,csv.Error)as err:
        return pending(str(err))
    p=Path('/app/work/confirmed.json')
    with p.open('x',encoding='utf8')as f:json.dump(plan,f,ensure_ascii=False)
    return deliver.run(p,ROOT,OUT)
if __name__=='__main__':sys.exit(main())
