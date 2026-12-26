"""Patch authorized leaf values, replay every lookup on the saved package."""
import csv, io, re, posixpath as path
from collections import Counter
from decimal import Decimal
from zipfile import ZipFile, ZIP_DEFLATED
from lxml import etree as E
from openpyxl.utils import range_boundaries, get_column_letter
from slide_scope import resolve_locks,check_target,allowlist

NS = {k:'http://schemas.openxmlformats.org/'+v for k,v in
      dict(p='presentationml/2006/main', a='drawingml/2006/main',
           c='drawingml/2006/chart', x='spreadsheetml/2006/main',
           r='officeDocument/2006/relationships').items()}
RID='{'+NS['r']+'}id'
NUM=r'[+-]?(?:\d+(?:\.\d+)?|\.\d+)'
def must(ok,msg):
    if not ok:
        raise ValueError(msg)
def norm(s):
    return re.sub(r'\s+','',s.translate(str.maketrans('（）％［］','()%[]')))
def value(n):
    return ''.join(t.text or '' for t in n.iterfind('.//a:t',NS))
def one(it,msg):
    items=list(it)
    must(len(items)==1,f'{msg} 匹配数 {len(items)}')
    return items[0]

class Pack:
    def __init__(self,data):
        with ZipFile(io.BytesIO(data)) as z:
            must(len(z.namelist())==len(set(z.namelist())), 'ZIP 同名部件')
            self.raw={p:z.read(p) for p in z.namelist()}
        self.tree={}
        self.edits={}
        self.links={}
        self.incoming=Counter()
        for p in self.raw:
            if not p.endswith('.rels'): continue
            folder,leaf=path.split(p)
            src=path.join(path.dirname(folder),leaf[:-5])
            for r in self[p]:
                if r.get('TargetMode')=='External': continue
                dest=path.normpath(path.join(path.dirname(src),r.get('Target'))).lstrip('/')
                self.links.setdefault(src,{})[r.get('Id')]=(r.get('Type').split('/')[-1],dest)
                self.incoming[dest]+=1
    def __getitem__(self,p):
        if p not in self.tree:
            self.tree[p]=E.fromstring(self.raw[p], E.XMLParser(resolve_entities=False,no_network=True))
        return self.tree[p]
    def resolve(self,p,n,exclusive=False):
        dst=self.links[p][n.get(RID)][1]
        must(not exclusive or self.incoming[dst]==1,'共享部件 '+dst)
        return dst
    def save(self,p):
        self.edits[p]=E.tostring(self[p],encoding='UTF-8',xml_declaration=True,standalone=True)
    def dump(self):
        b=io.BytesIO()
        with ZipFile(b,'w',ZIP_DEFLATED) as z:
            for p,data in self.raw.items():
                z.writestr(p,self.edits.get(p,data))
        return b.getvalue()

def corrections(file):
    rules={}
    with (io.StringIO(file.decode('utf-8-sig'),newline='') if isinstance(file,bytes)
          else file.open(encoding='utf-8-sig',newline='')) as f:
        reader=csv.DictReader(f)
        fields=reader.fieldnames or []
        must(len(set(fields))==len(fields),'签发列名称重复，请核实来源')
        must(not set(fields)-set('condition metric unit old new source worksheet run'.split()),'签发列含其他信息，先核准字段与限制')
        must(not any(k.strip().casefold()=='worksheet' and k!='worksheet' for k in fields),
             '签发工作表列名不明确，应确认 worksheet，不能忽略')
        for i,r in enumerate(reader,2):
            if r.get('worksheet'):
                must(r['worksheet']==r['worksheet'].strip(),f'CSV 行 {i} worksheet 有首尾空格，须核实表名原文')
            must(all((r.get(k) or '').strip() for k in 'condition metric unit old new source'.split()),f'CSV 行 {i} 缺值或来源')
            for k in list(r): r[k]=r[k].strip()
            key=tuple(norm(r[k]) for k in ['condition','metric','unit'])
            if key in rules:
                raise ValueError(f'{key} 重复或冲突，CSV 行 {rules[key]["line"]} 和 {i}')
            must(all(re.fullmatch(NUM,r[k]) for k in ('old','new')),f'CSV 行 {i} 非十进制')
            rules[key]=dict(r,line=i)
    must(rules,'无更正记录')
    return rules

