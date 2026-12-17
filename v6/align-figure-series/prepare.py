"""Build a reproducible static series from original SVGs and approved tables."""
from collections import Counter
import csv
import json
import math
import re
import shutil
import sys
from pathlib import Path
from lxml import etree as E
from contract import digest, parse
from series import tree, apply
from evidence import SVG, xy, lookup, closest


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def write(path, value):
    with path.open('x', encoding='utf-8') as f:
        json.dump(value, f, ensure_ascii=False, indent=2, allow_nan=False)


def read_order(job):
    cfg = parse(job)
    check(set(cfg) <= {'style', 'figures', 'assets', 'terms', 'defaults', 'reuse', 'flow', 'uniform', 'contain'}, 'order field')
    check(isinstance(cfg['figures'], list) and cfg['figures'], 'empty series')

    def source(name, folder=job.parent):
        p = (folder / name).resolve()
        check((job.parent.resolve() in p.parents or Path('/input') in p.parents)
              and p.is_file(), 'use approved inputs or staged files')
        return p

    previous = {}
    roles = {}
    if 'reuse' in cfg:
        prev = source(cfg['reuse'])
        library = parse(prev)
        previous = library['roles']
        prior_insets = library.get('contain', {})
        check(isinstance(prior_insets,dict) and all(
            k in previous and 'svg' in previous[k] and type(v) is int and v>=0
            for k,v in prior_insets.items()),'invalid previous SVG fitting policy')
        cfg['_prior_insets'] = prior_insets
        for role, v in previous.items():
            if 'attrs' in v:
                roles[role] = v
                continue
            kind = 'svg' if 'svg' in v else 'png'
            check(set(v) == {kind, 'sha256'} and v[kind] == v['sha256']+'.'+kind
                  and re.fullmatch(r'[a-f0-9]{64}',v['sha256']), 'unsupported prior role')
            file = source(v[kind],prev.parent)
            check(digest(file)==v['sha256'], 'prior asset changed: '+role)
            previous[role] = dict(v,path=str(file))
    if 'style' in cfg:
        current = parse(source(cfg['style']))
        fresh = current['roles'] if set(current)=={'roles'} else current
        for role,v in fresh.items():
            check(role not in previous or previous[role]==v, 'previous style differs: '+role)
            roles[role]=v
    check('style' in cfg or 'reuse' in cfg, 'supply a style or a delivery style to reuse')
    for role, data in roles.items():
        check(isinstance(data,dict) and set(data) in ({'attrs'}, {'attrs','fit'}) and data['attrs'],
              'supply fixed attributes in style, read prior exported roles via reuse')
    table = source(cfg['assets']) if cfg.get('assets') else None
    items = parse(table) if table else []
    check(isinstance(items, list), 'asset map must be a list')
    changes = []
    if cfg.get('terms'):
        with source(cfg['terms']).open(encoding='utf-8-sig', newline='') as f:
            reader = csv.DictReader(f)
            check(sorted(reader.fieldnames or []) == ['new', 'old', 'sheet', 'target'], 'terms columns')
            changes = list(reader)
        check(all(all(isinstance(v, str) and v.strip() for v in r.values()) and None not in r
                  for r in changes), 'missing field or empty term')
    pages = {}
    for f in cfg['figures']:
        check(set(f) <= {'input', 'name', 'non_nodes', 'bindings', 'edges', 'samples',
                         'source_sha256', 'nodes', 'keep_text', 'keep_images', 'expected', 'flow', 'flow_by', 'limits'}, 'unsupported figure field')
        name = f['name']
        check(re.fullmatch(r'[\w-]+', name) and name not in pages, 'unique sheet names')
        pages[name] = f
    for r in items:
        check(set(r) <= {'sheet', 'slot', 'role', 'file', 'sha256', 'node'} and
              {'sheet', 'slot', 'role'} <= set(r), 'asset columns')
    for row in items:
        check(all(isinstance(v,str) and v.strip() for v in row.values()), 'empty material field')
        prior=previous.get(row['role'],{})
        if 'file' in row:
            row['file'] = str(source(row['file'],table.parent))
        else:
            check('path' in prior,'asset missing without previous approved source')
            row['file']=prior['path']
        if 'path' in prior:
            check(digest(Path(row['file']))==prior['sha256'],'prior approved asset differs')
    check(all(r['sheet'] in pages for r in items + changes), 'table references absent sheet')
    return cfg, source, roles, items, changes, pages, previous


