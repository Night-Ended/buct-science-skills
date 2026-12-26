"""Compile explicitly approved single-chain SVG edits. Run in a fresh work directory."""
import csv
from copy import deepcopy
import tempfile
from PIL import Image, ImageChops
import json
import math
import re
import shutil
import subprocess
import sys
from pathlib import Path

from contract import digest, parse
from evidence import SVG, closest, ink, lookup, static, xy
from prepare import check, stage, write
from series import apply, render, tree


def file(folder, name):
    p = (folder/name).resolve()
    check(Path('/input') in p.parents and p.is_file(), 'missing input ' + str(name))
    return p


def columns(path, names):
    with path.open(encoding='utf-8-sig', newline='') as src:
        rows = csv.DictReader(src)
        check(sorted(rows.fieldnames or []) == sorted(names), 'check columns '+path.name)
        for row in rows:
            check(None not in row and all(v and v == v.strip() for v in row.values()), 'ambiguous row')
            yield [row[n] for n in names]


def positive(x):
    check(type(x) in (int,float) and math.isfinite(x) and x > 0, 'positive dimension required')
    return x


def palette(p, cfg):
    raw = parse(p)
    if 'roles_by_caption' in cfg:
        roles = raw['roles'] if set(raw)=={'roles'} else raw
        return roles, cfg['roles_by_caption'], cfg['text_role'], cfg['edge_role']
    check(set(raw)=={'stages','label','connector','node_border_px'}, 'map native roles explicitly')
    label, arrow = raw['label'], raw['connector']
    check(set(label)=={'ink','size_px','family'} and set(arrow)=={'ink','thickness_px'}, 'style fields')
    roles = {'caption':{'attrs':{'font-family':label['family'],'font-size':positive(label['size_px']),
                                  'fill':label['ink']}},
             'arrow':{'attrs':{'stroke':arrow['ink'],'stroke-width':positive(arrow['thickness_px'])}}}
    names = {}
    for text, style in raw['stages'].items():
        check(set(style)=={'interior','rim'}, 'unknown stage property')
        names[text] = 'node.'+text
        roles[names[text]] = {'attrs':{'fill':style['interior'],'stroke':style['rim'],
                                       'stroke-width':positive(raw['node_border_px'])}}
    return roles, names, 'caption', 'arrow'


def prior(folder):
    sty = file(folder,'style.json')
    roles = parse(sty)['roles']
    names, badges, shared = {}, {}, set()
    for page in parse(file(folder,'mapping.json')):
        for fmt in ('svg','png'):
            basename = page['figure']+'.'+fmt
            check(digest(file(folder,basename)) == page[fmt+'_sha256'], 'previous output changed')
        check(page.get('stages') and page.get('edges'), 'previous file lacks stage bindings, use prepare with confirmed bindings')
        hits = {obj['id']:obj for obj in page['objects']}
        check(len(hits)==len(page['objects']), 'duplicate prior object')
        arrows = {hits[e['edge']]['role'] for e in page['edges']}
        check(len(arrows)==1, 'need one explicit prior arrow role')
        edge, = arrows
        check(page.get('edge_role',edge)==edge, 'prior arrow mismatch')
        check(len(page['stages'])==len(page['nodes']) and
              {step['node'] for step in page['stages']}==page['nodes'].keys(),'prior inventory')
        changes = {r['target']:r for r in page['term_changes']}
        check(len(changes)==len(page['term_changes']),'ambiguous previous term')
        original = tree(file(folder,page['figure']+'.svg'))
        for obj in hits.values():
            elem = lookup(original,obj['id'])
            spec = roles[obj['role']]
            if 'attrs' in spec:
                check(all(elem.get(k)==str(v) for k,v in spec['attrs'].items()), 'prior style mismatch')
            else:
                check(spec['sha256']==obj['sha256'], 'prior material mismatch')
        for step in page['stages']:
            title, node, word = step['title'],step['node'],step['stage']
            label = lookup(original,title)
            circle = lookup(original,node)
            check(label.tag==SVG+'text' and circle.tag==SVG+'circle' and label.get('text-anchor')=='middle'
                  and xy(label,('x',))==xy(circle,('cx',)) and xy(label,('y',))>xy(circle,('cy',)),
                  'prior caption geometry')
            change = changes.pop(title,None)
            if change:
                check(change['old']==word and change['sheet']==page['figure'], 'prior change mismatch')
            display = change['new'] if change else word
            check(''.join(label.itertext())==display==step.get('display',display), 'prior caption mismatch')
            check(hits[title]['stage']==hits[node]['stage']==word, 'prior semantics disagree')
            role = hits[node]['role']
            check(names.setdefault(word,role)==role, 'prior stage conflict')
            shared.add((hits[title]['role'],edge))
            if 'slot' in step:
                slot = hits[step['slot']]
                check(slot['node']==node and slot['role']==step['asset_role'] and slot['stage']==word,
                      'prior slot conflict')
                size = positive(step['size_px'])
                x,y,w,h = xy(lookup(original,step['slot']),('x','y','width','height'))
                from route import confirm_prior
                confirm_prior(slot,x,y,w,h,size,xy(circle,('cx','cy')),parse(sty).get('contain',{}))
                value = (slot['role'],size,None)
                check(badges.setdefault(word,value)==value, 'prior art conflict')
        check(not changes, 'unverified prior title edit')
    check(len(shared)==1, 'need one approved caption and arrow role')
    return roles,names,*shared.pop(),badges


