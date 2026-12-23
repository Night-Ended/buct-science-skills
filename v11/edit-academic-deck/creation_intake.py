"""Preflight for English research briefs. Validate physical references before reading or generating slides."""
from pathlib import Path
import re
from contract import digest

class Review(ValueError):
    """Expected review by the calling Agent. A failed order does not authorize a deck."""
def require(ok,why):
    if not ok:
        raise Review(why)

def local(root, name):
    require(isinstance(name,str) and name and name==name.strip(),'invalid input name')
    value=name.removeprefix('/input/')
    require(value and not any(x in ('','.','..') for x in value.split('/')) and
            '\\' not in value and not re.search(r'[:\x00-\x1f]',value),'unrecognized file reference '+repr(name))
    path=root/value
    require(path.resolve()==path and path.is_file() and root in path.parents,'missing or nonlocal file '+repr(name))
    return value

def files(root,case):
    entries=case.get('input_files',[])
    require(isinstance(entries,list),'input_files must be an array')
    seen={}
    for n,item in enumerate(entries,1):
        rec={'path':item} if isinstance(item,str) else item
        require(isinstance(rec,dict) and 'path' in rec,'missing file reference at index '+str(n))
        key=local(root,rec['path'])
        require(key not in seen,'repeated physical input: '+key)
        f=root/key;size=f.stat().st_size;h=digest(f)
        if 'bytes'in rec:
            require(type(rec['bytes']) is int and rec['bytes']==size,'size differs from manifest: '+key)
        if 'sha256'in rec:
            require(isinstance(rec['sha256'],str) and rec['sha256'].lower()==h,'digest differs from manifest: '+key)
        seen[key]=dict(original=rec['path'],sha256=h,bytes=size,verified_against_manifest='sha256' in rec)
    return seen

def lines(text):
    return ' '.join(text.split())

def check_output_intent(text):
    """Compare explicit changes to the fixed deliverables and narrative of this builder.

    Stop on exclusions or conversions we cannot implement. Positive permission
    to generate slides never follows merely from the absence of a conflict.
    """
    concepts={
        'story':r'question|aims?|methods?|methodology|procedures?|results?|outcomes?|limitations?|caveats?|conclusions?|sections?|intro(?:duction)?|discussion',
        'proof':r'citations?|bibliograph\w*|attribution|footers?|footnotes?|references?|locators?|sources?|provenance|units?|labels?',
        'visual':r'charts?|tables?|graphs?|plots?|diagram\w*|visuals?|figures?|illustrations?',
        'materials':r'data|observations?|measurements?|replicates?|sample counts?|values?|means?',
        'talk':r'notes?|narration|script|commentary|cues?',
        'files':r'presentations?|slides?|pages?|decks?|edits?|previews?|exports?|pdf|powerpoint|pptx|templates?|master\w*|layouts?|themes?'}
    hit={k for k,v in concepts.items()if re.search(r'\b(?:'+v+r')\b',text)}
    def reject(reason):
        raise Review(reason+' ['+', '.join(sorted(hit))+'] — '+text[:190])
    if not hit:return
    # A prohibition on falsifying evidence is compatible with mandatory
    # sections. Match the full list of prohibited actions, so an unrelated
    # exclusion appended to a safe clause still needs attention.
    datum=r'(?:(?:an?|the|any|missing|reported|original|observed|raw|source|experimental) )*(?:facts?|observations?|readings?|measurements?|data|means?|values?|results?|units?|counts?)'
    action=(r'(?:(?:alter|change|modify|replace|invent|impute|fabricate|discard|falsify|omit) '+datum+
            r'|(?:publish|report|show|include) (?:(?:a|an|any|the) )?(?:conflicting|invented|fabricated|unsupported|inconsistent|unverified) (?:claims?|facts?|results?|numbers?|conclusions?))')
    if re.fullmatch(r'(?:(?:please|you|we) )?(?:never|do not|must not|should not) '+action+r'(?:(?:, |,? (?:or|and) )'+action+r')*', text):
        return 'preserve-evidence'

    limit=r'(?:(?:please |you )?(?:do not|never|must not|should not|don.t) (?:add|append|insert|include|produce|create|generate|make|use) (?:any )?(?:extra|additional|unrequested|unplanned|more) (?:slides?|pages?))'
    if re.fullmatch(limit,text):
        return 'fixed-count'
    exclude=r'\b(?:hide|hidden|hiding|withhold\w*|suppress\w*|exclude\w*|remove\w*|disallow\w*|forbid\w*|delete\w*|omit\w*|drop\w*|skip\w*|strip\w*|erase\w*|forgo\w*|cut out|leave out|take out|keep out|dispense with|avoid\w*|obscure\w*|conceal\w*|blank|invisible|absent|inaccessible|unnecessary|prohibited|not required|off.limits|outside the deck)\b'
    if re.search(exclude,text):reject('resolve requested exclusion of required material')
    if hit.intersection({'visual','files','proof','materials'}) and re.search(r'\b(?:screenshot\w*|pictures?|snapshots?|images?|bitmap\w*|raster\w*|jpeg|jpg|png|tiff|photographs?|non.editable|static|read.only|flatten\w*|scan\w*)\b',text):
        # Independent previews are permitted. Replacing editable objects is not.
        if re.search(r'\b(?:convert\w*|change\w*|render\w*|paste\w*|replace\w*|turn\w*|use|as|instead|into|only|flatten\w*|rasteri[sz]\w*)\b',text):
            reject('check native objects and requested image conversions')
    if 'story'in hit and re.search(r'\b(?:no|never|without|except|not|instead of|only discuss)\b',text):
        reject('verify research narrative against the required outline')
    if 'materials'in hit and re.search(r'\b(?:fabricate\w*|invent\w*|impute\w*|substitute\w*|smooth\w*|interpolate\w*|extrapolate\w*|discard\w*|rescale\w*|deduplicat\w*)\b',text):
        reject('check requested alteration to original observations')