def locate_cells(book,formula,index):
    name,rng=formula.rsplit('!',1)
    if name.startswith("'"): name=name[1:-1].replace("''","'")
    a,b,c,d=range_boundaries(rng)
    must((a==c or b==d) and 0<=index<=max(c-a,d-b),'非常规引用 '+formula)
    addr=get_column_letter(a+index*(a!=c))+str(b+index*(b!=d))
    p='xl/workbook.xml'
    sheet=one((n for n in book[p].findall('x:sheets/x:sheet',NS) if n.get('name')==name),name)
    page=book.resolve(p,sheet)
    cell=one(book[page].iterfind(f'.//x:c[@r="{addr}"]',NS),name+'!'+addr)
    must(cell.find('x:f',NS) is None,'引用公式单元格 '+addr)
    v=cell.find('x:v',NS)
    t=cell.get('t','n')
    text=lambda n: ''.join(e.text or '' for e in n.iterfind('.//x:t',NS))
    if t=='s': s=text(book['xl/sharedStrings.xml'][int(v.text)])
    elif t=='inlineStr': s=text(cell)
    else: s=v.text
    return page,name+'!'+addr,s,v if t=='n' else None

def splice(nodes,start,end,new):
    # Helium run mapping: preserve the decimal separator in its own run
    # even when the integer part gains or loses digits.
    original=''.join(n.text or '' for n in nodes)[start:end]
    must(re.fullmatch(NUM,original) and re.fullmatch(NUM,new),'可编辑范围不是独立十进制数')
    old_dot=original.find('.')
    new_dot=new.find('.')
    def anchor(i):
        if i==0:return 0
        if i==len(original):return len(new)
        if old_dot!=-1 and new_dot!=-1:
            if i>=old_dot:return min(len(new),new_dot+i-old_dot)
            must(i<new_dot,'整数变短跨多个强调区，须核对逐位样式')
            return i
        must(len(original)==len(new),'非同小数格式且跨片段，须复核')
        return i
    pos=0
    for t in nodes:
        s=t.text or ''
        lo=max(start-pos,0);hi=min(end-pos,len(s))
        if lo<hi:
            piece=new[anchor(pos+lo-start):anchor(pos+hi-start)]
            t.text=s[:lo]+piece+s[hi:]
        pos+=len(s)

def tokens(deck,pages):
    conditions,metrics=set(),set()
    def label(t):
        m=re.match(r'(.+?)\s*[(（\[［/]',t.strip())
        if m: metrics.add(m[1].strip())
    for p in pages:
        for tab in deck[p].iterfind('.//a:tbl',NS):
            rows=tab.findall('a:tr',NS)
            if not rows: continue
            for tc in rows[0].findall('a:tc',NS)[1:]: label(value(tc))
            for row in rows[1:]:
                cells=row.findall('a:tc',NS)
                if cells: conditions.add(value(cells[0]).strip())
        for k,d in deck.links.get(p,{}).values():
            if k!='chart': continue
            for ser in deck[d].iterfind('.//c:ser',NS):
                label(ser.findtext('c:tx/c:strRef/c:strCache/c:pt/c:v','',NS))
                for n in ser.iterfind('c:cat//c:pt/c:v',NS):
                    if n.text: conditions.add(n.text.strip())
    return conditions,metrics

def sentences(text,r,index):
    def token(s,left=True):
        prefix=r'(?<![A-Za-z0-9_])(?<![A-Za-z0-9][-_/])' if left and s[0].isascii() and s[0].isalnum() else ''
        suffix=r'(?![A-Za-z0-9_]|[-_/][A-Za-z0-9])' if s[-1].isascii() and s[-1].isalnum() else ''
        return prefix+r'\s*'.join(map(re.escape,s.split()))+suffix
    def binds(segment,key,known):
        target=r[key]
        if target not in segment and not re.search(token(target),segment): return False
        # Match the longest full name first, protecting suffix and prefix collisions.
        terms=sorted({t for t in known if t}|{target},key=lambda t:(-len(t),t))
        seen={norm(m[0]) for m in re.finditer('|'.join(token(t) for t in terms),segment)}
        if norm(target) not in seen: return False
        must(len(seen)==1,'比较句中的多个候选 '+str(sorted(seen)))
        return True
    unit=token(r['unit'].replace('％','%'),False)
    pattern=r'(?<![a-zA-Z0-9.+\-])('+NUM+r')\s*'+unit
    for match in re.finditer(r'[^。；;!！?\n？]+',text.replace('％','%')):
        s=match[0]
        candidates=list(re.finditer(pattern,s))
        for m in candidates:
            before=s[:m.start()]
            local=re.split(r'[,，]|(?<=\.)\s+',before)[-1]
            ctx=local if len(candidates)>1 else s
            if not (binds(ctx,'condition',index[0]) and binds(ctx,'metric',index[1])): continue
            must(not re.search(pattern,local),'同句多值，需人工定位')
            yield match.start()+m.start(1),match.start()+m.end(1)

