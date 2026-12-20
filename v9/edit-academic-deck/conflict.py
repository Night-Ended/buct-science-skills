"""Experimental guard for a report and a separately supplied matching table."""
import re
from decimal import Decimal
from bindings import need

def label_expr(keys):
    need(len(set(k.casefold() for k in keys))==len(keys),'case-ambiguous key')
    return r'(?<!\w)(?:'+'|'.join(re.escape(k) for k in sorted(keys,key=len,reverse=True))+r')(?!\w)'

def caution(s):
    """Classify the scope of an explicit statement, not isolated words in limitations."""
    if re.search(r'\b(?:(?:claim|reading|sentence|finding|statement|estimate|line)\s+(?:(?:was|has been|is)\s+)?(?:withdrawn|retracted|superseded|void)|(?:retracted|withdrawn|superseded|void)\s+(?:statement|claim|reading|finding|sentence|estimate|line)|do not (?:use|cite|report)|no longer valid)\b|(?:读数|该句|结论).{0,6}(?:撤回|作废)|不可引用',s,re.I):
        return 'withdrawal'
    if re.search(r"\b(?:(?:did|does|was|were|is|are|has|have)\s+not|didn['’]t|never|failed to)\s+(?:(?:record|measure|report|reach|obtain|confirm|observe|yield)\w*\b|[+−-]?\d)|(?:未能|并未|没有)(?:测得|记录到|观察到)",s,re.I):
        return 'negative'
    return None

def qualify(row,t,unit,info,category,series,reason):
    # Do not interpret tokens under negation as numeric measurements.
    r=[v[0] for v in t].index(category)
    return [dict(category=category,series=k,unit=unit,cell=chr(65+t[0].index(k))+str(r+1),
                 statement=row,table_line=info['refs'][r+1],reason=reason) for k in series]

def safe_status(text):
    """Only waive a preceding-sentence warning for a whole, unqualified attestation."""
    clause=text.strip(' \t\r\n.!。！')
    subject=r'(?:(?:the|this|our)\s+)?(?:(?:following|next|reported|current|above)\s+)?(?:measurement|finding|reading|statement|result|estimate|value|observation|record)'
    verb=r'(?:was|is|has been|had been)'
    active=r'(?:confirmed|verified|validated|approved|retained|accepted|valid|correct)'
    intact=r'(?:(?:was|is)\s+not|(?:has|had)\s+not\s+been)\s+(?:withdrawn|retracted|superseded|invalidated|revoked)'
    return bool(re.fullmatch(subject+r'\s+(?:'+verb+r'\s+'+active+'|'+intact+')',clause,re.I)
                or re.fullmatch(r'(?:以下|下列|该|此|下一项)?(?:读数|测量值|记录|结果)(?:已核实|已确认|未撤回|未被撤回|仍有效)',clause))

def numeric_disputes(row,table,unit,info,category,values):
    r=[v[0] for v in table].index(category)
    diff=[]
    for m in values:
        j=table[0].index(m[1])
        if Decimal(m[2].replace('−','-'))!=Decimal(table[r][j]):
            diff.append(dict(category=category,series=m[1],reported=m[2],tabulated=table[r][j],
                unit=unit,cell=chr(65+j)+str(r+1),column_label=table[0][j],
                table_line=info['refs'][r+1],statement=row))
    return diff

def conflicts(rows,table,info,old):
    # The historical checker must still reject unknown units, incomplete contexts and extra values.
    disputed=[]
    axis=info['axis']
    unit=re.search(r'[(（]([^()（）]+)[)）]',axis)
    need(unit,'missing measurement unit')
    unit=unit[1]
    colnames=table[0][1:]
    rownames=[r[0] for r in table[1:]]
    col=label_expr(colnames)
    cat=label_expr(rownames)
    num=r'[+−-]?\d+(?:\.\d+)?'
    pair=re.compile('('+col+r')\s*(?:(?:recorded|measured|was|gave|at|=|:)\s*)?('+num+r')\s*'+re.escape(unit)+r'(?=$|[\s,;.!?])')
    previous=None
    for rec in rows:
        line=rec['quote']
        try:
            old([rec],table,axis)
            mismatch=False
        except ValueError as e:
            if str(e)!='printed statement vs table':raise
            mismatch=True
        reason=caution(line)
        if not re.search(r'\d',line):
            previous=reason if reason=='withdrawal' and re.search(r'below|next|following|下句|下文',line,re.I) else None
            continue
        reason=reason or previous
        previous=None
        labels=[m[0] for m in re.finditer(cat,line)]
        values=list(pair.finditer(line))
        named=list(re.finditer(col,line))
        # A separate sentence before an observation can change its status.
        # Do not assert that it was retracted simply because prefacing prose exists.
        start=min(re.search(cat,line).start(),named[0].start()) if labels and named else 0
        if not reason and labels and named:
            prefix=line[:start]
            if re.search(r'[.!?。！？](?:\s|$)',prefix) and not safe_status(prefix):
                reason='scope_not_verified'
            # An approval cannot cancel qualifiers on the measured statement itself.
            if re.search(r'\b(?:not|never|unless|except|unconfirmed|invalidated|retracted|withdrawn|disputed|incorrect|unverified)\b',line[start:],re.I):
                reason=reason or 'scope_not_verified'
        linked=(len(labels)==1 and values and len(values)==len(named)
            and len(values)==len(re.findall(num,line)) and len(set(m[1] for m in values))==len(values)
            and not re.search(r'\b(?:not|never|except|excluding|retracted|erratum|instead|incorrect|respectively|withdrawn|invalidated)\b',
                              line[start:] if not reason else line,re.I))
        if reason:
            names=[m[0] for m in named]
            need(len(labels)==1 and names and len(set(names))==len(names),'review qualified statement manually')
            issues=qualify(rec,table,unit,info,labels[0],names,reason)
            # Preserve a direct quoted mismatch even with a preface, but never turn a
            # negation or withdrawal into an affirmative measurement.
            if reason=='scope_not_verified' and linked and mismatch:
                differences={d['cell']:d for d in numeric_disputes(rec,table,unit,info,labels[0],values)}
                for item in issues:item.update(differences.get(item['cell'],{}))
            disputed.extend(issues)
            continue
        if not linked:
            need(not mismatch,'unresolved prose/table contradiction')
            continue
        diff=numeric_disputes(rec,table,unit,info,labels[0],values)
        need(diff or not mismatch,'unresolved comparison')
        disputed.extend(diff)
    return disputed

