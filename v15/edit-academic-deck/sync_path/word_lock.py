"""Bind affirmative and negative status clauses, never infer a lock from 'if'."""
import re
from sync import must

# Only explicit present-tense states have truth values. Descriptions of a
# possible future, a conditional consequence or an unresolved subject do not.
EN=re.compile(r'(?:(?:on )?slide (\d+)[:,]?\s+)?(?:the |this )?(?:native |data )?'
              r'(table|chart)(?: on slide (\d+))? (?:is|remains) (?:currently )?'
              r'(not )?(locked|protected|frozen|unlocked|unprotected)')
ZH=re.compile(r'(?:当前|目前)?(?:第(\d+)页的?)?(?:该|此)?(?:原生|数据)?'
              r'(表格|图表)(?:当前|目前)?(未曾|尚未|没有|并未|未|已|已经|仍|处于)?'
              r'(?:被|受)?(锁定|保护|冻结|解锁)(?:状态|中|了)?')
SUBJECT=re.compile(r'\b(?:table|chart)s?\b|表格|图表')
STATE=re.compile(r'\b(?:un)?(?:locked|protected|frozen)\b|锁定|解锁|保护|冻结')
IF=re.compile(r'\b(?:if|when|unless|provided that)\b|若|如果|当(?!前)|一旦|假如|除非')
KIND={'表格':'table','图表':'chart'}

def statements(fields):
    for field,text in fields:
        for line in re.split(r'[。；;！!\n]|(?<=\.)\s+',text):
            s=' '.join(line.lower().split()).rstrip('.')
            if not SUBJECT.search(s) or not STATE.search(s): continue
            # Split independent clauses. In a conditional sentence an apparent
            # declaration in the consequent is not evidence of current status.
            parts=re.split('[,，]',s)
            for idx,part in enumerate(parts):
                part=part.strip()
                obj=SUBJECT.search(part)
                if not obj or not STATE.search(part): continue
                cond=IF.search(part)
                if cond and cond.start()<obj.start() and not STATE.search(part[:cond.start()]):
                    # Only the antecedent. The original clause remains intact
                    # for evaluation of output prohibitions by restrictions().
                    must(len(STATE.findall(part))==1,field+' 锁条件涉及多重状态，需确认：'+line)
                    continue
                why=field+' 需确认当前对象、页码及锁状态：'+line.strip()
                must(not IF.search(s) and not (idx and re.search(r'(?:slide \d+|第\s*\d+\s*页)',parts[idx-1])),why)
                m=EN.fullmatch(part)
                if m:
                    a,kind,b,neg,state=m.groups()
                    must(not (a and b) and not (neg and state.startswith('un')),why)
                    pg=a or b
                    locked=not (neg or state.startswith('un'))
                else:
                    m=ZH.fullmatch(re.sub(r'\s+','',part))
                    must(m,why)
                    pg,name,marker,state=m.groups()
                    kind=KIND[name]
                    neg=marker in ('未曾','尚未','没有','并未','未')
                    must(not (neg and state=='解锁'),why)
                    locked=not (neg or state=='解锁')
                yield dict(field=field,clause=part,kind=kind,page=int(pg) if pg else None,locked=locked)

def resolve(fields,w,log):
    # Structured protection is independently recorded and never weakened.
    groups={}
    for e in log:
        if e['kind'] not in ('table','chart','workbook'): continue
        kind='chart' if e['kind']=='workbook' else e['kind']
        groups.setdefault((kind,e['page'],e['shape_id']),[]).append(e)
    checks={}
    for key,rows in groups.items():
        kind,p,sid=key
        physical={e.get('object_locked') for e in rows}
        must(len(physical)==1 and all(type(x) is bool for x in physical),'缺少可靠结构锁状态')
        checks[key]=dict(kind=kind,page=p,shape_id=sid,structured=rows[0]['object_locked'],
                         effective=rows[0]['object_locked'],declarations=[],changed=any(e['changed'] or e.get('linked_change',False) for e in rows))
        for e in rows:e['scope_check']=checks[key]
    for fact in statements(fields):
        kind,p=fact['kind'],fact['page']
        if p in w.get('frozen',[]) and fact['locked'] and log:
            # A distinct frozen page cannot authorize a local change or
            # establish that an unqualified export condition is inactive.
            if not any(IF.search(s) and STATE.search(s) and
                       re.search(r'\b'+kind+r'\b|'+('图表' if kind=='chart' else '表格'),s,re.I)
                       for _,text in fields for s in re.split(r'[。；;！!\n]|(?<=\.)\s+',text.lower())):
                continue
        keys=[k for k in groups if k[0]==kind and (p is None or p==k[1])]
        reason=f"{fact['field']} 对象范围不唯一或不在预检内，需核实：{fact['clause']}"
        must(len(keys)==1,reason)
        key=keys[0]
        n=groups[key][0]['native_count']
        must((n['all'] if p is None else n['page'])==1,reason)
        checks[key]['declarations'].append(fact)
    errors=[]
    for key,c in checks.items():
        states={f['locked'] for f in c['declarations']}
        reason=f"P{c['page']} {c['kind']} #{c['shape_id']} "
        if len(states)>1 or (False in states and c['structured']):
            c['effective']=None
            errors.append(reason+'文字与其他声明或结构锁冲突，请核准锁状态')
        elif True in states:
            c['effective']=True
            if c['changed']:errors.append(reason+'文字明锁，禁止同步修改该对象及关联数据')
    must(not errors,'；'.join(errors))
    return [dict(e,object_locked=e['scope_check']['effective']) if 'scope_check' in e else e for e in log]