def chart_label(series,idx,spot):
    show=False
    fmt=None
    for parent in [series.getparent(),series]:
        labels=parent.find('c:dLbls',NS)
        if labels is None: continue
        for entry in [labels]+[n for n in labels.findall('c:dLbl',NS)
                               if n.find('c:idx',NS).get('val')==str(idx)]:
            must(entry.find('c:tx',NS) is None and not entry.xpath('.//*[local-name()="datalabelsRange"]'),
                 spot+' 手工标签或外部标签范围，需人工定位')
            num=entry.find('c:numFmt',NS)
            if num is not None: fmt=num.get('formatCode')
            node=entry.find('c:showVal',NS)
            if node is not None: show=node.get('val','1') in ('1','true')
            delete=entry.find('c:delete',NS)
            if delete is not None and delete.get('val','1') in ('1','true'): show=False
    return dict(show_value=show,label_format=fmt)

def audit(before,after,log):
    # Reverse just the permitted numeric edits, then compare each XML tree in full.
    expected={}
    for e in log:
        for leaf in e['leaf_edits']:
            key=(e['part'],leaf['path'])
            must(key not in expected,'重复写入 '+str(key))
            expected[key]=(leaf['before'],leaf['after'])
    count=len(expected)
    def compare(a,b,prefix=''):
        must(a.raw.keys()==b.raw.keys(),'部件清单变动')
        for p,raw in a.raw.items():
            if b.raw[p]==raw: continue
            name=prefix+p
            if p.lower().endswith('.xlsx'):
                compare(Pack(raw),Pack(b.raw[p]),name+'!')
                continue
            old,new=a[p],b[p]
            for n in new.iter():
                if E.QName(n).localname not in ('t','v'): continue
                key=(name,n.getroottree().getpath(n))
                if key not in expected: continue
                x,y=expected.pop(key)
                must((n.text or '')==y,'落盘值异常 '+str(key))
                n.text=x
            must(E.tostring(old,method='c14n')==E.tostring(new,method='c14n'),'存在额外内容或样式变动 '+name)
    compare(Pack(before),Pack(after))
    must(not expected,'缺失授权修改 '+str(list(expected)[:1]))
    return count