def notice(info):
    problems=info['disputed']
    label=info['label']
    data=info['data']
    zh=bool(re.search(r'[\u4e00-\u9fff]',problems[0]['statement']['quote']))
    body=[];speech=[]
    title='正文与表中数值不一致' if zh else 'Text and table disagree'
    if not all('reported' in p for p in problems):
        title='核对正文中的读数' if zh else 'Check the reported reading'
    if all(p.get('reason')=='withdrawal' for p in problems):
        title='下列读数不再有效' if zh else 'This reading is no longer current'
    if all('reported' in p and re.search(r'\bprovisional\b|暂定',p['statement']['quote'],re.I) for p in problems):
        title='暂定数值与表格不符' if zh else 'Provisional value differs from table'
    for p in problems:
        who=p['category']+' / '+p['series']
        src=p['statement'];ref=p['table_line']
        loc=f"p. {src['page']}, line {src['line']}"
        pointer=f"{label} (p. {ref['page']}, line {ref['line']})"
        cell=data+' '+p['cell']
        if 'reported' in p:
            textval=p['reported']+' '+p['unit']
            tableval=p['tabulated']+' '+p['unit']
            if zh:
                lines=[who,f'正文 {textval}，表与 CSV {tableval}。']
                note=f'{who} 的正文原句（{loc}）写作 {textval}，{pointer} 与 {cell} 列为 {tableval}。'
            else:
                lines=[who,f'Text {textval} vs table {tableval}']
                note=f'{who}. The text ({loc}) says {textval}. {pointer} and {cell} show {tableval}.'
            if p.get('reason')=='scope_not_verified':
                note+=(' 请核对原句限定。' if zh else ' Review the context. ')+src['quote']
        else:
            wording=src['quote']
            if p['reason']=='withdrawal':
                if re.search(r'\bsuperseded\b|替代',wording,re.I):
                    phrase=('原文已替换该读数。','The source superseded this value.')
                elif re.search(r'\b(?:withdrawn|retracted)\b|撤回',wording,re.I):
                    phrase=('原文撤回了这条读数。','The source withdrew this reading.')
                else:
                    phrase=('不应引用该读数。','Do not cite this reading.')
            elif p['reason']=='negative':
                if re.search(r'\bnot (?:been )?(?:confirmed|verified|validated)\b|未确认',wording,re.I):
                    phrase=('原文未确认该读数。','The reading was not confirmed.')
                else:
                    phrase=('请核对否定语句的范围。','Check the negation in the source.')
            else:
                phrase=('适用范围待核。','Verify the scope before citing it.')
            message=phrase[0 if zh else 1]
            lines=[who,message]
            note=f'{who}. {message} {loc}. {pointer}, {cell}.'
        body.extend(lines)
        speech.append(note)
    cells=', '.join(dict.fromkeys(p['cell'] for p in problems))
    locs=', '.join(dict.fromkeys(f"p. {p['statement']['page']}, line {p['statement']['line']}" for p in problems))
    need(len(cells)<=37 and len(locs)<55,'split long discrepancy notices manually')
    if len(problems)>1:
        body=[body[i]+'  '+body[i+1] for i in range(0,len(body),2)]
    body+=[locs+'  /  '+data+' '+cells,('暂按表中数据作图，待核实。' if zh else 'Provisional chart from the table.')]
    speech.append('暂按表中记录展示，争议项不作推断。' if zh else 'Only the table is plotted. Hold interpretation of the flagged reading pending review.')
    return title,body,' '.join(speech)
