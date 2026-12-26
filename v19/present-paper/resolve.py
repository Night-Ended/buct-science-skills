"""Preflight a prepared presentation outline against a tightly scoped source record."""
from pathlib import Path
import hashlib,json,re
from source_geometry import requests

def need(ok,message):
    if not ok:raise ValueError(message)

def parse(path):
    def unique(items):
        need(len(dict(items))==len(items),'duplicate property')
        return dict(items)
    return json.loads(path.read_text(encoding='utf-8-sig'),object_pairs_hook=unique)

def save(p,v):
    with p.open('x') as f:json.dump(v,f,ensure_ascii=False,indent=2)

def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()

def policy(task,order,count):
    targets=requests(task)
    limit=order['correction']
    n=limit['slide'];allowed=limit['allow']
    need(type(n) is int and n in targets and 1<=n<=count,'missing authorized slide')
    need(set(limit)=={'slide','allow','preserve'} and limit['preserve']==[i for i in range(1,count+1) if i!=n],'ambiguous preservation policy')
    need(type(allowed) is list and len(set(allowed))==len(allowed) and set(allowed)<={'figure','claim','speech','locator'},'unsupported permission')
    lines=task.strip().splitlines()
    token='Correction on slide '+str(n)+' only. Allowed: '+(', '.join(allowed) or 'none')+'.'
    need(lines.count(token)==1,'text and structured scope disagree')
    for line in lines:
        if line==token or line.startswith('Slide '):continue
        if line=='Do not replace any image.':
            need('figure' not in allowed,'image prohibition')
            continue
        # Administrative restrictions belong to the scope line. Free-form
        # prohibitions or permissions elsewhere require a separate reviewer.
        for part in re.split(r'(?<=\.)\s+',line):
            if re.fullmatch(r'Only the source locator may change when locator is the sole permission[.]',part,re.I):continue
            if re.fullmatch(r'(?:Never change an unrelated statement|Do not issue a partially corrected slide|Resolve only the assigned evidence)[.]',part,re.I):continue
            if re.fullmatch(r'(?:Keep|Preserve) (?:the )?(?:(?:slide titles|original layouts|exact units|observation states|timing)(?:, | and |, and |[.]))+',part,re.I):continue
            if re.fullmatch(r'Trimming exterior white space is allowed[.]',part,re.I):continue
            # Scope comes only from the paired directive. Unknown free text
            # is not assumed to permit a correction, including new negations.
            if re.fullmatch(r'Prepare (?:a |an )?(?:(?:[A-Za-z]+|[0-9]+)[- ]slide )?(?:talk|presentation|briefing)(?: using the supplied draft outline)?[.]',part,re.I):continue
            if re.fullmatch(r'Use (?:complete |full )?(?:printed )?captions[.]',part,re.I):continue
            if re.fullmatch(r'Stop (?:for|on) (?:ambiguity|a conflict|ambiguity or a conflict)[.]',part,re.I):continue
            need(not part.strip(),'unrecognised task restriction')
    return targets,n,set(allowed)
