"""A speaker's outline grounded in page quotes. No automatic claim generation."""
import argparse, csv, io, json, math, re, unicodedata
from collections import Counter
from decimal import Decimal
from pathlib import Path

import fitz
from pptx import Presentation
from pptx.enum.shapes import PP_PLACEHOLDER as PH
from pptx.util import Pt
from pptx.enum.text import MSO_ANCHOR

from bindings import need, cells
from contract import digest, parse
from patch import numeric_span
from research import put, chart, verify_chart

TEXT = (PH.BODY, PH.OBJECT, PH.SUBTITLE)
SLOTS = {'chart': (PH.CHART, PH.OBJECT), 'table': (PH.TABLE, PH.OBJECT),
         'figure': (PH.PICTURE, PH.OBJECT)}


def material(root):
    def source(name):
        p = (root / name).resolve()
        need(root in p.parents and p.is_file(), 'missing or outside input: ' + name)
        return p
    w = parse(source('artifacts/slide-workorder.json'))
    mat = parse(source('material.json'))
    need(w['mode'] == 'create', 'outline is only for a new presentation')
    paper = source(mat['primary'])
    suffix = paper.suffix.lower()
    if suffix == '.pdf':
        with fitz.open(paper) as doc:
            pages = [page.get_text(sort=True) for page in doc]
    else:
        need(suffix in ('.txt', '.md'), 'use a text-layer PDF, Markdown or text')
        pages = paper.read_text(encoding='utf-8-sig').split('\f')
    return w, mat, source, pages


def locate(pages, ref, file):
    n, quote = ref
    need(type(n) is int and 1 <= n <= len(pages), 'invalid physical page')
    lines = pages[n-1].splitlines()
    quote = ' '.join(quote.split())
    need(quote, 'empty quote')
    text = '\n'.join(lines)
    # Ignore wrap whitespace, retain punctuation and signs. Report raw line numbers.
    hits = list(re.finditer(r'\s+'.join(map(re.escape, quote.split())), text))
    need(len(hits) == 1, f'{file} p.{n}: {len(hits)} matches for {quote[:70]}')
    a, b = hits[0].span()
    numeric_span(text, a, b)
    line = 1 + text.count('\n', 0, a)
    last = 1 + text.count('\n', 0, b)
    return dict(file=file, page=n, line=line, end_line=last, quote=quote,
                context=' '.join(' '.join(lines[line-1:last]).split()))


def grid(file):
    with file.open(encoding='utf-8-sig', newline='') as f:
        rows = list(csv.reader(f))
    need(3 <= len(rows) <= 9 and 2 <= len(rows[0]) <= 4 and
         all(len(row) == len(rows[0]) for row in rows), 'need a small rectangular CSV')
    for labels in [rows[0], [row[0] for row in rows[1:]]]:
        need(len(set(labels)) == len(labels) and
             all(v.strip() and not v.lstrip().startswith('=') and '\n' not in v for v in labels),
             'empty, formula or duplicate label')
    return rows


def draw(slide, ph, rows):
    units = [re.search(r'[(（]([^()（）]+)[)）]$', h) for h in rows[0][1:]]
    need(all(units) and len({x[1] for x in units}) == 1, 'include a common (unit) in each series header')
    values = [v for row in rows[1:] for v in row[1:]]
    need(all(re.fullmatch(r'-?\d+(?:\.\d+)?', v) and math.isfinite(float(v))
             and Decimal(str(float(v))) == Decimal(v) for v in values), 'use plain exact decimals')
    places = {len(v.partition('.')[2]) for v in values}
    need(len(places) == 1, 'mixed display precision requires label review')
    digits = places.pop()
    sid = chart(slide, ph, dict(table=rows, axis=units[0][1]))
    g = next(x.chart for x in slide.shapes if x.shape_id == sid)
    g.value_axis.has_major_gridlines = False
    labels = g.plots[0].data_labels
    labels.number_format = '0' + ('.' + '0'*digits if digits else '')
    labels.number_format_is_linked = False


def tabulate(slide, ph, rows):
    f = slide.shapes.add_table(len(rows), len(rows[0]), ph.left, ph.top, ph.width, ph.height)
    ph._replace_placeholder_with(f.element)
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            cell = f.table.cell(r, c)
            cell.text = value
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            for p in cell.text_frame.paragraphs:
                p.font.size = Pt(15)


