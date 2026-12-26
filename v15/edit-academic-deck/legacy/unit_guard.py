"""Keep measured values with their stated units on newly composed pages."""
from copy import deepcopy
import json, re, shutil
import fitz
from lxml import etree as ET
from pptx import Presentation
from opc import NS, Package, one, xp, need
from layout_guard import flat, rect
import deck


def rows_on_page(page, box):
    # Font substitution can turn a single bilingual line into several PDF spans.
    lines = []
    for block in page.get_text('dict', flags=0)['blocks']:
        for line in block.get('lines', []):
            for s in line['spans']:
                b = fitz.Rect(s['bbox'])
                if not flat(s['text']) or not box.contains(fitz.Point((b.x0+b.x1)/2,(b.y0+b.y1)/2)):
                    continue
                need((box+(-1,-1,1,1)).contains(b) and page.rect.contains(b), 'measurement text exceeds placeholder')
                y = s['origin'][1]
                line_items = next((items for v,items in lines if abs(v-y)<2),None)
                if line_items is None:
                    line_items = []
                    lines.append((y,line_items))
                line_items.append((b.x0,s['text']))
    return [''.join(text for _,text in sorted(items)) for _,items in sorted(lines)]


def inspect(path, pdf, pattern):
    result = []
    with fitz.open(pdf) as doc:
        for i,(slide,page) in enumerate(zip(Presentation(path).slides,doc,strict=True),1):
            for shape in slide.shapes:
                if not shape.is_placeholder or not shape.has_text_frame or not pattern.search(shape.text):
                    continue
                lines = rows_on_page(page,rect(shape))
                need(flat(''.join(lines))==flat(shape.text),'cannot align all measurement text with export')
                mapping = [n for n,t in enumerate(lines) for c in flat(t)]
                offset = 0
                for index,p in enumerate(shape.text_frame.paragraphs):
                    text = p.text
                    measures = []
                    for m in pattern.finditer(text):
                        first = offset+len(flat(text[:m.start()]))
                        last = first+len(flat(m[0]))-1
                        measures.append(dict(text=m[0],start=m.start(),end=m.end(),
                                             lines=[mapping[first],mapping[last]]))
                    size = len(flat(text))
                    row_ids = sorted(set(mapping[offset:offset+size]))
                    offset += size
                    if not measures:continue
                    broken = any(a!=b for a,b in (item['lines'] for item in measures))
                    result.append(dict(page=i,part=str(slide.part.partname).lstrip('/'),
                                  shape=shape.shape_id,paragraph=index,broken=broken,
                                  title=slide.shapes.title is not None and shape.shape_id==slide.shapes.title.shape_id,
                                  text=text,render=[lines[j] for j in row_ids],measures=measures))
    return result


def split_at(text, measures, alternative):
    # Prefer a natural break between the group heading and the entire comparison.
    start = measures[0]['start']
    head = list(re.finditer(r' {2,}(?=\S)',text[:start]))
    if len(measures)>1:
        if head and not alternative:return head[-1].end()
        a,b = measures[0]['end'],measures[1]['start']
        clause = re.search(r'(?<=，)|(?<=；)|(?i:\bvs\.?\s+)',text[a:b])
        if clause:return a+clause.start()
    # Ordinary prose: group the original measurement at the nearest word boundary.
    first = next(m for m in measures if m['lines'][0]!=m['lines'][1])
    before = text[:first['start']]
    boundaries = list(re.finditer(r'\s+|(?<=[，；：])',before))
    if not boundaries:return None
    return boundaries[-2 if not alternative and len(boundaries)>2 else -1].end()


def adjust(package, records, alternative):
    touched = set()
    for item in records:
        if not item['broken']:continue
        need(not item['title'],'review title measurement wrapping manually')
        key = item['part']
        node = one(xp(package.xml(key),f".//p:sp[p:nvSpPr/p:cNvPr[@id='{item['shape']}']]"))
        para = xp(node,'./p:txBody/a:p')[item['paragraph']]
        run = one(xp(para,'./a:r'))
        label = one(xp(run,'./a:t'))
        text = item['text']
        need(label.text==text and not xp(para,'./a:fld|./a:br'),'review complex measurement text')
        pos = split_at(text,item['measures'],alternative)
        need(pos and flat(text[:pos]) and flat(text[pos:]),'no safe clause break for measurement')
        need(not any(m['start']<pos<m['end'] for m in item['measures']),'break inside value or unit')
        tail = deepcopy(run)
        label.text,one(xp(tail,'./a:t')).text = text[:pos],text[pos:]
        br = ET.Element('{'+NS['a']+'}br')
        run.addnext(br)
        br.addnext(tail)
        touched.add(key)
    return touched


def review(tmp, proof, report, caption):
    unit = re.search(r'[(（]([^()（）]+)[)）]',caption)
    if not unit:return report
    pattern = re.compile(r'(?<![\d.])[+−-]?\d+(?:\.\d+)?[ \t\u00a0]*'+re.escape(unit[1].strip())+r'(?![a-zA-Z0-9/])')
    log = dict(unit=unit[1],trials=[])
    root = tmp.parent
    try:
        before = inspect(tmp,proof/'presentation.pdf',pattern)
        log['original'] = before
        pages = {r['page'] for r in before if r['broken']}
        if not pages:
            log['outcome'] = 'unchanged'
            return report
        original = tmp.read_bytes()
        (root/'before-unit.pptx').write_bytes(original)
        seen = set()
        for n in range(2):
            package = Package(original)
            parts = adjust(package,before,n)
            material = tuple(ET.tostring(package.xml(k)) for k in sorted(parts))
            if material in seen:continue
            seen.add(material)
            folder = root/('unit-trial-'+str(n))
            folder.mkdir()
            candidate = folder/'presentation.pptx'
            candidate.write_bytes(package.dump(parts))
            trial = dict(parts=sorted(parts))
            log['trials'].append(trial)
            try:
                audit = deck.review(candidate,folder/'proof')
                after = inspect(candidate,folder/'proof/presentation.pdf',pattern)
                trial['rows'] = after
                for a,b in zip(before,after,strict=True):
                    need(all(a[k]==b[k] for k in ('page','shape','paragraph')) and
                         b['text'].replace('\v','')==a['text'],'measurement content changed')
                    need(not b['broken'],'measurement still spans lines')
                    need(a['broken'] or a['render']==b['render'],'unrelated measurement rewrapped')
                    need(len(b['render'])<=len(a['render']),'extra lines required')
                for i,(old,new) in enumerate(zip(report['slides'],audit['slides'],strict=True),1):
                    need(i in pages or old['raster_sha256']==new['raster_sha256'],'unrelated page changed')
                    if i in pages:
                        need(not new['review'] and not new['edge_words'],'check for clipped or overlapping text')
                        need(flat(old['pdf_text'])==flat(new['pdf_text']),'changed visible page content')
            except ValueError as exc:
                trial['reason'] = str(exc)
                continue
            proof.rename(root/'before-unit-proof')
            shutil.copytree(folder/'proof',proof)
            shutil.copyfile(candidate,tmp)
            log['outcome'] = 'verified'
            return audit
        raise ValueError('no verified value and unit placement within the existing frame')
    except Exception as exc:
        log.update(outcome='blocked',reason=str(exc))
        raise
    finally:
        (root/'unit-review.json').write_text(json.dumps(log,ensure_ascii=False,indent=2))