def materials(p):
    ans = {}
    if p.suffix.lower()=='.csv':
        rows = columns(p,['caption','file','size_px','sha256'])
    else:
        raw = parse(p)
        check(set(raw)=={'use_by_caption','badge_size_px'}, 'asset fields')
        rows = [(w,f,positive(raw['badge_size_px']),None) for w,f in raw['use_by_caption'].items()]
    for w,f,size,sha in rows:
        source = file(p.parent,f)
        check(w not in ans and (sha is None or digest(source)==sha), 'duplicate or changed asset '+w)
        ans[w] = ('asset.'+w,positive(float(size)),str(source))
    check(ans,'empty asset table')
    return ans


def slot(root, node, selected, size):
    cx,cy,r = xy(node,('cx','cy','r'))
    matches = []
    for e in root:
        if e.tag not in (SVG+'rect', SVG+'image'):
            continue
        if e.tag==SVG+'rect' and e.get('width')==e.get('height')=='100%' and not any(e.get(k) for k in ('x','y')):
            continue
        x,y,w,h = xy(e,('x','y','width','height'))
        if e.tag==SVG+'rect' and x==y==0 and (w,h)==xy(root,('width','height')):
            continue
        if (x+w/2,y+h/2)==(cx,cy):
            matches.append(e)
    check(len(matches)==1 and matches[0].get('id')==selected, 'confirm unique centered slot '+selected)
    e = matches[0]
    check(root.index(e)>root.index(node) and not len(e) and not (e.text or '').strip(), 'slot layer')
    allowed = {'id','x','y','width','height'}
    if e.tag==SVG+'rect':
        allowed |= {'fill','rx','ry'}
    check(set(e.attrib)<=allowed and min(w0:=xy(e,('width','height')))>0
          and max(math.hypot(*w0),size*math.sqrt(2))<2*r, 'slot content, style or dimensions')
    for obj in root.iter():
        check(all(v not in ('#'+selected,'url(#'+selected+')') for v in obj.attrib.values()),'referenced slot')
    e.tag = SVG+'image'
    e.attrib.clear()
    e.attrib.update(dict(id=selected,x=f'{cx-size/2:g}',y=f'{cy-size/2:g}',width=f'{size:g}',height=f'{size:g}'))