def extract(slide, ph, paper, obj):
    _, n, box = obj
    need(paper.suffix.lower() == '.pdf' and type(n) is int and n > 0, 'figure needs PDF page')
    with fitz.open(paper) as doc:
        page = doc[n-1]
        rect = fitz.Rect(box)
        need(not page.rotation and not rect.is_empty and page.rect.contains(rect), 'verify PDF coordinates')
        pix = page.get_pixmap(matrix=fitz.Matrix(2, 2), clip=rect, alpha=False)
    ratio = min(ph.width / pix.width, ph.height / pix.height)
    width, height = round(ratio*pix.width), round(ratio*pix.height)
    frame = slide.shapes.add_picture(io.BytesIO(pix.tobytes('png')),
        ph.left+(ph.width-width)//2, ph.top+(ph.height-height)//2, width, height)
    ph._replace_placeholder_with(frame.element)
    return frame.image.sha1


def build(p, root, plan, hashes):
    w, mat, source, pages = material(root)
    need(set(plan) == {'inputs','slides'} and plan['inputs'] == hashes, 'stale outline or changed sources')
    need(len(plan['slides']) == w['count'], 'outline length')
    layouts = [l for master in p.slide_masters for l in master.slide_layouts]
    for i, row in enumerate(plan['slides'], 1):
        prefix = f'slide {i}: '
        need(set(row) <= {'layout','role','claim','body','points','notes','refs','uncertainty', *SLOTS},
             prefix + 'unknown outline field')
        name = row['layout']
        matches = [l for l in layouts if l.name == name]
        need(len(matches) == 1 and name == w.get('layouts', [name]*w['count'])[i-1],
             prefix + 'layout ambiguous or contrary to order')
        slide = p.slides.add_slide(matches[0])
        slots = {x.placeholder_format.idx: x for x in slide.placeholders}
        need(len(slots) == len(slide.placeholders), prefix + 'duplicate placeholder idx')
        title = [x for x in slots.values() if x.placeholder_format.type in (PH.TITLE, PH.CENTER_TITLE)]
        need(len(title) == 1, prefix + 'require one native title')
        body = row['body']
        need(type(body) is int and body in slots and slots[body].placeholder_format.type in TEXT,
             prefix + 'check body idx')
        def check_box(x):
            left, top, width, height = x.left, x.top, x.width, x.height
            need(None not in (left,top,width,height) and min(width,height)>0 and min(left,top)>=0
                 and left+width<=p.slide_width+Pt(1) and top+height<=p.slide_height+Pt(1),
                 prefix + f'invalid placeholder geometry idx={x.placeholder_format.idx}')
        check_box(title[0])
        check_box(slots[body])
        points = row['points']
        need(isinstance(points, list) and 1 <= len(points) <= 4 and
             all(isinstance(t, str) and t.strip() and len(t.splitlines()) == 1
                 for t in [row['role'], row['claim'], row['notes'], *points]), prefix + 'use short single lines')
        if 'max_words_per_minute' in w:
            need(len(row['notes'].split())*60 <= w['durations'][i-1]*w['max_words_per_minute'],
                 prefix + 'spoken notes over word budget')
        refs = [locate(pages, ref, mat['primary']) for ref in row['refs']]
        need(refs, prefix + 'supply page quotes')
        sources = [f"{r['file']} p.{r['page']} L{r['line']}-{r['end_line']}" for r in refs]
        physical = sorted({r['page'] for r in refs})
        cites = [Path(mat['primary']).name+' p.'+','.join(map(str,physical))]
        use = {'title': title[0].placeholder_format.idx, 'body': body}
        table = None
        for kind, types in SLOTS.items():
            if kind not in row: continue
            idx = row[kind][0] if kind == 'figure' else row[kind]
            need(type(idx) is int and idx not in use.values() and idx in slots
                 and slots[idx].placeholder_format.type in types, prefix + 'wrong or reused '+kind+' idx')
            check_box(slots[idx])
            use[kind] = idx
            if kind == 'figure':
                _, n, box = row[kind]
                need(n in {r['page'] for r in refs}, prefix + 'quote the figure page')
                sig = extract(slide, slots[idx], source(mat['primary']), row[kind])
                sources.append(f"{mat['primary']} p.{n} crop {box}")
                refs.append(dict(file=mat['primary'], page=n, box_pt=box, image_sha1=sig))
            else:
                if table is None:
                    table = grid(source(mat['data']))
                    sources.append(f"{mat['data']} records 1-{len(table)}")
                    cites.append(f"{Path(mat['data']).name} 1–{len(table)}")
                (draw if kind == 'chart' else tabulate)(slide, slots[idx], table)
        # Catch fabricated or rounded digits. An agent still verifies subject, unit and direction.
        numbers = lambda text: set(re.findall(r'[+−-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?', text))
        known = ' '.join(r.get('quote', '') for r in refs)
        if table: known += ' ' + ' '.join(' '.join(r) for r in table)
        copy = '\n'.join([row['claim'], *points, row['notes']])
        extras = numbers(copy) - numbers(known)
        need(not extras, prefix + 'unsupported number(s) ' + str(sorted(extras)))
        if table:
            units = [re.search(r'[(（]([^()（）]+)[)）]$', h) for h in table[0][1:]]
            if all(units) and len({x[1] for x in units}) == 1:
                values = {v for r in table[1:] for v in r[1:]}
                for m in re.finditer(r'[+−-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?', copy):
                    if m[0] in values:
                        need(re.match(r'[ \t]*'+re.escape(units[0][1])+r'(?=$|[\s,.;:!?。，、；：！？）)])',
                                      copy[m.end():]), prefix + 'check measurement unit for '+m[0])
        weight = sum(1 if unicodedata.east_asian_width(c) in 'WF' else .61 for c in row['claim'])
        put(title[0], row['claim'], 25 if weight*29 > title[0].width/12700-15 else 29, True)
        put(slots[body], '\n'.join([*points,'   /   '.join(cites)]), 19 if len(use)>2 else 23)
        paragraphs = slots[body].text_frame.paragraphs
        for paragraph in paragraphs:
            props = paragraph._p.get_or_add_pPr()
            props.set('marL','0')
            props.set('indent','0')
        paragraphs[-1].font.size = Pt(13)
        if len(use)>2: paragraphs[0].font.bold = True
        slide.notes_slide.notes_text_frame.text = row['notes']
        item = dict(claim=row['claim'], notes=row['notes'], sources=sources,
            changes=[dict(action='create', section=row['role'], layout=name, idx=use)],
            uncertainty=row.get('uncertainty') or 'Verify interpretation against the quoted passages.')
        yield item, refs, table


def replay(slide, entry, refs, table, meta):
    mapping = entry['changes'][0]['idx']
    for kind, idx in mapping.items():
        obj = slide.placeholders[idx]
        if kind == 'title': need(obj.text == entry['claim'], 'wrong title on reopen')
        if kind == 'chart':
            verify_chart(obj.chart, table)
            expected = Counter(v for row in table[1:] for v in row[1:])
            rendered = next(x for x in meta['shapes'] if x['id'] == obj.shape_id)
            missing = expected - Counter(rendered.get('chart_text', '').split())
            if missing:
                meta['review'].append([obj.shape_id, 'check rendered data labels', dict(missing)])
        if kind == 'table': need(cells(obj) == table, 'table differs from source')
        if kind == 'figure': need(obj.image.sha1 == refs[-1]['image_sha1'], 'figure changed')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('input', type=Path, nargs='?', default=Path('/input'))
    parser.add_argument('--starter', type=Path)
    args = parser.parse_args()
    root = args.input.resolve()
    w, mat, source, pages = material(root)
    p = Presentation(source(w['template']))
    print('order', json.dumps(w, ensure_ascii=False))
    for master in p.slide_masters:
        for layout in master.slide_layouts:
            print(layout.name, [(x.placeholder_format.idx, x.placeholder_format.type.name,
                  [round(v/12700) if v is not None else None for v in (x.left,x.top,x.width,x.height)])
                for x in layout.placeholders if x.placeholder_format.type in (*TEXT, PH.CHART, PH.TABLE, PH.PICTURE, PH.TITLE, PH.CENTER_TITLE)])
    if args.starter:
        skeleton = [dict(layout=name, role='', claim='', body=None, points=[], notes='', refs=[])
                    for name in w.get('layouts', ['']*w['count'])]
        need(root not in args.starter.resolve().parents, 'write the outline outside the input')
        for row in skeleton:
            ids = [x.placeholder_format.idx for master in p.slide_masters for l in master.slide_layouts
                   if l.name == row['layout'] for x in l.placeholders if x.placeholder_format.type in TEXT]
            if len(ids) == 1: row['body'] = ids[0]
        with args.starter.open('x') as f:
            json.dump(dict(inputs={str(x.relative_to(root)):digest(x) for x in root.rglob('*') if x.is_file()},
                           slides=skeleton), f, ensure_ascii=False, indent=2)
    for n, page in enumerate(pages, 1):
        print(f"\n{mat['primary']} p.{n}")
        for j, line in enumerate(page.splitlines(), 1):
            if line.strip(): print(f'{j:4}', ' '.join(line.split()))