def reconcile(root,case,task,w,m):
    declared=files(root,case)
    references={}
    for obj,k in ((w,'template'),(m,'primary'),(m,'data')):
        src=obj.get(k);val=local(root,src)
        if declared:
            require(val in declared, 'source not listed in input_files: '+val)
        references[k]=dict(reference=src,path=val,sha256=digest(root/val))
        obj[k]=val
    require(len(set(e['path']for e in references.values()))==len(references),'different materials refer to the same file')
    for key in ('starting','edit_pages','changes','frozen','protected_shapes','locked_slides'):
        require(not w.get(key),'existing-slide constraints need an editing workflow: '+key)
    for key in ('allow_notes','use_master','include_charts','include_sources'):
        require(key not in w or w[key] is True,'required output not permitted in work order: '+key)
    require(w.get('protect_notes') in (None,False),'protected notes require review')
    require(type(w.get('seconds'))is int and w['seconds']>0 and all(type(a)is int and a>0 for a in w['durations']),'invalid talk length')
    primary=lines(w.get('instruction',''))
    require(primary,'empty instruction')
    # A title may precede the instructions, but may not grant any permissions.
    raw=task.splitlines()
    heading=None
    while raw and not raw[0].strip():raw.pop(0)
    if raw and re.fullmatch(r'#{1,4}\s+[\w &/–—-]{1,76}',raw[0].strip()) and not lines(task).startswith(primary):
        heading=raw.pop(0)
    normalized=lines(' '.join(raw))
    require(normalized.startswith(primary) and (len(normalized)==len(primary) or normalized[len(primary)].isspace()),
            'instruction and task disagree after whitespace folding')
    # This workflow builds new slides. Unsupported instructions must go back
    # to the reader instead of being dropped or treated as permission.
    known=set('mode count seconds durations order template brand replace_template_demo language audience instruction layouts max_words_per_minute allow_notes include_charts include_sources use_master protect_notes'.split())
    extra=sorted(set(w)-known)
    require(not extra,'check additional work order requirements: '+', '.join(extra))
    require('replace_template_demo' not in w or type(w['replace_template_demo'])is bool,'bad sample slide permission')
    number_words='zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty thirty forty fifty sixty'.split()
    small=dict(zip(number_words,list(range(21))+[30,40,50,60]));small.update(single=1,half=0.5,one=1)
    quantity=r'(?:\d+(?:\.\d+)?|'+'|'.join(small)+r')'
    def amount(token):
        return float(small[token])if token in small else float(token)
    total=sum(w['durations'])
    require(total<=w['seconds'],'time budget exceeded')
    budget=[]
    requirements=[]
    # Collapse soft line breaks before separating sentences; never split a
    # decimal, citation filename or timecode at an internal punctuation mark.
    for sentence in re.split(r'(?<=[.?!;])\s+',lines(task)):
        s=sentence.strip().lower().rstrip('.;!')
        if not s:continue
        requirements.append(sentence)
        def check(ok,reason):
            require(ok,reason+' — '+sentence[:200])
        check(not re.search(r'[\u3400-\u9fff]',s),'review language and requirements for English-only generation')
        for lang in re.findall(r'\b(?:present|write|use|deliver|create|submit|prepare|produce|translate|switch to|in)\s+(?:all )?([a-z]+)\b',s):
            if lang in ('chinese','italian','spanish','french','korean','japanese','mandarin','bilingual','multilingual','dutch','german','arabic','hindi','portuguese','russian','swedish','polish','turkish'):
                check(False,'unsupported language')
        check(not re.search(r'\b(?:bilingual|multilingual|translate|translation|non-english)\b',s),'review language')
        if re.search(r'\b(?:round(?:ing)?|half[- ]\w+|truncate\w*)\b',s):
            check(not re.search(r'\b(?:half[- ]even|truncate\w*|ceiling|floor|banker.s)\b',s),'ambiguous rounding instruction')
        for v in re.findall(r'\b('+quantity+r')[- ]+(?:slides\b|slide (?:deck|talk|presentation)\b|pages\b|slide\b)',s):
            if re.search(r'\b'+v+r'[- ]+(?:slides?|pages?) per\b',s):continue
            check(amount(v)==w['count'],'slide count conflicts with order')
        limits=[]
        for clock in re.finditer(r'(?<![\d:])(?:(\d{1,2}):)?(\d{1,2}):(\d{2})(?![\d:])',s):
            h,mn,sec=clock.groups()
            check(int(sec)<60 and int(mn)<60,'invalid clock')
            limits.append(int(h or 0)*3600+int(mn)*60+int(sec))
        for duration_match in re.finditer(r'\b('+quantity+r')(?:\s+an?)?[- ]*(hours?|hr|minutes?|mins?|seconds?|secs?|s)\b',s):
            d,u=duration_match.groups();limits.append(amount(d)*(3600 if u.startswith('h')else 60 if u.startswith('m')else 1))
        if limits:
            check(len(limits)==1 and not re.search(r'\b(?:each|per|minimum|least|longer|excluding|except)\b',s),'reconcile per-slide, range or minimum timing')
            limit=limits[0]
            cap=bool(re.search(r'\b(?:within|under|limited to|up to|maximum|no more than|at most|capped at|fit|limit|budget|shorter)\b',s))
            strict=bool(re.search(r'\b(?:under|less than|shorter)\b',s))
            check((total<limit if strict else total<=limit) if cap else total==limit,'verify spoken duration')
            budget.append(dict(text=sentence,seconds=limit,total=total,maximum=cap))
        # Recognize narrow preservation clauses. Negation can apply to an
        # omission or to the deliverable itself. Limit exceptions to full
        # clauses so that a second instruction is never silently discarded.
        untouched=r'(?:the |any |its |all |original |supplied |scientific |existing |target |source |chart |speaker |presenter )*(?:templates?|themes?|masters?|layouts?|data|values?|scientific meaning|meaning|units?|labels?|references?|notes?|citations?|sources?)(?: of the source)?'
        listed=untouched+r'(?:(?:, |,? and |,? or )'+untouched+r')*'
        if re.fullmatch(r'(?:(?:the slides?|you|we) )?(?:do not|must not|never|should not) (?:change|alter|modify|lose|omit|remove|drop|forget|delete) '+listed,s):continue
        if re.fullmatch(r'no (?:changes|modifications|edits) to '+listed+r'(?: are (?:allowed|permitted))?',s):continue
        if re.fullmatch(r'(?:no|avoid|do not use) (?:screenshots?|bitmaps?|raster images?|static images?)(?: of (?:the )?(?:charts?|tables?|slides?))?',s):continue
        if re.fullmatch(r'(?:the )?audience (?:needs?|requires?) no (?:prior )?(?:introduction|knowledge|exposure|experience)(?: (?:to|of|with) (?:these|the) (?:data|sources|sample))?',s):continue
        if re.fullmatch(r'(?:source |citation )?(?:locators|references|citations) (?:are not|should not be|must not be) (?:read (?:out|aloud)|spoken)',s):continue
        if 'observations' in m:
            from cohorts import no_annotation
            if no_annotation(s):
                continue
        if check_output_intent(s) in ('fixed-count','preserve-evidence'):continue
        concept=r'\b(?:chart\w*|graph\w*|figures?|plots?|tables?|notes?|script|narration|sources?|references?|citations?|footers?|locators?|pptx|pdf|exports?|previews?|master|templates?|layouts?|data|slides?|pages?|deck|labels?|units?)\b'
        negative=r'\b(?:no|not|never|neither|nor|without|omit\w*|avoid\w*|exclude\w*|suppress\w*|forbid\w*|prohibit\w*|remove\w*|delete\w*|refuse\w*|discard\w*|disable\w*|blank|empty|skip\w*|unauthori[sz]ed|cannot|mustn.t|don.t)\b'
        check(not (re.search(concept,s)and re.search(negative,s)),'verify restriction against required artifacts')
        if re.search(r'\b(?:new|another|alternate|different|replace|change|switch|substitute|override|rebuild|redesign|modify)\b',s) and re.search(r'\b(?:master|template|theme|layouts?)\b',s):
            check(False,'cannot replace the requested template')
        if re.search(r'\b(?:demo|sample|example|pilot|existing) slides?\b',s) and re.search(r'\b(?:keep|preserve|retain|leave|include|unchanged)\b',s):
            check(not w.get('replace_template_demo'),'review sample slide retention')
        check(not re.search(r'\b(?:(?:text|tables?|charts?|slides?|pptx|pdf|images?|pictures?|plots?|figures?)[- ]only|only (?:text|tables?|charts?|pptx|pdf)|flatten\w*|bitmap\w*|rasteri[sz]\w*)\b',s),'required native content or export may be missing')
    return dict(instruction=primary,heading=heading,files=declared,bindings=references,
                additional_time_checks=budget,task_fragments=requirements,
                scope='Structured English briefs only. Full task and exceptions require review before release.')
