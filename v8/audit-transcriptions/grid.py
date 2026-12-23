"""Optional named keys and an independent, closed list of expected cells."""
import re
from collections import Counter,defaultdict
from engine import mapping,require,records
from contract import source_name,verify_bytes
from sheets import META

def check_keys(cols,schema,where):
    names=mapping(cols,where)
    require(names.keys()==schema.keys() and all(type(n)is str and n.strip() for n in names.values())
            and len(set(names.values()))==len(names),where,'须逐一列出不同的键字段 '+str(list(schema)))
    return [names[k]for k in schema]

def interpret(raw,schema):
    values,edits,errors=[],[],[]
    for text,(role,kind) in zip(raw,schema.items(),strict=True):
        x=text.strip()
        if not x:
            errors.append(dict(field=role,problem="blank"))
        elif kind=="exact":
            x=text
        elif kind=="trim_casefold":
            x=x.casefold()
        elif kind=="year":
            if not re.fullmatch("[0-9]{4}",x) or x=="0000":
                x=""
                errors.append(dict(field=role,problem="year"))
        elif kind=="month":
            if not re.fullmatch("[0-9]{1,2}",x) or not 1<=int(x)<=12:
                x=""
                errors.append(dict(field=role,problem="month"))
            else:
                x=x.zfill(2)
        if x!=text:
            edits.append(dict(field=role,rule=kind,before=text,after=x))
        values.append(x)
    return values,edits,errors

def configure(plan):
    if 'key_schema'not in plan:
        require('expected_cells'not in plan,'expected_cells','须先提供 key_schema')
        return None
    rules=mapping(plan['key_schema'],'key_schema')
    require(rules and 'key_ops' not in plan,'key_schema','不能同时使用全键操作，字段定义不可空')
    for role,rule in rules.items():
        require(role and role.strip()==role and rule in ('exact','trim','trim_casefold','year','month'),
                'key_schema.'+role,'角色名或处理规则无效')
    for i,t in enumerate(plan['tables']):
        columns=t['columns']
        columns['key']=check_keys(columns.get('key'),rules,f'tables[{i}].columns.key')
    return rules

