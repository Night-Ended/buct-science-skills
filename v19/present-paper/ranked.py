"""Report ranked rows of one complete ruled table, retaining original cell evidence."""
from decimal import Decimal
import re
import native

def select(doc, table, *, order, places, same_unit):
    """One selected metric. Count distinct values, including all ties at the cutoff."""
    need = native.need
    need(order in ('highest', 'lowest') and type(places) is int and places >= 1,
         'choose highest or lowest and a positive count of distinct levels')
    need('companion' not in table, 'do not conflate paired comparisons and rankings')
    need(isinstance(same_unit, list) and table['column'] in same_unit
         and all(isinstance(x, str) and x.strip() for x in same_unit)
         and len(set(same_unit)) == len(same_unit), 'list all comparable headings including the ranking column')
    cap = native.locate(doc, {'table': table})
    page = doc[cap['page']-1]
    _, _, raw = native.read_cells(page, table)
    need(cap['row_indices'] == list(range(len(raw))), 'specify every printed row in the original order')
    head = cap['rows'][0]
    need(len(head) == len(set(head)), 'ambiguous header')
    columns = {q['heading']: q for q in cap['column_units']}
    for name in same_unit:
        q = columns.get(name)
        need(q and cap['unit'] and q.get('unit') == cap['unit'],
             'incompatible or unresolved unit at PDF p. %s, Table %s, %s' % (cap['page'], cap['number'], name))
    col = head.index(table['column'])
    groups = {}
    for i, row in enumerate(cap['rows'][1:], 1):
        m = re.fullmatch(r'([+−-]?[0-9]+(?:\.[0-9]+)?)\s*([A-Za-zµμ%°‰]*)', row[col])
        need(m, 'check printed decimal format, footnotes and missing cells')
        value = Decimal(m[1].replace('−', '-'))
        groups.setdefault(value, []).append(dict(printed=row[col], key=row[:cap['key_length']],
            reading=cap['readings'][i-1], row=cap['row_indices'][i], rect=cap['rects'][i][col]))
    need(len(groups) >= places, 'not enough distinct levels; review ties before naming another place')
    levels = sorted(groups, reverse=order == 'highest')[:places]
    selected = [dict(position=i, rows=groups[x]) for i, x in enumerate(levels, 1)]
    def phrase(level):
        return ' and '.join(', '.join(row['key'])+' at '+row['reading'] for row in level['rows'])
    cap['selection'] = dict(order=order, same_unit=list(same_unit), levels=selected,
                            basis='distinct printed values; all ties kept; first data row is 1')
    cap['spoken'] = 'For '+table['column']+', '+order+' first: '+', then '.join(map(phrase,selected))+'.'
    return cap
