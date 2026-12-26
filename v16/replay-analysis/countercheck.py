"""Independent raw-file witness. Does not read a plan, the plot or its estimates."""
import argparse,csv,json,hashlib
from collections import defaultdict
from pathlib import Path
from decimal import Decimal
def require(ok,reason):
    if not ok:raise ValueError(reason)
def snapshot(root):
    files=sorted(root.iterdir())
    require(all(f.is_file()and not f.is_symlink()for f in files),'原件必须为普通平级文件。')
    return {f.name:hashlib.sha256(f.read_bytes()).hexdigest()for f in files}

def source(root,x):
    locked=snapshot(root)
    require({f.name for f in root.iterdir()}==set(locked),'有附件不在输入清单。')
    data=[f for f in locked if f.lower().endswith('.csv')]
    docs={f:(root/f).read_text(encoding='utf-8-sig').splitlines()for f in sorted(locked)if f.lower().endswith(('.md','.txt'))}
    require(len(data)==1 and 'task.md'in docs and len(locked)==len(docs)+2,'须核准原始表和全部文书。')
    occurrences=defaultdict(list)
    with (root/data[0]).open(encoding='utf-8-sig',newline='')as stream:
        rows=csv.reader(stream,strict=True);header=next(rows,[])
        require(header.count(x)==1,'时标列必须唯一。')
        for line,row in enumerate(rows,2):
            loc=f'{data[0]} 第{line}行'
            require(rows.line_num==line and len(row)==len(header),loc+' 行结构异常。')
            s=row[header.index(x)]
            try:t=Decimal(s)
            except ArithmeticError:raise ValueError(loc+' 非数字时标。')
            require(t.is_finite()and len(s)<=120 and abs(t.as_tuple().exponent)<=150 and abs(t.adjusted())<=150,loc+f' {x}={s!r} 无法确定同一时点。')
            occurrences[t].append(line)
    require(bool(occurrences),'无记录可校核。')
    at=max(occurrences,key=lambda k:len(occurrences[k]))
    return dict(sources=locked,column=x,point=str(at) if at else '0',lines=occurrences[at]),docs

def sign(sample,docs,answers):
    entries=[];seen=set();n=len(sample['lines'])
    for part in answers:
        target,items=part.rsplit('=',1)
        file,num=target.rsplit(':',1)
        require(file in docs and num.isdigit() and 1<=int(num)<=len(docs[file]),'无此原文位置 '+target)
        require((file,int(num))not in seen,'同一行只签一次，冲突时选 ?。')
        seen.add((file,int(num)))
        quote=docs[file][int(num)-1]
        require(quote.strip() and items in {'1',str(n),'-','?'},'须按整组实际行数或一项计数，不明确填 ?。')
        entries.append(dict(file=file,line=int(num),quote=quote,items=items))
    require(set(z['file']for z in entries)==set(docs),'每份文书都要独立复读。')
    payload=dict(sample=sample,review=entries)
    payload['seal']=hashlib.sha256(json.dumps(payload,sort_keys=True).encode()).hexdigest()
    return payload

def bind(sample,docs,proof):
    rebuilt=sign(sample,docs,[f"{e['file']}:{e['line']}={e['items']}"for e in proof['review']])
    require(proof==rebuilt,'独立复读与当前原件、时间列或原句不符。')
    return proof

def agree(proof,clauses):
    sample=proof['sample']
    count=len(sample['lines'])
    expected={(e['file'],e['line']):e['items']for e in proof['review']}
    actual={(e['file'],e['line']):e['mode']for e in clauses}
    require(set(actual)==set(expected) and len(actual)==len(clauses),'两遍所引条款不同，回查原文，不能代签。')
    rows=', '.join(map(str,sample['lines'][:10]))
    problems=[]
    for e in proof['review']:
        vote=actual[e['file'],e['line']]
        possible={'point':'1','row':str(count),'context':'-','stop':'?'}[vote]
        if e['items']=='?' or e['items']!=possible:
            problems.append(f"{e['file']} 第{e['line']}行，复读 {e['items']}，执行 {vote}。{e['quote']}")
    require(not problems,f"原行 {rows}（{sample['column']}={sample['point']}，共 {count} 笔）应向样本标准差贡献几项未获一致核准。"+' / '.join(problems))

def main():
    arg=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    arg.add_argument('--input',type=Path,default=Path('/input'))
    arg.add_argument('--x',required=True)
    arg.add_argument('--counts',nargs='+')
    arg.add_argument('--save',type=Path)
    opt=arg.parse_args()
    sample,docs=source(opt.input,opt.x)
    if opt.counts:
        require(opt.save and opt.input.resolve()not in opt.save.resolve().parents,'请另存到工作目录。')
        record=sign(sample,docs,opt.counts)
        with opt.save.open('x',encoding='utf-8')as f:
            json.dump(record,f,ensure_ascii=False,indent=2)
    else:
        print(json.dumps(dict(question='这些原行合计向窗内样本标准差输入多少个数？逐份查文书。',anchor=sample,text=docs),ensure_ascii=False,indent=2))
if __name__=='__main__':
    main()
