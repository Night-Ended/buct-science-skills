"""Descriptive comparison of one SQLite measurement by category after checking the task."""
import argparse
import csv
import json
import hashlib
import math
import os
import shutil
import sqlite3
import tempfile
from collections import Counter
from decimal import Decimal
from pathlib import Path
from contract import digest,parse
from intervals import plot,measurement
from proof import reread,index_marks
from source import load

REPLAY_BINDING=None
IP=Path('/input')
OP=Path('/app/output')
HERE=Path(__file__).resolve().parent
MODULES=['groups.py','source.py','contract.py','intervals.py','rowpack.py','pdftext.py','proof.py']
PRODUCTS=dict(figure='fig/figure.png',vector='fig/figure.svg',print_file='fig/figure.pdf',
              trace='ledger.json',caption='fig/caption.txt',script='replay/groups.py',
              qa='qa.json',statistics='fig/statistics.csv')

def need(value,reason):
    if not value:
        raise ValueError(reason)

def write(path,value):
    with path.open('x',encoding='utf8') as f:
        json.dump(value,f,ensure_ascii=False,allow_nan=False,indent=2)
        f.write('\n')

def text(s):
    return type(s)==str and s.isprintable() and s==s.strip() and bool(s)

def matches(p,role,raw):
    kind=p.get('storage',{}).get(role,'text')
    return type(raw) is int if kind=='integer' else text(raw)

def validate(p):
    required={'file','table','source','columns','label','xlabel','unit','order','missing',
              'width_mm','max_height_mm','scale','error','spacing'}
    need(type(p)==dict and required<=p.keys()<=required|{'storage','row_ref','task_sha256'},'核实全部映射字段与额外限制')
    need(all(text(p[k])for k in ('file','table','source','label','xlabel','unit')),'名称或单位缺失')
    f=p['file']
    need(Path(f).name==f and '\\' not in f and Path(f).suffix.lower()in {'.sqlite','.db','.sqlite3'},'库必须在输入根目录')
    cols=p['columns']
    need(type(cols)==dict and set(cols)in ({'id','group','value'},{'id','group','value','unit'})
         and all(map(text,cols.values())) and len(set(cols.values()))==len(cols),'核实字段角色，不得兼用')
    if 'row_ref' in p:
        need(text(p['row_ref']) and p['row_ref'] not in cols.values(),'核实独立来源序号')
    if 'storage'in p:
        types=p['storage']
        need(type(types)==dict and set(types)=={'id','group'} and
             all(v in ('text','integer') for v in types.values()),'核实键和组别的存储类型')
    order=p['order']
    need(type(order)==list and order and all(matches(p,'group',g) for g in order) and len(set(order))==len(order),'请逐一核实类别和组序')
    codes=p['missing']
    need(type(codes)==list and all(a is None or type(a)in (str,int,float) for a in codes)
         and len(set((type(v),v)for v in codes))==len(codes),'核实带类型的缺测码')
    need(p['scale']=='linear' and p['error']=='sd' and p['spacing']in ('report-overlap','separated'),'核实尺度、区间或间距')
    need(all(type(p[k])in (int,float) and 76.2<=p[k]<=508 for k in ('width_mm','max_height_mm')),'核实版心尺寸')

def snapshot(p,case):
    names=['case.json','task.md','dictionary.md',p['file']]
    files={}
    for name in names:
        f=IP/name
        need(not f.is_symlink() and f.is_file() and f.stat().st_size>0,'缺少或无效的原件 '+name)
        files[name]=digest(f)
    need(set(t.name for t in IP.iterdir())==set(names),'另有附件或数据库侧文件，先逐件核实')
    specs=case.get('input_files')
    if specs is not None:
        need(type(specs)==list,'核实输入清单')
        declared=set()
        for item in specs:
            r={'path':item} if type(item)==str else item
            need(type(r)==dict and 'path'in r and r.keys()<={'path','bytes','sha256'} and text(r['path']),'核实附件要求')
            name=r['path'].removeprefix('/input/')
            need(name in files and name not in declared,'附件名未知或重复')
            declared.add(name)
            if 'bytes' in r:
                need(type(r['bytes'])==int and r['bytes']==(IP/name).stat().st_size,'原件长度有变 '+name)
            if 'sha256' in r:
                need(files[name]==r['sha256'],'原件摘要有变 '+name)
        need(declared==set(names)-{'case.json'},'附件清单不完整')
    return files

