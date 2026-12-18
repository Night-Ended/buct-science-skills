"""Construct independent units only from an explicit policy and validated row provenance."""
from collections import defaultdict
from fractions import Fraction
from decimal import Decimal
from contrast import real
from source import missing_test
import re
def combine(data,p):
    """Keep all source rows. Conflict checks precede missingness decisions."""
    cfg=p['sampling'];s=p['source'];policy=cfg['rule'];ref=cfg['origin']
    if p['design']!='independent' or p.get('wide') or 'duplicate_policy' in p or 'id_mode' not in p:
        raise ValueError('sampling requires independent groups, explicit identity rules and a single rule')
    if policy not in ('single','same_export','technical_mean'):raise ValueError('sampling rule')
    if policy=='technical_mean' and (type(cfg.get('maximum'))!=int or cfg['maximum']<1):
        raise ValueError('positive maximum required, count before exclusions')
    if ref in [*p['keys'],p['group'],p['value']]:raise ValueError('origin must be distinct')
    if s.get('sql') and s.get('locator')!=ref:raise ValueError('query must project the source key')
    mode=p['id_mode']
    if isinstance(mode,str):mode={k:mode for k in p['keys']}
    if not isinstance(mode,dict) or set(mode)!=set(p['keys']) or any(z not in ('strip_ascii','rstrip_ascii','exact') for z in mode.values()):
        raise ValueError('declare how each ID is compared')
    def normalized(k,value):
        if type(value)==str:
            if mode[k]=='strip_ascii':return value.strip(' ')
            if mode[k]=='rstrip_ascii':return value.rstrip(' ')
        return value
    missing=missing_test(p['missing']);missing_rows=0;invalid=[]
    seen=set();by=defaultdict(list);conflicts=[];units=[];obs=[];changes=[]
    for j,r in enumerate(data,2):
        loc=r[ref]
        if type(loc)!=int and not (type(loc)==str and re.fullmatch('[0-9]+',loc)):
            raise ValueError('require numeric source sequence')
        num=int(loc)
        if num in seen:raise ValueError('source sequence not unique')
        seen.add(num);raw_id=tuple(r[k] for k in p['keys']);g=r[p['group']]
        id_=tuple(normalized(k,r[k]) for k in p['keys'])
        if id_!=raw_id:changes.append(dict(action='normalize key',source=loc,key=id_,original=raw_id,policy=mode))
        if any(type(v) not in (int,str) or not str(v).strip() for v in (*id_,g)):
            raw=r[p['value']]
            missing_rows+=int(missing(raw.strip() if isinstance(raw,str) else raw))
            conflicts.append(dict(key=raw_id,records=[loc if s.get('sql') else j],
                                  origin=[loc],reason='missing or invalid key or label',raw_row=r))
            continue
        by[id_].append(dict(row=loc if s.get('sql') else j,source=loc,group=g,raw=r[p['value']],raw_row=r))
    for key,entries in by.items():
        entries.sort(key=lambda row:int(row['source']))
        def comparable(row):
            return {k:(type(v),v) for k,v in row['raw_row'].items() if k!=ref and k not in p['keys']}
        why=None
        if len({x['group'] for x in entries})>1:why='multiple groups for one unit'
        elif policy=='single' and len(entries)>1:why='repeated identity'
        elif policy=='technical_mean' and len(entries)>cfg['maximum']:why='too many technical readings'
        elif policy=='same_export' and any(comparable(t)!=comparable(entries[0]) for t in entries[1:]):why='different source readings'
        if why:conflicts.append(dict(key=key,records=[t['row'] for t in entries],origin=[t['source'] for t in entries],reason=why))
    if not conflicts and 'stop' in (p.get('missing_policy'),p.get('invalid_policy')):
        for key,records in by.items():
            for r in records:
                raw=r['raw']
                v=raw.strip() if isinstance(raw,str) else raw
                if missing(v):fault='missing'
                else:
                    try:real(v)
                    except ValueError:fault='invalid'
                    else:continue
                if p.get(fault+'_policy')=='stop':
                    conflicts.append(dict(key=key,records=[r['row']],origin=[r['source']],
                                          column=p['value'],reason=fault+' reading requires review'))
    for key,records in by.items():
        active=[];g=records[0]['group']
        for j,t in enumerate(records):
            obj=t['raw'];v=obj.strip() if isinstance(obj,str) else obj
            t['missing']=missing(v);missing_rows+=int(t['missing'])
            if conflicts:
                t['action']='held'
                continue
            if not t['missing']:
                try:real(v)
                except ValueError as exc:
                    t['action']='exclude invalid'
                    issue=dict(record=t['row'],origin=t['source'],raw=obj,reason='invalid',
                               detail=str(exc),key=key,group=g,column=p['value'])
                    invalid.append(issue)
                    changes.append(dict(action='exclude reading',**issue))
                    continue
            if policy=='same_export' and j:t['action']='repeat export'
            elif t['missing']:t['action']='exclude missing'
            else:
                active.append(Fraction(Decimal(str(v))));t['action']='include'
        avg=None if not active else float(sum(active)/len(active))
        unit=dict(key=key,records=records,value=avg,group=g if not conflicts else None)
        units.append(unit)
        if conflicts:continue
        # Resolve the source pointer to a real contributor. For all-missing
        # units it identifies only the first record, never an observation.
        contributors=[t for t in records if t['action']=='include']
        seed=contributors[0] if contributors else records[0]
        obs.append((seed['row'],key,g,avg,tuple(seed['raw_row'][k] for k in p['keys']),p['value']))
        if len(records)>1 or any(t['missing'] for t in records):
            changes.append(dict(key=key,rule=policy,records=[t['row'] for t in records],value=avg,
                retained_source=seed['source'] if policy=='same_export' else None,see='units.json'))
    audit=dict(rule=policy,raw_count=len(data),unique=len(by),missing_rows=missing_rows,units=units,conflicts=conflicts)
    if invalid:audit['invalid_readings']=invalid
    return obs,conflicts,changes,audit
