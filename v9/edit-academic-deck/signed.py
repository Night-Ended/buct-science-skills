"""Select one explicit correction by record ID without guessing from its value."""
import csv
import re
from decimal import Decimal
from math import isfinite
from bindings import need


def signed_record(path, request, order):
    requested = None
    if order['mode'] == 'edit':
        lines = re.findall(r'(?im)^[ \t]*(?:source record|record id|source id)[ \t]*:[ \t]*([^\r\n]+)', request or '')
        need(len(lines) == 1, 'require one source record')
        requested = re.split(r'\.(?:\s|$)', lines[0].strip(), maxsplit=1)[0]
        need(requested and requested == requested.strip() and
             not re.search(r'[\[\];,]|\b(?:or|and|instead)\b', requested, re.I),
             'require an unambiguous source ID')
        need(order.get('record_id', requested) == requested, 'conflicting record ID')
    fields = ('log', 'series', 'setting', 'old', 'new', 'unit', 'authority')
    mapping = order.get('columns', {f:f for f in fields})
    need(isinstance(mapping, dict) and set(mapping) == set(fields)
         and all(isinstance(v, str) and v.strip() for v in mapping.values()),
         'require a complete field map')
    selected = []
    ids = set()
    with path.open(encoding='utf-8-sig', newline='') as f:
        rows = csv.reader(f, strict=True)
        head = next(rows, [])
        need(len(head) == len(set(head)) == len(fields) and set(head) == set(mapping.values()),
             'missing, duplicate or unexpected correction columns')
        for line, row in enumerate(rows, 2):
            need(rows.line_num == line and len(row) == len(head) and
                 all(x.strip() and x == x.strip() and not re.search(r'[\r\n]', x) for x in row),
                 'invalid correction row')
            record = {k:row[head.index(v)] for k,v in mapping.items()}
            log = record['log']
            need(log.casefold() not in ids and not re.search(r'[\[\]]', log),
                 'ambiguous correction ID')
            ids.add(log.casefold())
            if requested is None or log == requested:
                selected.append((record, line))
    need(len(selected) == 1, 'require a unique row for this correction')
    item, line = selected[0]
    need(item['authority'] == 'signed correction', 'unsigned correction')
    for key in ['old','new']:
        number = item[key]
        need(re.fullmatch(r'-?[0-9]+(?:\.[0-9]+)?', number) and isfinite(float(number))
             and Decimal(str(float(number))) == Decimal(number), 'unsafe numeric value')
    need(Decimal(item['old']) != Decimal(item['new']), 'empty change')
    return item, line


def legacy_order(src, order, request, material):
    """Translate an explicit single-erratum instruction. Never infer authority from CSV alone."""
    text = order['instruction'].strip()
    need(request.startswith(text) and order.get('protect_notes', False) is False
         and order.get('allow_notes', True) is True, 'check scope and speaker permission')
    first, _, rest = text.partition('.')
    mode = order['mode']
    if mode == 'mixed':
        target = re.fullmatch(r'only on slide ([1-9]\d*),\s*use the signed erratum for (.+)', first, re.I)
        need(target and order['edit_pages'] == [int(target[1])], 'confirm authorized correction page')
        fields = target[2]
        need(re.search(r'\bappend (?:one|a) limitations? slide\b', rest, re.I),
             'explicit authorization to append required')
    else:
        match = re.fullmatch(r'apply the single signed erratum only on the (first|second|third|fourth|fifth) slide', first, re.I)
        need(match and '\n' not in text, 'explicit single-erratum order required')
        page = 'first second third fourth fifth'.split().index(match[1].casefold()) + 1
        need(order.get('edit_pages', [page]) == [page] and
             set(order['frozen']) == set(range(1,len(src.slides)+1)) - {page}, 'review frozen slides')
        clause, _, rest = rest.strip().partition('.')
        target = re.fullmatch(r'(?:update|correct|edit) (.+)', clause, re.I)
        need(target, 'uncertain object scope')
        fields = target[1]
        codes = re.findall(r'\binstrument record\s+([A-Za-z0-9_-]+)(?=[.]?(?:\s|$))',material.get('scope',''),re.I)
        need(len(codes)==1 and order.get('record_id',codes[0]) == codes[0] and
             not re.search(r'\b(?:record id|source (?:id|record))\b',request,re.I), 'confirm signed record in scope')
        numbers = 'zero one two three four five six seven eight nine ten'.split()
        def exclusions(m):
            for token in re.split(r',\s*|\s+(?:or|and)\s+',m[1]):
                index = numbers.index(token.lower()) if token.lower() in numbers else int(token)
                need(index in order['frozen'], 'conflicting protected slide')
            return ''
        rest=re.sub(r'do not change slides? ([\w ]+?), including their notes[.]',exclusions,rest,flags=re.I)
    from scope import original_restrictions, delivery
    original_restrictions(rest,mode)
    delivery(request[len(text):])
    fields=fields.casefold().replace('chart with embedded source','chart, workbook')
    fields=re.sub(r'\b(?:the |source |figure |speaker |embedded )','',fields)
    parts = re.split(r',\s*(?:and\s+)?|\s+and\s+',fields)
    need(len(parts)==6 and set(parts)=={'title','chart','workbook','table','caption','notes'},
         'missing scope for a linked object')
    return None if mode=='mixed' else codes[0]