def quote(s):
    return '"'+s.replace('"','""')+'"'

def retrieve(p,record,ledger):
    path=IP/p['file']
    cols=p['columns']
    table=quote(p['table'])
    db=sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)
    try:
        db.execute('PRAGMA query_only=ON')
        db.execute('PRAGMA trusted_schema=OFF')
        types={r[1]:r[2] for r in db.execute('PRAGMA main.table_list')}
        need(types.get(p['table'])=='table' and not p['table'].lower().startswith('sqlite_'),'仅支持明确指定的普通表')
        available={r[1]for r in db.execute('PRAGMA main.table_xinfo('+table+')')}
        need(set(cols.values())<=available,'原表缺少指定字段')
        if 'row_ref' in p:need(p['row_ref'] in available,'核实来源字段')
        has_rowid = any(r[1]==p['table'] and not r[4] for r in db.execute("PRAGMA main.table_list"))
        hidden = next((n for n in ('rowid','_rowid_','oid')
                       if n not in {h.lower() for h in available}),None) if has_rowid else None
        need(0<db.execute('SELECT count(*) FROM '+table).fetchone()[0]<=5000,'空表或超过5000条')
    finally:
        db.close()
    extra=([p['row_ref']] if 'row_ref' in p else [])
    alias='__source_rowid'
    while alias.casefold() in {h.casefold() for h in available}:alias+='_'
    sql='SELECT '+', '.join(quote(c) for c in list(cols.values())+extra)
    if hidden:sql+=', '+hidden+' AS '+quote(alias)
    sql+=' FROM '+table+' ORDER BY '+quote(cols['id'])+' COLLATE BINARY'+(', '+hidden if hidden else '')
    raw,meta=load(path,sql)
    refs=Counter(r[p['row_ref']] for r in raw) if extra else {}
    record['sources']['query']=meta
    keys=Counter(r[cols['id']]for r in raw)
    rows=[]
    invalid=[]
    for i,r in enumerate(raw,1):
        def lossless(v):
            if isinstance(v,bytes):
                return dict(blob_hex=v.hex())
            return dict(nonfinite=str(v)) if type(v)==float and not math.isfinite(v) else v
        entry=dict(sequence=i,raw={k:lossless(r[v])for k,v in cols.items()},state='invalid')
        if hidden:entry['rowid']=r[alias]
        if extra:entry['source_row']=lossless(r[p['row_ref']])
        ledger.append(entry)
        key,g,y=[r[cols[k]]for k in ('id','group','value')]
        try:
            if extra:
                pos=r[p['row_ref']]
                need(type(pos) in (int,str) and type(pos)==type(raw[0][p["row_ref"]]) and str(pos).strip() and refs[pos]==1,'来源序号为空、类型错误或重复')
            need(matches(p,'id',key) and keys[key]==1,'原始编号非唯一或类型不符')
            need(matches(p,'group',g) and g in p['order'],'未列明组别')
            need(not any(type(g)==type(code) and g==code for code in p['missing']),
                 '组别与同类型缺测码重合，核对字典、原码和适用列')
            if 'unit'in cols:
                need(r[cols['unit']]==p['unit'],f"字段 {cols['unit']} 原表单位 {r[cols['unit']]!r} 与核准的 {p['unit']!r} 不同")
            if any(type(y)==type(code) and y==code for code in p['missing']):
                entry['state']='missing'
                continue
            x=measurement(y)
            need(Decimal(str(x))==Decimal(str(y)),'转换后数值精度改变')
            entry.update(state='draw',index=len(rows)+1)
            rows.append(dict(id=key,group=g,value=y,record=i,unit=p['unit']))
        except (ValueError,ArithmeticError,TypeError)as e:
            entry['reason']=str(e)
            invalid.append(i)
    record['change_log'].append(dict(step='categorical selection',rows=len(raw),valid=len(rows),
       missing=sum(r['state']=='missing'for r in ledger),invalid=len(invalid),missing_codes=p['missing']))
    if invalid:
        detail = [dict(key=cols['id'], id=ledger[i-1]['raw']['id'], rowid=ledger[i-1].get('rowid'),
                       source_field=p.get('row_ref'), source=ledger[i-1].get('source_row'), issue=ledger[i-1]['reason']) for i in invalid[:8]]
        raise ValueError(f"{p['file']} 表 {p['table']}，无效记录，见 ledger.json 查询序号 {invalid[:10]}。"
                         f"{detail}。请核对原始登记、编号及计量单位，确认唯一性与一致性后重画，勿删行或自动换算。")
    empty=[s for s in p['order']if s not in {r['group']for r in rows}]
    need(not empty,'无有效观测的组，须另定展示方案 '+str(empty))
    return rows

