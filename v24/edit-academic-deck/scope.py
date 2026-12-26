"""Narrow automatic routes. Evidence and slide text never grant permissions."""
import re
from bindings import need

ORDER = set(('mode count seconds durations template brand language audience layouts order '
             'max_words_per_minute replace_template_demo instruction conditions starting '
             'edit_pages frozen authorized_shapes protected_shapes source_sha256 changes '
             'allow_notes protect_notes').split())
OBJECTS = {'title', 'chart', 'workbook', 'table', 'caption', 'notes'}
ORDINAL = 'first second third fourth fifth'.split()


def page_number(word):
    return ORDINAL.index(word) + 1 if word in ORDINAL else int(word)


def correction_scope(w):
    """Require one complete affirmative list, not mentions in disconnected clauses."""
    task = ' '.join(w['instruction'].lower().split())
    need(re.match(r'(?:only on slide \d+, )?(?:apply|use|update|correct|revise) ', task),
         'review correction authority in context')
    targets = re.findall(r'only on (?:the )?(?:(first|second|third|fourth|fifth) slide|slide (\d+))\b', task)
    pages = w.get('edit_pages')
    if targets:
        ids = {page_number(a or b) for a, b in targets}
        if pages is None: pages = list(ids)
        need(ids == set(pages), 'page permission conflict')
    need(isinstance(pages, list) and len(pages) == 1, 'need a single authorized edit page')
    verbs = (r'(?:only on slide \d+, )?(?:update|correct|revise|'
             r'(?:apply|use) (?:the )?(?:single )?signed (?:erratum|correction) (?:to|for)) ')
    grants = []
    for sentence in re.split(r'(?<=[.!?])\s+', task):
        match = re.fullmatch(verbs + r'([a-z, ]+)\.?', sentence)
        if not match: continue
        names = match[1].replace('with embedded source','and workbook')
        names = re.sub(r'\b(?:the|figure|source|speaker|embedded|native) ', '', names)
        grants.append(set(re.split(r', (?:and )?| and ', names)))
    need(grants == [OBJECTS], 'need one affirmative instruction naming all six targets')
    if w['mode'] == 'mixed':
        need(re.search(r'(?:^|\. )append (?:one|a|1) limitations? slide(?: from the paper)?'
                       r'(?: in the existing theme)?(?:\.(?: |$)|$)', task), 'no explicit append instruction')
    return pages


def guard(w, spec, mat, task, planned):
    extra = set(w) - ORDER
    need(not extra, 'review work order fields: '+str(sorted(extra)))
    for obj, names in [(spec, 'case_id input_files output_contract instruction task description'),
                       (mat, 'primary research data errata scope description credit units')]:
        unknown = set(obj) - set(names.split())
        need(not unknown, 'review additional input restrictions: '+str(sorted(unknown)))
    mode = w['mode']
    need(not planned or mode == 'create', 'an outline cannot replace or extend an existing deck')
    instruction = w.get('instruction','').strip()
    need(instruction and task.strip(), 'review missing task or instruction')
    terms = w.get('conditions', [])
    need(isinstance(terms, list) and all(isinstance(s,str) for s in terms), 'review conditions')
    text = '\n'.join([task,instruction,*terms,*(spec.get(k,'') for k in ('instruction','task','description'))])
    # A protection over explicitly frozen slides does not revoke scope elsewhere.
    def frozen(m):
        words = m[1].split()
        nums = [int(x) if x.isdigit() else 'one two three four five'.split().index(x)+1
                for x in words if x not in ('and','or')]
        return '' if nums and set(nums) <= set(w.get('frozen', [])) else m[0]
    text = re.sub(r'do not change slides? ((?:(?:one|two|three|four|five|\d+|or|and) ?)+)'
                  r'(?:, including their notes)?\.', frozen, text.casefold())
    text = re.sub(r'\bno [a-z ,_-]+ as evidence\.|\bno (?:additional|added|new) claims\.|'
                  r'\bdo not (?:infer|claim|extrapolate) [a-z -]+\.', '', text)
    stop = (r"\b(?:not|never|without|forbid\w*|prohibit\w*|denied|except|unless|"
            r"no|(?:audit|inspect|review|check|read)[ -]only|"
            r"do[n’']+t|must[n’']+t|cannot|may only|future release|withhold|draft only|"
            r"unchanged|untouched|locked|read-only|as[ -]is|only return|only report|at most one|once only|"
            r"off[ -]limits|pending|only (?:change|edit|modify|update)|if approved|example only)\b|"
            r"\b(?:keep|preserve|freeze|lock|leave|retain) (?:the |all |original |speaker )*"
            r"(?:titles?|notes?|captions?|chart|workbook|table|slide [0-9]|deck)\b|"
            r"不(?:得|要|许|可|能|允许)|禁止|仅核|只读|勿|保持.{0,10}不变|仅审|不改")
    need(not re.search(stop, text), 'review restrictions before editing, copying or exporting')
    limits = str(mat.get('scope', '')) + ' ' + str(mat.get('description', ''))
    if re.search(r'notes?|workbook|slides?|title|caption|export|copies|deck|备注|原稿|导出|复制', limits, re.I):
        need(not re.search(stop, limits.casefold()), 'review material restrictions')
    if mode == 'create':
        need(not set(w).intersection(('starting','changes','source_sha256','edit_pages','authorized_shapes'))
             and not w.get('frozen') and not w.get('protected_shapes'), 'create conflicts with edit scope')
        need(w.get('protect_notes',False) is False and w.get('allow_notes',True) is True,
             'speaker notes not authorized')
        need(re.search(r'(?:^|[.!?]\s+)(?:please |for [^.,;]+, )?(?:(?:create|make|generate|prepare|produce|deliver|build|design)\b|'
                       r'use [^.!?]+ to (?:create|deliver|prepare)\b)|(?:生成|新建|制作|创建|编制|请做)',
                       instruction, re.I), 'need explicit creation request')
    elif 'changes' not in w:
        correction_scope(w)
    else:
        need(re.match(r'(?:on slide \d+ [^.!?\n]*?replace|apply|replace|update|edit|change|correct)\b|'
                      r'(?:请)?(?:更正|修订|替换|修改)', instruction, re.I),
             'review explicit change authority')