def apply(data,w,rules,stage):
    writing=stage=='write'
    deck=Pack(data)
    pres='ppt/presentation.xml'
    pages=[deck.resolve(pres,n) for n in deck[pres].findall('p:sldIdLst/p:sldId',NS)]
    count=len(pages)
    must(count==w['count']==len(w['durations']) and all(t>0 for t in w['durations']),'页数/时间冲突')
    index=tokens(deck,pages)
    must(type(w['allow_notes']) is bool and all(type(a) is int for a in w['edit_pages']+w['frozen']),'页码或备注授权类型有误')
    must(len(set(w['edit_pages']+w['frozen']))==len(w['edit_pages']+w['frozen']),'编辑页或锁定页重复')
    locks=resolve_locks(deck,pages,NS,w)
    permitted=allowlist(deck,pages,NS,w)
    allowed=set(w['edit_pages'])
    frozen=set(w['frozen'])
    must(not allowed&frozen and allowed|frozen<=set(range(1,count+1)),'页码授权冲突')
    from session import register,direct_header,coverage
    sessions=register(deck,pages,rules,allowed)
    owners={}
    log=[]
    plan=[]
    books={}
    # One signed line authorizes one physical origin; multiple visual
    # representations may read that cell, never several separate runs.
    origins={}
    offered={}
    def update(kind,where,r,s,change,part,nodes,**extra):
        if sessions is not None:
            must(i in sessions and sessions[i]['signed'],f'P{i} 有未绑定的同名读数，须核对场次')
        before={n:n.text or '' for n in nodes}
        label=f'P{i} {kind} {where}'
        must(re.fullmatch(NUM,s or '') and Decimal(s) in (Decimal(r['old']),Decimal(r['new'])),
             f"{label} 实得 {s}，CSV 行 {r['line']} 期望 {r['old']} → {r['new']}")
        # Cached numbers and XLSX numeric cells do not store display precision.
        # Only a deliberate precision change can justify a text-only rewrite.
        changed=Decimal(s)!=Decimal(r['new'])
        if (kind in ('table','body','notes') and r['old']!=r['new']
            and Decimal(r['old'])==Decimal(r['new']) and s!=r['new']):
            changed=True
        mirror=(kind=='chart' and sessions is not None and sessions[i]['chart_pages'][0]!=i)
        if mirror:
            extra.update(shared_view_of=sessions[i]['chart_pages'][0],linked_change=changed)
        if changed:
            must(stage!='verify',label+' 回读不符')
            if kind!='notes': check_target(i,shape,NS,locks,label,permitted)
            must(i in allowed and (kind!='notes' or w['allow_notes'] is True),label+' 未授权')
            if writing and not mirror: change(r['new'])
        if i in allowed:
            if permitted is not None and changed:
                extra['authority']='allow_notes' if kind=='notes' else 'authorized_shapes'
            edits=[dict(path=n.getroottree().getpath(n),before=x,after=n.text or '') for n,x in before.items() if x!=(n.text or '')]
            log.append(dict(page=i,shape_id=int(nv.get('id')),kind=kind,location=where,part=part,
                            leaf_edits=edits,before=s,after=r['new'] if changed else s,
                            shape_name=nv.get('name',''),changed=changed and not mirror,
                            object_locked=(i in frozen or any((i,int(t.get('id'))) in locks for t in
                                shape.xpath('./*/p:cNvPr|ancestor::p:grpSp/p:nvGrpSpPr/p:cNvPr',namespaces=NS))),
                            **extra,**r))
    def chart(p,where):
        from linked import shared_views
        seen={}
        mirror=sessions is not None and sessions[i]['chart_pages'][0]!=i
        # Verify each chart consumer against original bytes, without a second edit.
        root=(E.fromstring(deck.raw[p],E.XMLParser(resolve_entities=False,no_network=True))
              if mirror and writing else deck[p])
        for series in root.iterfind('.//c:ser',NS):
            title=series.findtext('c:tx/c:strRef/c:strCache/c:pt/c:v',None,NS)
            direct=not title
            if direct and sessions is not None:title=series.findtext('c:tx/c:v','',NS)
            if not title: continue
            for (condition,metric,unit),r in rules.items():
                if not header(title,metric,unit): continue
                pts=series.findall('c:cat/c:strRef/c:strCache/c:pt',NS)+series.findall('c:cat/c:numRef/c:numCache/c:pt',NS)
                matches=[n for n in pts if norm(n.findtext('c:v','',NS))==condition]
                if not matches: continue
                idx=int(one(matches,'图表类别 '+condition).get('idx'))
                spot=f'{where} {title} [{idx}]'
                ref=series.find('c:val/c:numRef',NS)
                point=one(ref.findall(f'c:numCache/c:pt[@idx="{idx}"]/c:v',NS),spot)
                wb=deck.resolve(p,one(root.findall('c:externalData',NS),spot),sessions is None)
                if sessions is not None:
                    must(sessions[i]['workbook']==wb and sessions[i]['chart']==p,spot+' 图与已验证工作簿关系变化')
                    # Each chart compares its cache against the ORIGINAL workbook,
                    # even when another authorized view has already staged an edit.
                    book=Pack(deck.raw[wb])
                else:
                    if wb not in books: books[wb]=Pack(deck.raw[wb])
                    book=books[wb]
                def cell(ref,k):
                    return locate_cells(book,ref.findtext('c:f',None,NS),k)
                # Resolve the worksheet through the actual workbook relationship
                # before treating matching labels as evidence of a shared source.
                sheet,addr,got,v=cell(ref,idx)
                line=r['line']
                origin=addr.rsplit('!',1)[0]
                offered.setdefault(line,set()).add(addr)
                if 'worksheet' in r:
                    must(bool(r['worksheet']),f"{spot} CSV 行 {line} 未指明 worksheet，须核准唯一来源工作表，不能按同名或同值推定")
                    if r['worksheet']!=origin:continue
                binding=(wb,sheet,addr)
                if i in allowed:
                    if sessions is not None:
                        # Same signed run, worksheet and A1 coordinate. Physical
                        # workbooks can differ, and remain independently editable.
                        binding=(r['run'],origin,addr)
                    previous=origins.setdefault(line,binding)
                    must(previous==binding,
                         f"{spot} CSV 行 {line} 对应多个读数源 {previous[2]} 和 {addr}，须指明唯一 worksheet 和源格")
                for ref_name,k,expect in [('tx',0,title),('cat',idx,condition)]:
                    if ref_name=='tx' and direct:
                        direct_header(book,ref,title,spot)
                        continue
                    key_part,key_addr,key_value,_=cell(series.find('c:'+ref_name,NS)[0],k)
                    if 'worksheet' in r:
                        must(key_part==sheet,f'{spot} 表头或类别 {key_addr} 与已签发的 {addr} 跨表，需确认')
                    must(norm(key_value)==norm(expect),f'{spot} 工作簿 {key_addr} 键冲突 {key_value}')
                must(v is not None,addr+' 非数值单元格')
                must(Decimal(got)==Decimal(point.text),f"{spot} 缓存 {point.text} 与 {addr} {got} 冲突")
                if (sheet,addr) in seen:
                    must(seen[sheet,addr]==r['line'],spot+' 共用同一格的签发行冲突 '+addr)
                    continue
                seen[sheet,addr]=r['line']
                linked=list(shared_views(root,series,idx,book,sheet,addr,got,title,condition,spot))
                update('chart',spot,r,point.text,lambda x:setattr(point,'text',x),p,[point],index=idx,**chart_label(series,idx,spot))
                for label,linked_point,info in linked:
                    update('chart',label,r,linked_point.text,
                           lambda x,n=linked_point:setattr(n,'text',x),p,[linked_point],**info)
                target=(wb,sheet,addr)
                if sessions is not None and target in owners:
                    must(owners[target]['before']==got and owners[target]['new']==r['new'],spot+' 多页同格读数冲突')
                    if writing and not mirror and i in allowed and Decimal(got)!=Decimal(r['new']):deck.save(p)
                else:
                    owners[target]=dict(source_page=i,cell=addr,before=got,new=r['new'])
                    update('workbook',spot+' '+addr,r,got,lambda x:setattr(v,'text',x),wb+'!'+sheet,[v],cell=addr,formula=ref.findtext('c:f',None,NS))
                    if writing and i in allowed and Decimal(got)!=Decimal(r['new']):
                        deck.save(p)
                        book.save(sheet)
                        deck.edits[wb]=book.dump()
    def header(s,m,u):
        return norm(s) in (f'{m}({u})',f'{m}[{u}]',f'{m}/{u}')
    for i,page in enumerate(pages,1):
        where=page
        begin=len(log)
        try:
            root=deck[page]
            parts=[page]+[d for k,d in deck.links.get(page,{}).values() if k=='notesSlide']
            if sessions is not None and i in sessions and not sessions[i]['signed']:
                plan.append(dict(page=i,title=None,seconds=w['durations'][i-1],editable=i in allowed,
                                 source=page,claims=[],session=sessions[i]))
                continue
            for part in parts:
                notes=part!=page
                if notes: must(deck.incoming[part]==1,'共享备注 '+part)
                for shape in deck[part].xpath('.//p:sp|.//p:graphicFrame',namespaces=NS):
                    nv=shape.find('.//p:cNvPr',NS)
                    where=nv.get('name','')+'#'+nv.get('id')
                    tab=shape.find('.//a:tbl',NS)
                    ch=shape.find('.//c:chart',NS)
                    if ch is not None:
                        must(not notes,where+' 备注内图表')
                        chart(deck.resolve(part,ch,sessions is None),where)
                    elif tab is not None:
                        rows=[row.findall('a:tc',NS) for row in tab.findall('a:tr',NS)]
                        for (cond,m,u),r in rules.items():
                            for a,row in enumerate(rows[1:],2):
                                if norm(value(row[0]))!=cond: continue
                                for b,h in enumerate(rows[0],1):
                                    if not header(value(h),m,u): continue
                                    must(not notes,where+' 备注内表格')
                                    cell=row[b-1]
                                    spot=f'{where} R{a}C{b}'
                                    hit=re.fullmatch(r'\s*('+NUM+r')\s*(?:'+re.escape(r['unit'])+r')?\s*',value(cell))
                                    must(hit,spot+' 值无法解析 '+value(cell))
                                    update('table',spot,r,hit[1],lambda x:splice(cell.findall('.//a:t',NS),*hit.span(1),x),part,cell.findall('.//a:t',NS),row=a,column=b)
                    else:
                        for j,para in enumerate(shape.findall('p:txBody/a:p',NS),1):
                            s=value(para)
                            spans=sorted((a,b,k) for k,r in rules.items() for a,b in sentences(s,r,index))
                            right=len(s)
                            for a,b,k in reversed(spans):
                                must(b<=right,'正文定位重叠')
                                right=a
                                update('notes' if notes else 'body',f'{where} ¶{j} @{a}',rules[k],s[a:b],
                                       lambda x:splice(para.findall('.//a:t',NS),a,b,x),part,para.findall('.//a:t',NS),paragraph=j)
                if writing and any(e['part']==part and e['changed'] for e in log[begin:]): deck.save(part)
            plan.append(dict(page=i,title=None,seconds=w['durations'][i-1],
                             editable=i in allowed,source=page,claims=log[begin:]))
            if sessions is not None and i in sessions:plan[-1]['session']=sessions[i]
        except Exception as e:
            raise ValueError(f'P{i} {where} {e}') from e
    coverage(sessions,log,owners)
    for r in rules.values():
        missing={'chart','workbook','table','body','notes'}-{e['kind'] for e in log if e['line']==r['line']}
        if 'worksheet' in r and 'workbook' in missing:
            must(False,f"CSV 行 {r['line']} {r['condition']} {r['metric']} 未定位签发工作表 {r['worksheet']}，见到的源格 {sorted(offered.get(r['line'],()))}")
        must(not missing,f"CSV 行 {r['line']} {r['condition']} {r['metric']} 缺定位 {sorted(missing)}")
    return deck,plan,log,list(locks.values())