def congestion(plan,rows):
    """Sufficient obstruction only, with exact decimal bounds on a generous full page."""
    from fractions import Fraction as F
    from collections import defaultdict
    groups=defaultdict(list)
    for idx,r in enumerate(rows,1):
        groups[r['group']].append((F(str(r['value']).strip()),idx,r['id']))
    diam=F(17,5);required=F(27,5)
    w=F(str(plan['width_mm']))*360/127/len(plan['order'])
    h=F(str(plan['max_height_mm']))*360/127
    values=[v for a in groups.values()for v,_,_ in a]
    spread=max(values)-min(values)
    walls=[];reserved=[]
    for name,pts in groups.items():
        pts.sort()
        # Search a range of window sizes, retaining the strongest sufficient example.
        # For a fixed k only the narrowest vertical interval matters.
        first=2+max(0,(w-diam)//required)
        best=None
        for k in range(first,min(len(pts),2*first+6)+1):
            at=min(range(len(pts)-k+1),key=lambda z:pts[z+k-1][0]-pts[z][0])
            v0,v1=pts[at][0],pts[at+k-1][0]
            dy=h*(v1-v0)/spread if spread else F(0)
            dx=max(F(0),w-diam)/(k-1)
            d2=dx*dx+dy*dy
            if d2<required**2 and (best is None or d2<best[0]):
                best=(d2,at,k,dx,dy)
        if best is not None:
            d2,at,k,dx,dy=best;window=pts[at:at+k]
            walls.append(dict(group=name,count=k,low=str(window[0][0]),high=str(window[-1][0]),
                         keys=[r[2]for r in window],horizontal_pt=str(dx),vertical_pt=str(dy),
                         squared_upper_pt2=str(d2),center_upper_pt=math.sqrt(float(d2))))
        else:
            # A separate, design-specific bound. The diamond stays centred.
            half=w/2-diam/2
            per_side=max(0,1+(half-6)//required)
            repeated=defaultdict(list)
            for v,_,key in pts:repeated[v].append(key)
            for v,keys in repeated.items():
                if len(keys)>2*per_side:
                    reserved.append(dict(group=name,value=str(v),keys=keys,
                        per_side_upper=per_side,minimum_center_offset_pt=6))
    return dict(column_upper_pt=str(w),height_upper_pt=str(h),range_exact=str(spread),
                diameter_pt='17/5',required_center_pt='27/5',proof=walls,center_lane_only=reserved,
                scope='full_column'if walls else 'center_lane_only'if reserved else 'no_certificate')


def render(p,rows,ledger,root,record):
    opts=dict(error='sd',xlabel=p['xlabel'],width_mm=p['width_mm'])
    strict=p['spacing']=='separated'
    dst=root/'fig'
    def paint(dest,**extra):
        plot(rows,'group','value',p['order'],p['label']+' ('+p['unit']+')',dest,**opts,**extra)
        return parse(dest/'checked.json')
    if strict:
        try:
            check=paint(dst,countable_height_mm=p['max_height_mm'])
        except Exception:
            if (dst/'limit.json').is_file():
                info=parse(dst/'limit.json')
                ids=set(info.get('indices',[]))
                for a in info.get('beyond_page',[]):
                    ids.update(a['records'])
                if ids:
                    info['scope']='affected group or tied rows'
                else:
                    info['scope']='whole figure not delivered, no individual fault established'
                    ids=set(range(1,len(rows)+1))
                    info['example_peak']={k:info.pop(k) for k in ('group','value','count','minimum_pt')}
                info['affected_ids']=[rows[i-1]['id']for i in sorted(ids)]
                info['rows']='ledger.json'
                info['index_field']='index'
                bounds=congestion(p,rows)
                info['geometry']=bounds
                # Keep template diagnostics separate from any full-page bound.
                if 'indices' in info:info['layout_indices']=info.pop('indices')
                if 'group' in info:info['example_peak']={k:info.pop(k) for k in ('group','value','count','minimum_pt')}
                if 'affected' in info:info['layout_group']=info.pop('affected')
                info['layout_affected_ids']=info['affected_ids']
                proof=bounds['proof'] or bounds['center_lane_only']
                if proof:
                    keys={k for band in proof for k in band['keys']}
                    info['affected_ids']=[r['id']for r in rows if r['id']in keys]
                    info['scope']='one sufficient example per congested group or centred design'
                    info['layout_reason']=info['reason']
                    info['reason']=('按无边距整页上界，指定组内有圆心间距必小于 5.4 pt。请核对所列记录及版心。' if bounds['proof'] else '保留本模板居中统计通道时，同值点过多。不能据此否定其他排法。')
                write(OP/'limit.json',info)
                record.update(status='partial',limit='limit.json')
                raise ValueError(info['reason'])
            raise
        check.update(reread(dst,rows,dict(p,diameter_pt=3.4,gap_pt=2,dpi=300)))
    else:
        check=paint(dst,improve=True)
        base=parse(dst/'layout.json')
        oversize=base['size_pt'][1]>p['max_height_mm']*72/25.4+.001
        if oversize or (check['overlap_pairs'] and base['size_pt'][1]+1<p['max_height_mm']*72/25.4):
            alt=root/'higher'
            other=paint(alt,improve=True,full_height_mm=p['max_height_mm'])
            if oversize or (other['near_pairs']<=check['near_pairs'] and other['overlap_pairs']<check['overlap_pairs']):
                # Both are temporary renders in this invocation.
                dst.rename(root/'initial')
                alt.rename(dst)
                check=other
        need(parse(dst/'layout.json')['size_pt'][1]<=p['max_height_mm']*72/25.4+.001,'高度超限')
        check.update(reread(dst,rows,dict(p,diameter_pt=3.4,gap_pt=2,dpi=300),strict=False))
    index_marks(dst,rows,p)
    with (dst/'marks.csv').open(encoding='utf8',newline='')as f:
        used=set()
        for mark in csv.DictReader(f):
            i=int(mark['record'])
            row=ledger[i-1]
            need(i not in used and row['state']=='draw' and mark['id']==str(row['raw']['id'])
                 and mark['g']==str(row['raw']['group']) and mark['y']==str(row['raw']['value']),'读回的原记录不符')
            used.add(i)
            row['centre_pt']=[float(mark[k])for k in ('x_pt','y_pt')]
        need(len(used)==len(rows)==check['points'],'点数与查询不符')
    caption=dst/'caption.txt'
    description=caption.read_text(encoding='utf8')
    if check['overlap_pairs']:
        import xml.etree.ElementTree as ET
        from intervals import _pair_counts
        svg=ET.parse(dst/'figure.svg')
        group_counts=[]
        for i,label in enumerate(p['order']):
            group=svg.find(".//*[@id='raw"+str(i)+"']")
            xy=[(float(u.get('x')),float(u.get('y'))) for u in group.findall('.//{*}use')]
            group_counts.append(_pair_counts(xy)[1])
        need(sum(group_counts)==check['overlap_pairs'],'逐组遮叠与全图不符')
        check['pairs_by_group']=dict(zip(p['order'],group_counts))
        summary='；'.join(f'{name} 组 {n} 对'for name,n in check['pairs_by_group'].items()if n)
        description=description.split(' Overlap by category: ')[0]+'\n相交详情为'+summary+'。'
    lost=len(ledger)-len(rows)
    info=(f"\n来源为 {p['source']}，表 {p['table']}，测量列 {p['columns']['value']}（{p['unit']}）。"
          f"原表 {len(ledger)} 条，按指定码排除缺测 {lost} 条，图示 {len(rows)} 条，保留全部同值记录。"
          f"分类轴不代表连续时间。仅描述样本，分母 n−1，单例不估计标准差。"
          f"按纸面点径 3.4 pt 复核，组内圆点相交 {check['overlap_pairs']} 对，点心距小于 2 pt 的有 {check['near_pairs']} 对。"
          "点心位置从页面左上角计，以 pt 为单位。\n")
    caption.write_text(description+info,encoding='utf8')
    record['change_log'].append(dict(step='mean ± sample SD',unit=p['unit'],scale='linear',spacing=p['spacing'],overlap_pairs=check['overlap_pairs']))
    if check['overlap_pairs']:
        record['uncertainty'].append('有圆点相交，不能用肉眼可见圆点总数当样本量。')
    return check

def binding(obj):
    raw=json.dumps(obj,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(',',':')).encode()
    return hashlib.sha256(raw).hexdigest()

def original():
    source=Path(__file__).read_text(encoding='utf8')
    line="REPLAY_BINDING="+repr(REPLAY_BINDING)+"\n"
    need(source.count(line)==1,'无法核对重放程序')
    return source.replace(line,"REPLAY_BINDING="+"None\n")

def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--mapping',type=Path,help='核准的字段和版面，存放于工作区')
    args=cli.parse_args()
    os.environ['SOURCE_DATE_EPOCH']='946684800'
    OP.mkdir(exist_ok=True,parents=True)
    need(not any(OP.iterdir()),'请使用空输出目录')
    record=dict(case_id=None,status='blocked',sources={},change_log=[],uncertainty=['描述性图，不推断独立性。需人工核实字典、图种和授权。'])
    ledger=[]
    try:
        case=parse(IP/'case.json')
        record['case_id']=case['case_id']
        spec=case['output_contract']
        need(text(case['case_id']) and type(spec)==list and spec and all(map(text,spec)) and
             len(spec)==len(set(spec)) and set(spec)<=(set(record)|set(PRODUCTS)),'须另核交付合同和字段类型')
        locked=HERE/'approved.json'
        if REPLAY_BINDING is not None:
            need(locked.is_file() and not locked.is_symlink(),'缺少重放时的原始核准记录')
            need(not args.mapping,'重放不可替换核准映射')
            ref=parse(locked)
            need(binding(ref)==REPLAY_BINDING,'原始授权或映射已变化，先重新核实')
            p=ref['mapping']
        else:
            need(not locked.exists(),'原始入口不能混入重绘资料')
            need(args.mapping and not args.mapping.is_symlink() and args.mapping.resolve().parent==Path('/app/work'),'映射请放入 /app/work')
            p=parse(args.mapping)
        validate(p)
        inputs=snapshot(p,case)
        if 'task_sha256' in p:
            need(p['task_sha256']==inputs['task.md'],'任务已变，核实样本、图型、单位与组序后重建映射')
        record['sources']=dict(files=inputs,columns=p['columns'],source=p['source'])
        script=original()
        code={n:digest(HERE/n) for n in MODULES if n!='groups.py'}
        code['groups.py']=hashlib.sha256(script.encode()).hexdigest()
        approval=dict(mapping=p,files=inputs,code=code)
        if locked.exists():
            need(ref==approval,'输入或重绘代码有变，重新核实原工单')
        rows=retrieve(p,record,ledger)
        # Compare as typed values above. Convert category names for display
        # only. Keep IDs, typed raw values and the original approval intact.
        render_plan=dict(p,order=list(map(str,p['order'])))
        rows=[dict(r,group=str(r['group']))for r in rows]
        with tempfile.TemporaryDirectory()as tmp:
            root=Path(tmp)
            check=render(render_plan,rows,ledger,root,record)
            need(snapshot(p,case)==inputs,'运行中原件发生变化')
            package=root/'replay'
            package.mkdir()
            for n in MODULES:
                if n!='groups.py':
                    shutil.copyfile(HERE/n,package/n)
            line='REPLAY_BINDING='+'None\n'
            entry=script.replace(line,'REPLAY_BINDING='+repr(binding(approval))+'\n')
            (package/'groups.py').write_text(entry,encoding='utf8')
            write(package/'approved.json',approval)
            write(root/'ledger.json',ledger)
            deliver=[root/'ledger.json']+[f for k in ('fig','replay')for f in (root/k).iterdir()]
            write(root/'qa.json',dict(check=check,input=inputs,
                  files={str(f.relative_to(root)):digest(f)for f in sorted(deliver)}))
            shutil.copytree(root/'fig',OP/'fig')
            shutil.copytree(package,OP/'replay')
            shutil.copyfile(root/'qa.json',OP/'qa.json')
        record.update(PRODUCTS,status='complete')
    except Exception as e:
        record['issues']=[str(e)]
    if ledger:
        write(OP/'ledger.json',ledger)
        record['trace']='ledger.json'
    write(OP/'result.json',record)
    return 0 if record['status']=='complete'else 2

if __name__=='__main__':
    raise SystemExit(main())
