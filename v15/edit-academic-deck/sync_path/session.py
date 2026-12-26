"""Check signed observation identity against slide, notes and native relationships."""
import re
from collections import defaultdict
from openpyxl.utils import range_boundaries,get_column_letter
from sync import NS,RID,must,one,value,Pack,locate_cells,norm
TAG=re.compile(r'\[Run\s+([^\[\]\n]+)\]',re.I)
def run_labels(root):
    return {hit.strip() for s in root.iterfind('.//p:sp',NS) for hit in TAG.findall(value(s))}
def relation(d,p,node,role):
    key=node.get(RID)
    must(key in d.links.get(p,{}),f'{p} 来源关系缺失或为外链 {key}')
    kind,q=d.links[p][key]
    must(kind==role and q in d.raw,f'{p} {key} 关系未指向 {role}')
    return q
def register(deck,pages,records,allowed):
    if not any('run' in r for r in records.values()):return None
    must(len(records)==1,'多场次联动需逐笔确认，本入口只核单条签发记录')
    record=next(iter(records.values()));target=record['run']
    must(target and record.get('worksheet'),'跨页核对需签发 run 和 worksheet')
    rows={};users=defaultdict(list);charts=defaultdict(list)
    for i,page in enumerate(pages,1):
        root=deck[page]
        figs=root.findall('.//c:chart',NS)
        ids=run_labels(root)
        links=[p for t,p in deck.links.get(page,{}).values() if t=='notesSlide']
        note_ids=set().union(*(run_labels(deck[p]) for p in links))
        if not figs and not ids and not note_ids:continue
        where=f'P{i}'
        must(len(ids)==1 and note_ids==ids and len(links)==1,
             where+' 需在页面和讲稿中核清同一 [Run …] 标记')
        run=next(iter(ids))
        fig=one(figs,where+' 场次只支持一张原生图')
        chart=relation(deck,page,fig,'chart')
        ext=one(deck[chart].findall('c:externalData',NS),where+' 图表数据源')
        wb=relation(deck,chart,ext,'package')
        book=Pack(deck.raw[wb])
        name=one((n for n in book['xl/workbook.xml'].findall('x:definedNames/x:definedName',NS)
                  if n.get('name','').casefold()=='run_id'),where+' 工作簿 run_id')
        formula=name.text or ''
        must(name.get('localSheetId') is None and '!' in formula and ':' not in formula.rsplit('!',1)[1],
             where+' run_id 必须为整簿命名的一个登记格')
        _,addr,token,_=locate_cells(book,formula,0)
        must(run==token,f'{where} 来源冲突，页面及讲稿 Run {run}，{wb} {addr} 的 run_id 是 {token}')
        rows[i]=dict(run=run,registered_at=addr,chart=chart,workbook=wb,signed=(run==target))
        users[wb].append(i);charts[chart].append(i)
    must(any(u['signed']for u in rows.values()),'没有找到已签发的场次 '+target)
    for i,q in rows.items():
        wb,chart=q['workbook'],q['chart']
        q['workbook_pages']=users[wb]
        q['chart_pages']=charts[chart]
        if not q['signed']:continue
        locked=[n for n in users[wb] if n not in allowed or not rows[n]['signed']]
        must(not locked,f"P{i} Run {target} 的工作簿 {wb} 还关联未授权页 {locked}，不可修改共享来源")
        must(i in allowed,f'P{i} Run {target} 不在可改范围')
        must(len(charts[chart])==deck.incoming[chart],
             f'P{i} 图部件 {chart} 有未登记引用，需单独确认')
        must(deck.incoming[wb]==len({rows[u]['chart'] for u in users[wb]}),f'P{i} {wb} 的使用者未全部绑定')
    return rows

def direct_header(book,ref,title,where):
    """Only an adjacent real header supports a literal series title."""
    f=ref.findtext('c:f',None,NS)
    tab,rg=f.rsplit('!',1)
    a,b,c,d=range_boundaries(rg)
    must(a==c and b>1 and d>=b,where+' 直接标题仅支持带上方表头的纵列')
    _,addr,header,_=locate_cells(book,tab+'!'+get_column_letter(a)+str(b-1),0)
    must(norm(header)==norm(title),f'{where} 直接标题与 {addr} 表头不符')
    return addr

def coverage(rows,log,owners):
    if rows is None:return
    for i,info in rows.items():
        if not info['signed']:continue
        events=[e for e in log if e['page']==i]
        for k in ('body','table','notes'):
            one((e for e in events if e['kind']==k),f'P{i} Run {info["run"]} 需唯一定位 {k}')
        charts=[e for e in events if e['kind']=='chart']
        must(charts and all(e['part']==info['chart'] for e in charts),
             f'P{i} Run {info["run"]} 缺本页图读数，其他页不可替代')
        owner=one((z for k,z in owners.items()if k[0]==info['workbook']),f'P{i} 缺原生数据格')
        info.update(owner)