def unique(values, allowed):
    check(isinstance(values, list) and len(set(values)) == len(values)
          and set(values) <= set(allowed), 'unknown or duplicate object')
    return set(values)


def stage(job, folder):
    cfg, source, roles, assets, changes, pages, previous = read_order(job)
    defaults = cfg.get('defaults', {})
    check(set(defaults) <= {'circle', 'line', 'text'}, 'unsupported style group')
    contain=cfg.get('contain',{})
    check(isinstance(contain,dict) and set(contain)<={a['role'] for a in assets},'unknown asset for contain')
    saved_insets = cfg.get('_prior_insets',{})
    check(all(type(v) is int and v>=0 and saved_insets.get(k,v)==v for k,v in contain.items()),
          'review changed SVG inset before reuse')
    # Preserve the approved library, including roles absent in this addition.
    contain = {**saved_insets,**contain}
    plan = []
    audit = []
    assets_dir = folder / 'assets'
    assets_dir.mkdir()
    for role, saved in previous.items():
        if 'path' not in saved:
            continue
        kind = 'svg' if 'svg' in saved else 'png'
        target = assets_dir / saved[kind]
        if not target.exists():
            shutil.copyfile(saved['path'], target)
        roles[role] = {kind:target.relative_to(folder).as_posix(), 'sha256':saved['sha256']}
    for name, spec in pages.items():
        src = source(spec['input'])
        sha = digest(src)
        check(sha == spec.get('source_sha256', sha), 'wrong source')
        doc = tree(src)
        root = doc.getroot()
        check(root.tag == SVG+'svg', 'expected SVG')
        objects = {}
        for tag in ('circle', 'line', 'text', 'image'):
            found = [x for x in root.iter(SVG+tag)
                     if not any(a.tag in (SVG+'defs', SVG+'marker') for a in x.iterancestors())]
            check(all(x.getparent() == root and x.get('id') for x in found),
                  'use top-level objects with unique IDs')
            objects[tag] = {v.get('id'): v for v in found}
            for key in objects[tag]:
                lookup(doc, key)
        legends = unique(spec.get('non_nodes', []), objects['circle'])
        kept = unique(spec.get('keep_text', []), objects['text'])
        icons = unique(spec.get('keep_images', []), objects['image'])
        coords = {k: list(xy(v, ('cx','cy'))) for k,v in objects['circle'].items() if k not in legends}
        dots = {k: list(xy(objects['circle'][k], ('cx','cy','r'))) for k in legends}
        if 'nodes' in spec:
            check(unique(spec['nodes'], coords) == set(coords), 'node inventory differs')
        edits = []
        for row in (x for x in changes if x['sheet'] == name):
            key = row['target']
            check(key not in kept and key in objects['text'] and
                  not any(x['target'] == key for x in edits), 'term assignment')
            elem = objects['text'][key]
            check(not len(elem) and elem.text == row['old'], 'check original term: '+key)
            elem.text = row['new']
            edits.append(row)
        text = {k: ''.join(v.itertext()) for k,v in objects['text'].items()}
        arrows = {k:v for k,v in objects['line'].items() if v.get('marker-end')}
        if 'edges' in spec:
            edges = spec['edges']
            check(len(edges)==len(arrows) and {edge[0] for edge in edges} == arrows.keys(),
                  'edges must match input')
        else:
            edges = [[k, closest(xy(line, ('x1','y1')),coords), closest(xy(line, ('x2','y2')),coords)]
                     for k,line in arrows.items()]
        bindings = spec.get('bindings', {})
        mapping = {}
        for tag in ('circle','line','text'):
            for key in objects[tag]:
                if key in legends | kept:
                    continue
                if tag == 'line' and key not in arrows and key not in bindings:
                    continue
                role = bindings.get(key, defaults.get(tag))
                if role is not None:
                    check('attrs' in roles[role], 'style not defined for '+key)
                    mapping[key] = role
        check(set(bindings) <= mapping.keys(), 'unmatched explicit style binding')
        slots = [a for a in assets if a['sheet']==name]
        check(len(slots)==len(objects['image'])-len(icons) and
              {a['slot'] for a in slots}==objects['image'].keys()-icons,
              'need a unique binding for each empty slot')
        for key in icons:
            check(any(E.QName(k).localname=='href' and v.startswith('data:image/')
                      for k,v in objects['image'][key].attrib.items()), 'cannot keep an empty slot')
        links = {}
        fitted = {}
        for a in slots:
            slot=objects['image'][a['slot']]
            bound=a.get('node')
            check(bound is None or bound in coords, 'unrecognized asset node')
            if not slot.get('transform'):
                x,y,w,h0=xy(slot,('x','y','width','height'))
                matches=[k for k,v in coords.items() if math.dist(v,[x+w/2,y+h0/2])<1e-6]
                check(len(matches)<=1,'ambiguous asset center')
                if matches:
                    check(bound is None or bound==matches[0],'slot and node assignment disagree')
                    bound=matches[0]
            if bound is not None:
                links[a['slot']]=bound
            role = a['role']
            path = source(a['file'])
            kind = path.suffix.lower()[1:]
            check(kind in ('svg','png'), 'expected SVG or PNG')
            h = digest(path)
            check(a.get('sha256',h)==h, 'asset hash mismatch')
            if role in contain:
                from contain import fit
                check(kind=='svg', 'contain expects SVG sources')
                fitted[a['slot']] = fit(slot,tree(path),contain[role],coords.get(bound))
            target = assets_dir/(h+'.'+kind)
            rule = {kind:target.relative_to(folder).as_posix(), 'sha256':h}
            check(roles.setdefault(role,rule)==rule, 'role collision: '+role)
            if not target.exists():
                shutil.copyfile(path,target)
            mapping[a['slot']] = role
        flow = spec.get('flow',cfg.get('flow'))
        by = spec.get('flow_by','circle')
        check(by in ('circle','asset') and (flow is not None or 'flow_by' not in spec),
              'use flow_by with flow')
        if flow is not None:
            check(isinstance(flow,list) and all(isinstance(v,list) and len(v)==2
                  and all(isinstance(a,str) and a for a in v) and v[0]!=v[1] for v in flow),
                  'flow requires distinct source and destination roles')
            expected_flow = Counter(tuple(pair) for pair in flow)
            meanings = mapping
            if by == 'asset':
                check(len(set(links.values())) == len(links), 'ambiguous node icon')
                meanings = {node:mapping[slot] for slot,node in links.items()}
            actual_flow = Counter((meanings.get(start),meanings.get(end)) for _,start,end in edges)
            check(actual_flow==expected_flow, 'edge roles or count differ from requested flow')
        if arrows and 'edges' not in spec and flow is None:
            print(name,'Check inferred directions against the order before delivery:',edges)
        check(mapping, 'no approved changes in '+name)
        expected = spec.get('expected')
        if expected is not None:
            check(expected == mapping, 'mapping differs from supplied inventory')
        if legends and 'text' in defaults and 'keep_text' not in spec:
            raise ValueError('confirm which legend labels to preserve with keep_text')
        work = folder/(name+'.svg')
        doc.write(str(work),encoding='utf-8',xml_declaration=True)
        sheet = dict(name=name,input=work.name,map=mapping,expected=expected if expected is not None else mapping,
                     nodes=coords,edges=edges,legend_circles=dots,terms=text,
                     source_sha256=digest(work),limits=spec.get('limits',{}),samples=spec.get('samples',[]))
        sheet['origin']=dict(original_file=src.name,original_sha256=sha,
                             term_changes=edits,slot_nodes=links,requested_flow=flow,flow_by=by,
                             inferred_edges='edges' not in spec and bool(edges))
        if fitted:
            sheet['origin']['contain']=fitted
        plan.append(sheet)
        audit.append(dict(name=name,source_sha256=sha,changes=edits,
                          assets=[dict(a,file=Path(a['file']).name) for a in slots],
                          independent_inventory_supplied=expected is not None,
                          inferred_edges='edges' not in spec and bool(edges),
                          nodes=coords,legends=dots,edges=edges,text=text,mapping=mapping))
    write(folder/'inventory.json',audit)
    write(folder/'plan.json',dict(strict=True,roles=roles,figures=plan,retain=list(previous),contain=contain,**({'uniform':cfg['uniform']} if 'uniform' in cfg else {})))


def main():
    if len(sys.argv)!=3:
        raise SystemExit('prepare.py order.json new_work_dir')
    job, folder = map(Path,sys.argv[1:])
    folder.mkdir(exist_ok=False)
    stage(job,folder)
    draft = folder/'draft'
    record = apply(folder/'plan.json',draft)
    for item in record:
        print(item['figure'],len(item['objects']),'bindings',item['review'])
    print('Check inventory.json against the original files, then review all SVG and PNG pairs.')


if __name__=='__main__':
    main()