def preflight(doc):
    static(doc)
    root = doc.getroot()
    for e in root.iter():
        check(not set(e.attrib)&{'transform','class','style','opacity','display','visibility','mask',
                                 'clip-path','filter','fill-opacity','stroke-opacity'}, 'review effects first')
    check(all(e.tag in {SVG+n for n in ('defs','circle','text','line','rect','image')} for e in root),
          'inspect nonstandard elements manually')
    return root


def visible(final, png, keys):
    """Reject any target with no discernible contribution to the rendered page."""
    def rgb(p):
        with Image.open(p) as im:
            a = im.convert('RGBA')
            r = Image.new('RGB',im.size,'white')
            r.paste(a,mask=a.getchannel('A'))
            return r
    original = rgb(png)
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp)/'test.svg'
        for key in keys:
            copy = deepcopy(final)
            obj = lookup(copy,key)
            obj.getparent().remove(obj)
            copy.write(str(p),encoding='utf-8')
            render(p,p.with_suffix('.png'))
            diff = ImageChops.difference(original,rgb(p.with_suffix('.png')))
            check(max(v for _,v in diff.getextrema())>=24,'not visibly rendered '+key)


def main(job, folder):
    cfg = parse(job)
    root = Path('/input')/cfg.get('directory','')
    check(set(cfg)<={'directory','style','roles_by_caption','text_role','edge_role','terms','assets',
                    'reuse','pages','uniform','insert','inset'} and cfg['pages'], 'brief fields')
    folder.mkdir()
    order = dict(figures=[])
    if 'reuse' in cfg:
        check(not set(cfg)&{'assets','style','roles_by_caption','text_role','edge_role'},'reuse or new style')
        old = Path('/input')/cfg['reuse']
        roles,names,text,edge,badges = prior(old)
        order['reuse'] = str(file(old,'style.json'))
    else:
        check(('text_role' in cfg)==('edge_role' in cfg)==('roles_by_caption' in cfg), 'role fields')
        roles,names,text,edge = palette(file(root,cfg['style']),cfg)
        badges = materials(file(root,cfg['assets'])) if 'assets' in cfg else {}
        write(folder/'palette.json',dict(roles=roles))
        order['style'] = 'palette.json'
    if 'inset' in cfg:
        gap=cfg['inset']
        check(badges and 'reuse' not in cfg and type(gap)is int and gap>=0,'SVG inset only on initial icons')
        order['contain']={role:gap for role,size,src in badges.values()}
    check(type(cfg.get('insert',False))is bool,'confirm insert as boolean')
    if 'uniform' in cfg:
        check(set(cfg['uniform'])=={text},'only caption role permitted here')
        order['uniform']=cfg['uniform']
    changes = {}
    if 'terms' in cfg:
        for k,v in columns(file(root,cfg['terms']),['source','approved']):
            check(k not in changes,'duplicate source '+k)
            changes[k] = v
        check(changes,'empty terms')
    for role in [edge,text,*names.values()]:
        check(set(roles[role])=={'attrs'} or (role==text and 'uniform' in cfg and set(roles[role])=={'attrs','fit'}), 'supply fixed styles')
        for k,v in roles[role]['attrs'].items():
            if k in ('fill','stroke'):
                check(re.fullmatch(r'#[a-fA-F0-9]{6}',str(v)), 'use explicit solid colors')
            if k in ('font-size','stroke-width'):
                positive(float(str(v).removesuffix('px')))
    order['defaults'] = {'text':text,'line':edge}
    assets, edits, records, used = [], [], {}, set()
    for name,s in cfg['pages'].items():
        compact = 'sequence' in s
        check(re.fullmatch(r'[\w-]+',name),'sheet name')
        if compact:
            from route import plain,compile_route,caption_face
            check(set(s)<={'file','sequence','keep','legends','centers','limits'} and
                  ('limits' in s)==('uniform'in cfg),'sequence fields')
            s=dict(s);s.setdefault('file',name+'.svg')
            s.setdefault('legends',[]);s.setdefault('keep',[])
        else:
            check('insert' not in cfg and set(s)=={'file','route','keep','legends'}|({'limits'} if 'uniform' in cfg else set()),'sheet fields')
        source = file(root,s['file'])
        doc = tree(source)
        if compact:
            preview=plain(doc)
        svg = preflight(doc)
        if compact:
            s['route']=compile_route(svg,preview,s,badges,cfg.get('insert',False))
        route = s['route']
        check(len(route)>=2 and all(isinstance(r,list) and len(r)==(3 if badges else 2)
              and all(isinstance(v,str) and v.strip() for v in r) for r in route),'confirm all node IDs, captions and slots')
        nodes = [r[0] for r in route]
        circles = {e.get('id'):e for e in svg.findall(SVG+'circle')}
        check(len(set(nodes))==len(route) and set(nodes).isdisjoint(s['legends']) and
              set(nodes)|set(s['legends'])==circles.keys(), 'circle inventory')
        coords = {key:xy(circles[key],('cx','cy')) for key in nodes}
        arrows = [e for e in svg.findall(SVG+'line') if e.get('marker-end')]
        edges = [[e.get('id'),closest(xy(e,('x1','y1')),coords),
                  closest(xy(e,('x2','y2')),coords)] for e in arrows]
        check(len(edges)==len(nodes)-1 and sorted((a,b) for _,a,b in edges)==sorted(zip(nodes,nodes[1:])),
              'wrong direction, count or repeated-node order')
        expected = {k:edge for k,a,b in edges}
        bindings,stages = {},[]
        titles = {e.get('id'):e for e in svg.findall(SVG+'text') if e.get('id') not in s['keep']}
        for key,word,*icon in route:
            x,y = coords[key]
            from route import below
            matches = below(titles,coords,key)
            check(len(matches)==1,'no unique caption below '+key)
            label = matches[0]
            title = label.get('id')
            if compact:
                for attrs in (svg.attrib, label.attrib, roles[text]['attrs']):
                    check(str(attrs.get('font-weight', 'normal')).strip() in ('normal', '400')
                          and str(attrs.get('font-style', 'normal')).strip() == 'normal'
                          and 'font' not in attrs, 'inspect caption weight and style: '+title)
            check(not set(label.attrib)&{'dx','dy','rotate','textLength','lengthAdjust','writing-mode'}
                  and all(c.tag==SVG+'tspan' and not c.attrib and not len(c) for c in label),
                  'positioned or formatted span '+title)
            check(''.join(label.itertext())==word and word in names, 'caption or role mismatch '+key)
            check(title not in expected,'reused caption')
            for span in list(label):
                label.remove(span)
            label.text = word
            used.add(word)
            expected[key] = bindings[key] = names[word]
            expected[title] = text
            display = changes.get(word,word)
            if word in changes:
                edits.append([name,title,word,display])
            step = dict(node=key,title=title,stage=word,display=display)
            if not icon:
                for e in svg.findall(SVG+'rect'):
                    if e.get('width')==e.get('height')=='100%':
                        continue
                    u,v,w,h = xy(e,('x','y','width','height'))
                    check((u+w/2,v+h/2)!=(x,y) or (w,h)==xy(svg,('width','height')),
                          'confirm existing centered shape or supply assets')
            if icon:
                ref, = icon
                role,size,art = badges[word]
                slot(svg,circles[key],ref,size)
                item = dict(sheet=name,slot=ref,node=key,role=role)
                if art:
                    item.update(file=art,sha256=digest(Path(art)))
                assets.append(item)
                expected[ref] = role
                step.update(slot=ref,asset_role=role,size_px=size)
            stages.append(step)
        check(set(titles)=={s['title'] for s in stages}, 'list all protected text in keep')
        if compact:
            caption_face(roles[text],[step['display'] for step in stages])
        target = folder/(name+'.svg')
        doc.write(str(target),encoding='utf-8')
        order['figures'].append(dict(name=name,input=target.name,nodes=nodes,non_nodes=s['legends'],
            keep_text=s['keep'],bindings=bindings,edges=edges,expected=expected,source_sha256=digest(target),limits=s.get('limits',{})))
        records[name] = dict(stages=stages,edge_role=edge,original_file=source.name,original_sha256=digest(source))
    check(changes.keys()<=used, 'term not found in active titles')
    if assets:
        check('reuse' in cfg or badges.keys()==used, 'unused or absent asset mapping')
        write(folder/'assets.json',assets)
        order['assets']='assets.json'
    if edits:
        with (folder/'changes.csv').open('x',encoding='utf8',newline='') as f:
            csv.writer(f).writerows([['sheet','target','old','new']]+edits)
        order['terms']='changes.csv'
    write(folder/'order.json',order)
    work = folder/'work'
    work.mkdir()
    stage(folder/'order.json',work)
    draft = folder/'draft'
    rows = apply(work/'plan.json',draft)
    for row in rows:
        row['prepared_sha256'] = row['original_sha256']
        row.update(records[row['figure']])
        if 'reuse' in cfg:
            row['previous_style_sha256'] = digest(Path(order['reuse']))
        final = tree(draft/(row['figure']+'.svg'))
        boxes = []
        for step in row['stages']:
            title = lookup(final,step['title'])
            entry, = [v for v in row['objects'] if v['id']==step['title']]
            box = entry['uniform']['ink'] if 'uniform' in entry else ink(final,render,title)
            check(all(min(box[2],b[2])<=max(box[0],b[0]) or min(box[3],b[3])<=max(box[1],b[1])
                      for b in boxes),'overlapping captions')
            boxes.append(box)
            for obj in row['objects']:
                if obj['id'] in (step['title'],step['node'],step.get('slot')):
                    obj.update(node=step['node'],stage=step['stage'])
        if 'sequence' in cfg['pages'][row['figure']]:
            row['caption_face']=caption_face(roles[text],[step['display']for step in row['stages']])
            row['sequence']=[step['stage']for step in row['stages']]
            row['normalization_pixel_check']='equal before edits'
        visible(final,draft/(row['figure']+'.png'),
                [v[k] for v in row['stages'] for k in ('title','slot') if k in v])
        print(row['figure'],row['review'],boxes)
    (draft/'mapping.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2))
    print('Inspect draft and compare with originals before delivery.')


def deliver(draft):
    case = parse(Path('/input/case.json'))
    contract = case['output_contract']
    values = {k:v['value'] for k,v in contract.items() if v.get('type')=='path'}
    check(len(contract)==len(values)==len(set(values.values())), 'use manual packaging for other contracts')
    dirs = {Path(v).parent for v in values.values()}
    check(len(dirs)==1,'use manual packaging for multiple directories')
    parent, = dirs
    check(len(parent.parts)==1 and re.fullmatch(r'[\w-]+',parent.name),'expected one relative directory')
    rows = parse(draft/'mapping.json')
    required = {'style.json','mapping.json'} | {r['figure']+'.'+ext for r in rows for ext in ('svg','png')}
    check({Path(v).name for v in values.values()}==required,'contract and series differ')
    for r in rows:
        for ext in ('svg','png'):
            check(digest(draft/(r['figure']+'.'+ext))==r[ext+'_sha256'],'changed draft')
    for spec in parse(draft/'style.json')['roles'].values():
        for k in ('svg','png'):
            if k in spec:
                check(spec[k]==spec['sha256']+'.'+k and digest(draft/spec[k])==spec['sha256'],'changed asset')
                required.add(spec[k])
    check({p.name for p in draft.iterdir()}==required, 'extra or missing file')
    out = Path('/app/output')
    shutil.copytree(draft,out/parent)
    write(out/'result.json',dict(case_id=case['case_id'],**values))
    subprocess.run([sys.executable,'-B',Path(__file__).with_name('contract.py'),'check'],check=True)


if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='deliver':
        deliver(Path(sys.argv[2]))
    elif len(sys.argv)==3:
        main(*map(Path,sys.argv[1:]))
    else:
        raise SystemExit('brief.py brief.json new_dir | brief.py deliver new_dir/draft')