def prepare(data,w,file):
    rules=corrections(file)
    # Bind the entire order (including unchanged entries) before mutating any leaf.
    deck,plan,log,locks=apply(data,w,rules,'preflight')
    # Count all native objects on editable slides, not just matching rows.
    for kind,node in (('table','a:tbl'),('chart','c:chart')):
        counts={pg['page']:len(deck[pg['source']].findall('.//'+node,NS))
                for pg in plan if pg['editable']}
        for e in log:
            if e['kind']==kind:
                e['native_count']={'all':sum(counts.values()),'page':counts[e['page']]}
    return rules,deck,plan,log,locks

def sync(data,w,file,prepared=None):
    rules,deck,plan,log,locks=prepared or prepare(data,w,file)
    if any(e['changed'] for e in log):
        deck,plan,log,locks=apply(data,w,rules,'write')
        out=deck.dump()
    else:
        out=data
    check,_,replay,post_locks=apply(out,w,rules,'verify')
    must(locks==post_locks,'受保护对象标识变化')
    must(all(bool(e['leaf_edits'])==e['changed'] for e in log),'实际叶节点与变更清单不一致')
    must(Counter((e['page'],e['kind'],e['line'],e['part'],e['shape_id']) for e in log)==Counter((e['page'],e['kind'],e['line'],e['part'],e['shape_id']) for e in replay),'复查定位数变化')
    must(all(check.raw[p]==v for p,v in deck.raw.items() if p not in deck.edits),'非目标部件变化')
    changes=[e for e in log if e['changed']]
    return out,plan,changes,sorted(deck.edits),audit(data,out,changes),locks
