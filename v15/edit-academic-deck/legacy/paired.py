"""Two complete observations sharing one extracted Results line. Opt-in creation only."""
import re
from decimal import Decimal
from bindings import need
from conflict import label_expr, caution

NUMBER = r'[+−-]?[0-9]+(?:\.[0-9]+)?'

def authorized(folder, work, materials):
    fields = {'mode', 'count', 'durations', 'seconds', 'language', 'template', 'brand',
              'allow_partial', 'instruction', 'layouts', 'order'}
    if (set(materials) != {'primary', 'data'} or work.get('mode') != 'create' or work.get('allow_partial') is not True
            or str(work.get('language', '')).lower() != 'english' or set(work) - fields):
        return False
    text = work['instruction'].strip()
    task = folder / 'task.md'
    if not task.is_file() or task.read_text(encoding='utf-8-sig').strip() != text:
        return False
    sentences = re.split(r'(?<=[.?!])\s+', ' '.join(text.lower().split()))
    partial = chart = False
    # Accept unqualified, positive directives. Extra chart conditions require review.
    grant = (r'(?:you may )?(?:chart|plot|use) (?:only )?(?:the )?'
             r'(?:matching |printed )?table and csv (?:as |for (?:a )?)provisional '
             r'(?:chart|plot|evidence)(?: (?:only )?if they (?:match|agree))?')
    disclosure = (r'(?:, (?:name|identify) the disputed [a-z]+ and '
                  r'(?:state|describe|explain) (?:what differs|the difference|the disagreement))?')
    for sentence in sentences:
        if not sentence.isascii():
            return False
        if re.fullmatch(r'partial (?:delivery|disclosure) is (?:explicitly )?(?:allowed|permitted)'
                        r'(?: for disputed results)?\.', sentence):
            partial = True
            continue
        if (re.fullmatch(grant + disclosure + r'\.', sentence)
                and re.search(r'\b(?:matching|if they (?:match|agree))\b', sentence)):
            chart = True
            continue
        if re.search(r'\b(?:partial|provisional|permission|approval|subject to|only|without|'
                     r'restrict\w*|except|unless|cancel\w*|supersed\w*|forbid\w*|prohibit\w*|'
                     r'override\w*|revok\w*|limit(?:ed|s)?|instead|stop|omit|exclude|never|'
                     r'ignore|avoid|mandatory|off[- ]limits|no|deny|denied|pending)\b', sentence):
            return False
        if re.search(r'\bnot\b', sentence):
            # A caution about reporting unverified data does not revoke permission.
            if re.search(r'\b(?:table|data|csv|chart|graph|plot|draw|use|deliver\w*)\b', sentence):
                return False
            if re.fullmatch(r'do not (?:silently )?(?:resolve|present|report|treat) [a-z -]+\.', sentence):
                continue
            if re.fullmatch(r'[a-z -]+ is not (?:a |an )?[a-z -]+ reading\.', sentence):
                continue
            return False
        if re.match(r'^if (?:the )?table and csv disagree, withhold ', sentence):
            continue
        if re.match(r'^if .+ disagrees? with (?:the )?table, (?:disclose|report) ', sentence):
            continue
        if not re.match(r'^(?:create|make|use|include|add|keep|identify|preserve) ', sentence):
            return False
        if re.search(r'\b(?:if|but|after|before|withhold|suppress|remove)\b', sentence):
            return False
    return partial and chart

def extract(rows, info, old, permission):
    table = info['table']
    if len(table[0]) != 2 or not any(len(re.findall(NUMBER, r['quote'])) >= 2 for r in rows):
        return None
    need(permission and authorized(*permission), 'verify paired disclosure and provisional chart authority')
    units = re.fullmatch(r'[^()（）]+[(（]([A-Za-zµμ%]+)[)）]', info['axis'])
    need(units, 'single explicit unit required for paired observations')
    unit = units[1]
    series = table[0][1]
    lookup = {r[0]: i for i,r in enumerate(table[1:],1)}
    label_expr([*lookup, series])
    need(all(re.fullmatch(r'[A-Za-z][A-Za-z-]*', name) for name in [*lookup,series]),
         'check paired observation labels')
    # One spelling per column, unit and category. Keep the source line intact.
    value = re.compile(r'(?P<group>[A-Za-z][A-Za-z-]*) '+re.escape(series)
                       + r'(?P<join>: | was )(?P<number>'+NUMBER+r') '+re.escape(unit))
    readings, used = [], set()
    count = 0
    for row in rows:
        text = row['quote']
        separator = re.search(r'[.;] ', text)
        need(text.endswith('.') and not caution(text), 'review paired scope or punctuation')
        intervals = [(0,len(text)-1)]
        if separator:
            count += 1
            intervals = [(0,separator.start()),(separator.end(),len(text)-1)]
        for start,end in intervals:
            clause = text[start:end]
            m = value.fullmatch(clause)
            need(m and m['group'] in lookup, 'need two self-contained readings, or a plain companion line')
            if separator:
                need(m['join'] == (': ' if separator[0][0]=='.' else ' was '), 'mixed paired syntax')
            group = m['group']
            need(group not in used, 'repeated observation in paired results')
            used.add(group)
            index = lookup[group]
            tabulated, reported = table[index][1], m['number']
            need(all(re.fullmatch(NUMBER,v) and len(v)<=14 for v in (tabulated,reported)),
                 'check paired precision')
            actual, expected = (Decimal(v.replace('−','-')) for v in (reported,tabulated))
            need(not (actual == expected == 0 and actual.is_signed()!=expected.is_signed()), 'verify signed zero')
            try:
                old([dict(row,quote=clause)], table, info['axis'])
            except ValueError as error:
                if str(error)!='printed statement vs table' or actual == expected:
                    raise
            need(separator or actual==expected, 'conflict outside paired statements')
            readings.append(dict(statement=row, start=start, end=end, clause=clause,
                paired=bool(separator), category=group, series=series, unit=unit,
                cell='B'+str(index+1), table_line=info['refs'][index+1], column_label=series,
                reported=reported, tabulated=tabulated, agrees=actual==expected))
    need(count==1 and sum(not s['agrees'] for s in readings)<=1, 'review multiple pairs or disputes')
    return readings

def supplement(body, speech, readings, data):
    for r in readings:
        if not r['agrees']:
            continue
        if r['paired']:
            body.append(f"Both give {r['reported']} {r['unit']} for {r['category']}.")
        source = r['statement']
        speech += (f" {r['clause']}. The text ({source['file']} p. {source['page']}, line {source['line']}) "
                   f"agrees with the table (p. {r['table_line']['page']}, line {r['table_line']['line']}) and {data} {r['cell']}.")
    return speech
