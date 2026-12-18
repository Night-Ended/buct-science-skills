"""Resolve identity before grouping. No implicit padding removal, ID coercion or replicate selection."""
from collections import defaultdict
def order(data,p):
    s=p['source'];keys=p['keys'];paired=p['design']=='paired'
    mode=p.get('id_mode','review')
    if isinstance(mode,str):mode={key:mode for key in keys}
    if not isinstance(mode,dict) or set(mode)!=set(keys) or any(a not in ('exact','review','strip_ascii','rstrip_ascii') for a in mode.values()):
        raise ValueError('set id_mode for each key')
    policy=p.get('duplicate_policy','stop')
    if policy not in ('stop','collapse_identical_only'):raise ValueError('duplicate policy')
    wide=p.get('wide')
    if wide is not None:
        if (not paired or not isinstance(wide,dict) or len(wide)<2 or
            set(wide)!={g for pair in p['comparisons'] for g in pair} or
            any(not isinstance(x,str) or not x for x in wide.values()) or len(set(wide.values())|set(keys))!=len(wide)+len(keys)):
            raise ValueError('wide requires paired design and a column per planned label')
    conflicts=[];changes=[];prior={};locs=set();observations=[];maybe=defaultdict(list)
    def norm(k,v):
        if type(v)!=str:return v
        if mode[k]=='strip_ascii':return v.strip(' ')
        if mode[k]=='rstrip_ascii':return v.rstrip(' ')
        return v
    for j,r in enumerate(data,2):
        locator=r[s['locator']] if 'locator' in s else j
        if type(locator) not in (int,str) or not str(locator).strip() or locator in locs:
            raise ValueError('require distinct, nonempty source locators')
        locs.add(locator)
        raw=tuple(r[k] for k in keys)
        key=tuple(norm(k,v) for k,v in zip(keys,raw))
        if key!=raw:changes.append(dict(action='normalize key',key=key,original=raw,record=locator,policy=mode))
        if any(type(t) not in (str,int) or not str(t).strip() for t in key):
            conflicts.append(dict(reason='empty or nontext key',records=[locator],key=raw));continue
        g=None if wide else r[p['group']]
        if not wide and (type(g) not in (int,str) or not str(g).strip()):
            conflicts.append(dict(reason='invalid label',records=[locator],key=raw));continue
        part=g if paired else None
        uncertain=tuple(v.strip(' ') if type(v)==str and mode[k]=='review' else v for k,v in zip(keys,key))
        maybe[uncertain].append((locator,key))
        # Locator is provenance, never an analysis variable. Compare all other non-key fields.
        fields={k:(type(v),v) for k,v in r.items() if k not in keys and k!=s.get('locator')}
        if (key,part) in prior:
            old,prev,oldraw=prior[key,part]
            if fields==prev and policy=='collapse_identical_only':
                changes.append(dict(action='collapse identical export',key=key,records=[old,locator]));continue
            conflicts.append(dict(key=key,records=[old,locator],original=[oldraw,raw],
                reason='repeated identity' if fields==prev else 'incompatible observations'))
            continue
        prior[key,part]=locator,fields,raw
        pairs=wide.items() if wide else [(g,p['value'])]
        for label,column in pairs:observations.append((locator,key,label,r[column],raw,column))
    for k,rows in maybe.items():
        if len(set(x[1] for x in rows))>1:
            conflicts.append(dict(key=k,records=[x[0] for x in rows],original=[x[1] for x in rows],reason='padding ambiguity: confirm exact or ASCII padding policy'))
    return observations,conflicts,changes
