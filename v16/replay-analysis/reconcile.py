"""Full, signed-off snapshot versus a reordered column export. No imputation."""
import re
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from source import load

def require(ok,msg):
    if not ok:
        raise ValueError(msg)

def quote(name):
    return '"' + name.replace('"','""') + '"'

def equal(value, literal, kind):
    if kind=='text':
        return isinstance(value,str) and value==literal
    if kind=='integer':
        return (type(value) is int and re.fullmatch(r'[+-]?[0-9]+',literal) is not None
                and Decimal(literal)==value)
    if kind!='decimal' or type(value) not in (int,float):
        return False
    try:
        return (re.fullmatch(r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?',literal) is not None
                and Decimal(literal)==Decimal(str(value)))
    except InvalidOperation:
        return False

def compare(plan,paths,src):
    a=plan['archive']
    require(a.get('approved') is True and plan.get('mode')=='grouped' and 'mirror' in paths and
            not plan['missing'] and not any(k in plan for k in ('remove_exact','inference','sensitivity')),
            'Requires approved one-row records, complete fields, mirror and descriptive scope')
    if 'witness' in a:
        from contract import digest
        import hashlib,json
        proof=a['witness']
        files={str(q.relative_to(src)):digest(q)for q in src.rglob('*')if q.is_file()}
        require(proof['sources']==files,'签认时的原件摘要已变，请重新核准')
        draft=dict(plan,archive=dict(a,approved=False))
        del draft['archive']['witness']
        data=json.dumps(dict(sources=files,scope=proof['scope'],plan=draft),sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()
        require(hashlib.sha256(data).hexdigest()==proof['token'],'核准方案与执行计划不符')
    db,copy=paths['fact'],paths['mirror']
    f,m=plan['fact'],plan['mirror']
    C=f['columns']; E=m['columns']; fields=a['fields'];table=a['table']
    require(set(C) in ({'id','locator','group','value'},{'id','locator','group','value','unit'})
            and set(E)==set(C)-{'locator'} and len(set(C.values()))==len(C),'Check key, locator, group, value and unit roles')
    require(db!=copy and not m.get('sql') and f['unit']==m['unit']==plan['unit'] and
            f['basis']==m['basis']==plan['basis'],'Inconsistent mirror, unit or basis')
    require(all(s in plan['reference_files'] for s in (a['authority'],a['instruction'])),'Cite the task and dictionary')
    doc=(src/a['authority']).read_text(encoding='utf-8-sig').splitlines()
    aliases={c:s['alias']for c,s in fields.items()}
    require(len(set(aliases.values()))==len(fields) and all(aliases.get(C[t])==v for t,v in E.items()),
            'Column map conflicts with export roles')
    for c,s in fields.items():
        n=s['line']
        require(type(n)==int and 1<=n<=len(doc)and c in doc[n-1] and s['alias'] in doc[n-1]
                and s['kind']in ('text','decimal','integer'),f'Check {c} against dictionary line {n}')
    key,loc=C['id'],C['locator']
    require(fields[key]['kind']=='text' and fields[C['group']]['kind']=='text'
            and fields[C['value']]['kind'] in ('integer','decimal'),'Confirm key and group text and measurement type')
    if loc in fields:require(fields[loc]['kind']=='integer','Source locator must be integer')
    schema,_=load(db,"SELECT name FROM sqlite_master WHERE type='table' AND name=?",[table])
    require(len(schema)==1,'Specify one physical source table')
    sql='SELECT * FROM '+quote(table)+' ORDER BY '+quote(loc)
    left,meta=load(db,sql,[])
    right,wire=load(copy,None,[],m.get('delimiter',','))
    require(set(fields)|set(C.values())<=set(meta['columns']), 'Unknown source column')
    require(set(aliases.values())==set(wire['columns']),'Map every export field exactly once')
    first,last=a['source_range']
    require(type(first)==type(last)==int and last>=first,'Invalid inclusive source range')
    # Bind the actual analytic query to the full snapshot without running user SQL.
    query='SELECT '+', '.join(quote(x) for x in C.values())+' FROM '+quote(table)+' ORDER BY '+quote(loc)
    require(f.get('sql')==query and not f.get('params'),'Use a full table projection ordered by source locator')
    verify='SELECT '+quote(C['group'])+' AS category, COUNT(*) AS observed, AVG('+quote(C['value'])+') AS average FROM '+quote(table)+' GROUP BY '+quote(C['group'])+' ORDER BY '+quote(C['group'])
    require('verify_sql' not in plan or (plan['verify_sql']['sql']==verify and not plan['verify_sql'].get('params')),
            'Independent SQL must group the same complete table')
    issues=[];pairs=[];lookup=defaultdict(list);orig=defaultdict(list);lines=defaultdict(list)
    for row in left:
        require(type(row[key])is str and row[key].strip() and type(row[loc])is int,'Database needs text keys and integer sources')
        orig[row[key]].append(row);lines[row[loc]].append(row[key])
    for i,r in enumerate(right,2):
        lookup[r[aliases[key]]].append((i,r))
    if len(lines)!=last-first+1 or any(x<first or x>last for x in lines)or len(lines)!=len(left):
        issues.append(dict(kind='source_range',field=loc,expected=[first,last],actual=len(lines),
                           duplicated=[[x,y]for x,y in lines.items()if len(y)>1],outside=[x for x in lines if not first<=x<=last]))
    # Never collapse duplicates or let a one-to-many match propagate.
    for token in sorted(orig.keys()|lookup.keys()):
        rows,items=orig[token],lookup[token]
        where=dict(key=token,records=[i for i,r in items])
        if len(rows)!=1 or len(items)!=1:
            issues.append(dict(where,kind='duplicate' if max(len(rows),len(items))>1 else 'missing',
                    source=rows[0][loc] if len(rows)==1 else None,db_sources=[r[loc]for r in rows],field=key,
                    export_field=aliases[key],missing_side='database' if not rows else 'export' if not items else None))
            continue
        x=rows[0];i,y=items[0];where['source']=x[loc]
        pairs.append(dict(where,first_line=wire['csv_first_lines'][i-2]))
        for c,s in fields.items():
            other=s['alias']
            if not equal(x[c],y[other],s['kind']):
                issues.append(dict(where,kind='value',field=c,export_field=other,database=x[c],export=y[other]))
        if 'unit' in C and x[C['unit']]!=plan['unit']:
            issues.append(dict(where,kind='unit',field=C['unit'],database=x[C['unit']],expected=plan['unit']))
    proof=dict(sqlite=meta,export=wire,fields=fields,pairs=pairs,issues=issues,
               compared=len(pairs)*len(fields),scope='one-to-one by text key; no removal',
               recovery='逐项核实原库与导出两端，查明字段与编号，重新签发一致的来源后在新目录重跑，勿拼接或猜值。')
    return left,right,proof