class Grid:
    def __init__(self,plan,schema,rules,root,read):
        self.schema=schema
        self.cells={}
        self.file=None
        if 'expected_cells' not in plan:
            return
        name='expected_cells'
        tab=mapping(plan[name],name)
        unknown=set(tab)-META-{'mode','columns','encoding','delimiter'}
        require(not unknown and tab.get('mode')=='closed', name,'只接受明确的完整范围和已知选项')
        file=source_name(tab,name,root)
        reserved={t['file']for t in plan['tables']}|{t['file']for t in plan.get('rule_tables',{}).values()}
        require(file==tab.get('file')and file not in reserved and file not in ('dictionary.json','case.json','task.md'),
                name,'范围清单必须为独立原件')
        require('sha256'in tab,name,'需核准独立来源的 sha256')
        data=read(file)
        verify_bytes(tab,data,name,file)
        for other in sorted(reserved):
            raw=read(other)
            require(not (root/file).samefile(root/other) and raw!=data,name,
                    f'{file} 与 {other} 是同一文件或相同副本，须核准独立清单')
        self.file=file
        fields=mapping(tab.get('columns'),name+'.columns')
        require(set(fields)=={'key','metric','ref'},name,'仅接受键、指标和出处，不接收答案值')
        names=check_keys(fields['key'],schema,name+'.key')+[fields['metric'],fields['ref']]
        require(all(type(s)is str and s.strip()for s in names)and len(names)==len(set(names)),name,'字段须各不相同')
        sep=tab.get('delimiter',',')
        require(type(sep)is str and len(sep)==1 and sep not in '\0\r\n"',name,'分隔符不合法')
        try:
            content=data.decode(tab.get('encoding','utf-8-sig'))
        except (UnicodeError,LookupError,TypeError) as exc:
            raise ValueError(file+' 清单解码失败')from exc
        reader=records(content,sep,file)
        header=next(reader,[])
        require(len(header)==len(names)and set(header)==set(names),file+'#1','表头缺失、重复或含其他列')
        idx=[header.index(n)for n in names]
        for i,row in enumerate(reader,2):
            loc=f'{file}#{i}'
            require(len(row)==len(header),loc,'行宽与表头不符')
            *raw,metric,ref=[row[j] for j in idx]
            key,edits,errors=interpret(raw,schema)
            require(not errors and ref.strip() and metric in rules,loc,'键、指标或来源位置无效')
            token=(tuple(key),metric)
            if token in self.cells:
                raise ValueError(f'{loc} 与 {file}#{self.cells[token]["record"]} 规范化后是同一位置')
            self.cells[token]=dict(record=i,ref=ref,metric=metric,key_raw=raw,key=key,edits=edits)
        require(self.cells,file,'清单无项目，无法确认范围')

    def apply(self,r):
        key,edits,errors=interpret(r['key_raw'],self.schema)
        r.update(key=key,key_edits=edits,key_errors=errors,expected_record=None)
        if edits:
            r['changes'].append("key_fields")
        if errors:
            return "invalid_key" if any(e['problem']!='blank'for e in errors) else "missing_key"
        if self.file:
            match=self.cells.get((tuple(key),r['metric']))
            if match is None:
                return "outside"
            r['expected_record']=match['record']
        return None

    def summarize(self,rows,usable):
        recs=defaultdict(list)
        outside=[];bad=[]
        for r in rows:
            # Rebuild membership from the original components. Do not use
            # the classification itself to decide which rows to check.
            where=f"原行 {r['id']}"
            key,edits,errors=interpret(r["key_raw"],self.schema)
            require((key,edits,errors)==(r['key'],r['key_edits'],r['key_errors']),where,'键投影不符')
            token=(tuple(key),r['metric'])
            slot=self.cells.get(token)
            expect=slot["record"] if slot else None
            require(r["expected_record"]==expect,where,"登记定位不符")
            if errors:
                hold="invalid_key" if any(e["problem"]!="blank"for e in errors)else "missing_key"
            elif self.file and not slot:
                hold="outside"
            else:
                hold=None
            if hold:
                require(r["decision"]==hold and r["group"]is None and r["group_size"]==0 and
                        hold in r["events"],where,"隔离项不符")
            else:
                require(r["decision"]in ("keep","exclude","duplicate","conflict") and r["group_size"]>=1,
                        where,"应归组项被隔离")
            if r['decision']in ('invalid_key','missing_key'):bad.append(r['id'])
            elif r['decision']=='outside':outside.append(r['id'])
            elif self.file:
                t=self.cells[(tuple(r['key']),r['metric'])]
                require(r['expected_record']==t['record'],'清单','行号错配')
                recs[t['record']].append(r)
        base=dict(fields=list(self.schema),policies=self.schema,file=self.file,invalid_ids=bad)
        if not self.file:
            return dict(base,mode="unbounded")
        counts=Counter();by=defaultdict(Counter);entries=[]
        for entry in self.cells.values():
            matches=recs[entry['record']]
            ids=[r['id']for r in matches]
            kept=[r['id']for r in matches if r['decision']=='keep']
            actions=[r['decision']for r in matches]
            if not matches:state='absent'
            elif kept:state='usable'
            elif actions==['exclude']:state='nonpoint'
            else:
                require(len(ids)>1 and set(actions)=={'conflict'},'清单','无法解释的组')
                state='conflict'
            require(len(kept)<=1,'清单','同一位置多个可用点')
            counts[state]+=1;by[entry['metric']][state]+=1
            entries.append(dict(entry,state=state,ids=ids,kept=kept[0]if kept else None))
        require(sorted(bad+outside+[i for v in entries for i in v['ids']])==list(range(1,len(rows)+1)),
                '清单','来源行未逐一对账')
        for match in recs.values():
            require(all(q['group']==match[0]['id'] and q['group_size']==len(match) for q in match),
                    '清单','组来源或大小不一致')
        require(counts['usable']==usable and sum(counts.values())==len(self.cells),'清单','数目不一致')
        def summary(c):
            return dict(total=sum(c.values()),**{k:c[k]for k in ('usable','nonpoint','conflict','absent')})
        return dict(base,mode='closed',counts=summary(counts),by_metric={k:summary(t)for k,t in by.items()},
                    outside_ids=outside,entries=entries)

def display(g,esc):
    lines=['','## 联合键和应有位置','',
        '字段依次为 '+'、'.join(esc(n)+'（'+esc(g['policies'][n])+'）' for n in g['fields'])+'。'
        +f"键不全或非法的来源有 {len(g['invalid_ids'])} 条。"]
    if not g['file']:
        lines.append('没有核准的完整清单，仅按已读到的记录核对，无法判断整项漏录。')
        return '\n'.join(lines)+'\n'
    lines.extend(['','按 '+esc(g['file'])+' 逐项核对。行号含表头，已到但非点包括缺测码、限定和其他不能用作点的状态。'
        '同一位置多次转录只计一项。额外来源另列，未为未到位置补造测量。','',
        '|范围|应有|可用|已到但非点|冲突|未到|','|---|---:|---:|---:|---:|---:|'])
    for name,s in [('合计',g['counts']),*list(g['by_metric'].items())]:
        lines.append(f"|{esc(name)}|{s['total']}|{s['usable']}|{s['nonpoint']}|{s['conflict']}|{s['absent']}|")
    lines.extend(['',f"清单外来源 {len(g['outside_ids'])} 条。清单内各位置和原行见 qc.json 的 coverage.entries。"
                 '未到位置无原行。清单外、无效键的全部来源 id 分别见 outside_ids 和 invalid_ids。'])
    gaps=[e for e in g['entries'] if e['state']=='absent']
    if len(gaps)==g['counts']['total']:
        lines.append('**清单与转录没有任何匹配项。请先复核来源、表头和键定义，不能据此断言原文全部缺测。**')
    for e in gaps[:10]:
        lines.append(f"- 未到，清单第 {e['record']} 行，{esc(e['metric'])}，{esc(e['ref'])}。")
    if len(gaps)>10:lines.append(f"另有 {len(gaps)-10} 项未到，详见完整清单。")
    return '\n'.join(lines)+'\n'
