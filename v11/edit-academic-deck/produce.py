"""Local entry point for report generation, a scoped correction or both."""
from pathlib import Path
from pptx import Presentation
from lxml import etree as ET
from contract import parse,digest
from bindings import need,unpack_chart
from research import article,verify_chart,add_page,compact
from editplan import correction
from opc import Package
import tempfile
import json,shutil,deck,patch,sys,re

def save(path,obj):
    path.write_text(json.dumps(obj,indent=2,ensure_ascii=False))
    return path

def protect(staged,new):
    # Appending pages with python-pptx can reserialize unrelated package parts.
    # Only retain additions and the indispensable presentation/manifest delta.
    a=Package(staged.read_bytes());b=Package(new.read_bytes())
    permitted={'[Content_Types].xml','ppt/presentation.xml','ppt/_rels/presentation.xml.rels'}
    need(set(a.files)<=set(b.files),'lost package part while appending')
    canon=lambda x:ET.tostring(x,method='c14n')
    for key in a.files:
        if key in permitted or a.files[key]==b.files[key]:continue
        need(key.endswith(('.xml','.rels')) and canon(a.xml(key))==canon(b.xml(key)),'review unexpected rewrite: '+key)
        b.files[key]=a.files[key]
    new.write_bytes(b.dump(set()))
    return sorted(set(b.files)-set(a.files))

def run(I,O,allow=False):
    def path(value):
        p=(I/value).resolve()
        need(p.is_file() and I in p.parents,'missing input or path outside source')
        return p
    O.mkdir(parents=True,exist_ok=True)
    need(I!=O and I not in O.parents and O not in I.parents,'use separate input and output paths')
    for name in ('evidence','proof','result.json','presentation.pptx','presentation.pdf'):
        need(not (O/name).exists(),'use a fresh output directory')
    o=O/'evidence';o.mkdir()
    inputs={str(f.relative_to(I)):digest(f) for f in I.rglob('*') if f.is_file()}
    spec=parse(path('case.json'));w=parse(path('artifacts/slide-workorder.json'));mat=parse(path('material.json'))
    for f in spec.get('input_files',[]):
        need('sha256' not in f or f['sha256']==digest(path(f['path'])),'input hash mismatch')
    mode=w['mode'];need(mode in ('create','edit','mixed'),'unsupported mode')
    n=w['count'];times=w['durations']
    need(len(times)==n and all(type(x) is int and x>0 for x in times) and sum(times)<=w['seconds'],'duration budget')
    template=path(w['template']);paper=mat.get('primary','')
    if allow:need(mode=='create','conflict recovery only for new decks')
    info=article(path(paper),path(mat['data']),allow,(I,w,mat) if mode=="create" else None) if mode!='edit' else None
    if info:save(o/'paper.json',info)
    if info and info.get('rankings'):save(o/'rankings.json',info['rankings'])
    caption=False
    start=None;before=[];mapping=[];anchors=[];staged=None;added=[];sources={}
    need(w.get('order') in (None,list(range(1,n+1))),'explicit reorder requires patch.py and a new mapping')
    if mode=='mixed':
        need('append' in w['instruction'].lower() and 'limitation' in w['instruction'].lower(),'verify authorized append')
    if mode=='create':
        need(all(x in w['instruction'].lower() for x in ('method','result','limitation')),'verify intended outline')
    if mode!='create':
        start=path(w['starting']);src=Presentation(start)
        if 'source_sha256' in w:
            need(w['source_sha256']==digest(start),'work order source digest mismatch')
        need(n==len(src.slides)+int(mode=='mixed'),'verify append count')
        need(not src._element.xpath('.//*[local-name()="sectionLst"]|.//*[local-name()="custShowLst"]'),'manual order review')
        need(all(s.element.get('show','1') not in ('0','false') for s in src.slides),'review hidden slides')
        if 'edits' in w:
            raise ValueError('check non-standard editing instructions')
        instruction=w.get('instruction','').strip()
        caption=mode=='edit' and bool(
            re.fullmatch(r'change only the supplied figure label, preserving data and all notes[.]?',instruction,re.I)
            or ('changes' not in w and __import__('figure_label').PROSE.fullmatch(instruction))
            or ('changes' not in w and re.match(r'(?:仅将第[0-9]+页的“|On slide [0-9]+ only, replace “)',instruction)))
        if 'changes' in w or caption:
            need(mode=='edit' and w.get('source_sha256')==digest(start),'explicit changes require bound source')
            request=path('task.md').read_text(encoding='utf-8-sig')
            if caption:
                need(not mat.get("register") and not mat.get("errata"),"review competing correction sources")
                from figure_label import bind
                changes=bind(w,request,src,start,mat,path)
            else:
                from scope import explicit_text
                explicit_text(w,request)
                changes=w['changes']
            need(changes and all(c['page'] in w['edit_pages'] and c.get('shape') not in w.get('protected_shapes',[]) and c.get('kind','text') in ('text','cell','notes') for c in changes),'outside explicit text scope')
            for c in changes:
                item=c['evidence'];line=item['line'];name=item['file']
                need(type(line) is int and line>0 and name.endswith(('.csv','.txt','.md')),'evidence line')
                raw=path(name).read_text(encoding='utf-8-sig').splitlines()[line-1]
                need(raw==item['quote'] and c['after'] and c['after'] in raw,'evidence mismatch')
                spans=list(re.finditer(re.escape(c['after']),raw))
                need(len(spans)==1,'missing or ambiguous replacement in evidence')
                patch.numeric_span(raw,*spans[0].span())
                sources.setdefault(c['page'],[]).append(f'{name} line {line}')
        elif mode=='edit' and mat.get('register'):
            from register import plan
            changes,refs=plan(src,w,path('task.md').read_text(encoding='utf-8-sig'),
                              path(mat['register']),path(mat['errata']))
            sources[changes[0]['page']]=refs
        else:
            changes,source_row=correction(src,w,path(mat.get('errata',paper)),info['axis'] if info else None,
                               path('task.md').read_text(encoding='utf-8-sig'),mat)
            sources[changes[0]['page']]=[mat.get('errata',paper)+' row '+str(source_row)]
        for key in ('edit_pages','protected_shapes','authorized_shapes','frozen'):
            if key in w:
                ids=w[key]
                need(isinstance(ids,list) and all(type(v) is int and v>0 for v in ids)
                     and len(ids)==len(set(ids)),'expected distinct positive IDs in '+key)
        for change in changes:
            if change.get('kind')=='notes':
                need('shape' not in change and w.get('protect_notes',False) is False and
                     w.get('allow_notes','changes' not in w) is True,
                     'notes must be authorized separately from slide objects')
                if 'authorized_shapes' in w:
                    need(w.get('allow_notes') is True,'add allow_notes only when explicitly authorized')
            else:
                sid=change.get('shape')
                need(type(sid) is int and sid>0 and sid not in w.get('protected_shapes',[]),'invalid or protected shape')
                need('authorized_shapes' not in w or sid in w['authorized_shapes'],'outside authorized shapes')
        cfg=dict(count=len(src.slides),source_sha256=digest(start),frozen=w.get('frozen',[]),changes=changes)
        staged=o/'corrected.pptx'
        scoped=(mode=='edit' and not caption and 'changes' not in w and not mat.get('register')
                and not w['instruction'].casefold().startswith('apply the single signed erratum '))
        audit=patch.edit(start,save(o/'edits.json',cfg),staged,verified_record=scoped,caption=caption)
        save(o/'patch-audit.json',audit)
        with tempfile.TemporaryDirectory() as scratch:
            before=deck.review(start,Path(scratch)/'baseline')['slides']
            if caption:
                from figure_label import snapshot,confirm
                label=changes[0]
                prior=snapshot(src,label,Path(scratch)/'baseline'/(start.stem+'.pdf'),label['before'])
        p=Presentation(staged)
        for j,s in enumerate(p.slides,1):
            selected=[c for c in changes if c['page']==j]
            refs=[f"{w['starting']} slide {j}"]
            if selected:
                refs+=sources[j]
                if info:
                    refs+=[mat['data']+' rows 1-'+str(len(info['table']))]
                    refs+=[f"{a['file']} p. {a['page']} line {a['line']}" for a in info['refs']]
            notes=s.notes_slide.notes_text_frame.text if s.has_notes_slide else ''
            mapping.append(dict(claim=s.shapes.title.text,notes=notes,changes=selected,sources=refs,uncertainty='Unchanged context retained from supplied deck.'))
    else:
        need(n==3,'choose a manual outline for other lengths')
        p=Presentation(template)
        if len(p.slides):
            need(w.get('replace_template_demo') is True,'template sample removal not authorized')
            for node in list(p.slides._sldIdLst):
                p.part.drop_rel(node.rId)
                p.slides._sldIdLst.remove(node)
    layout_names=w.get('layouts')
    if layout_names is not None:
        need(isinstance(layout_names,list) and len(layout_names)==n and
             all(isinstance(name,str) and name.strip() for name in layout_names),'expected one layout name per page')
    for kind in {'create':['methods','results','limits'],'mixed':['limits'],'edit':[]}[mode]:
        m,refs=add_page(p,kind,info,layout_names[len(mapping)] if layout_names else None,guard_footer=allow)
        if kind=='results' and info.get('disputed'):
            m['uncertainty']='Interpretation withheld for the flagged statement. Compare the source wording with the table and CSV.'
            if info.get('rankings'):
                m['uncertainty']='Source ranking withheld. See the comparison, scope and source locations in evidence/rankings.json.'
                if info.get('omit_plot'):
                    m['changes'].append(dict(action='withhold_chart',reason='Missing measurements, no imputation.'))
            m['changes'].append(dict(action='withhold',reason=m['uncertainty'],evidence='evidence/disputes.json'))
            save(o/'disputes.json',info['disputed'])
        mapping.append(m);anchors.append(dict(page=len(mapping),quotes=refs))
    save(o/'anchors.json',anchors)
    tmp=o/'presentation.pptx'
    if mode=='edit':shutil.copy2(staged,tmp)
    else:
        p.save(tmp)
        if mode=='mixed':added=protect(staged,tmp)
    final=Presentation(tmp);need(len(final.slides)==n,'page count')
    expected=Presentation(template)
    need((expected.slide_width,expected.slide_height)==(final.slide_width,final.slide_height),'template dimensions')
    for a,b in zip(expected.slide_masters,final.slide_masters,strict=True):
        need(ET.tostring(a._element,method='c14n')==ET.tostring(b._element,method='c14n'),'master mismatch')
    a,b=Package(template.read_bytes()),Package(tmp.read_bytes())
    for k in a.files:
        if k.startswith(('ppt/theme/','ppt/slideLayouts/')) and k.endswith('.xml'):
            need(k in b.files and ET.tostring(a.xml(k),method='c14n')==ET.tostring(b.xml(k),method='c14n'),'template chain mismatch')
    if mode=='create':
        from layout_guard import review as review_generated
        report=review_generated(tmp,O/'proof',anchors)
        from unit_guard import review as review_units
        report=review_units(tmp,O/'proof',report,info['axis'])
        final=Presentation(tmp)
    else:report=deck.review(tmp,O/'proof')
    if caption:
        revised=snapshot(final,label,O/'proof/presentation.pdf',label['after'])
        save(o/'caption-styles.json',confirm(prior,revised,label))
    data={};issues=[]
    if allow:
        import fitz,citations
        with fitz.open(O/'proof/presentation.pdf') as rendered:
            footer=[dict(page=i,**citations.inspect(page,slide)) for i,(page,slide) in enumerate(zip(rendered,final.slides,strict=True),1)]
        save(o/'citations.json',footer)
        issues.extend(item for item in footer if 'problem' in item)
    if info and info.get('disputed'):
        issues.append(dict(page=2,reason=mapping[1]['uncertainty'],source='evidence/disputes.json',conflicts=info['disputed']))
    for j,(slide,meta,m) in enumerate(zip(final.slides,report['slides'],mapping,strict=True),1):
        m.update(page=j,seconds=times[j-1])
        if layout_names:
            need(slide.slide_layout.name==layout_names[j-1],'unexpected layout on page '+str(j))
        need(meta['notes']==m['notes'] and meta['pdf_text'] and compact(w.get('brand','')) in compact(meta['pdf_text']),'missing notes or brand')
        if j==2 and mode=='create' and info.get('rankings'):
            review=info['rankings'][0]
            visible=compact(meta['pdf_text'])
            need(compact(m['claim']) in visible and m['claim']==slide.shapes.title.text,'review rendered ranking title')
            if review['verdict']!='supported':
                raw=compact(review['statement']['quote'])
                need(raw not in visible and raw not in compact(meta['notes']),'unchecked ranking repeated')
                need(any(o.has_chart for o in slide.shapes)!=bool(info.get('omit_plot')),'review chart availability')
        if j<=len(before) and not any(c.get('kind')=='notes' for c in m['changes']):
            need(meta['notes']==before[j-1]['notes'],'unauthorized note change on slide '+str(j))
        if j<=len(before) and not m['changes']:
            need(meta['raster_sha256']==before[j-1]['raster_sha256'],'untouched slide changed')
        if meta['review'] or meta['edge_words']:
            issues.append(dict(page=j,review=meta['review'],edge=meta['edge_words']))
        for x in slide.shapes:
            if not x.has_chart:continue
            rows=verify_chart(x.chart,info['table']) if info and m['changes'] else unpack_chart(x.chart.part)
            data[str(j)+'/'+str(x.shape_id)]=rows
            if m['changes']:m['sources']+=['embedded '+' / '.join(s[t]['range'] for t in ('tx','cat','val')) for s in rows]
    if mode=='edit' and scoped:
        from point_review import rendered
        proof=rendered(final,O/'proof/presentation.pdf',changes,data)
        save(o/'point.json',proof)
        mapping[proof['page']-1]['rendered_point']='evidence/point.json'
    save(o/'bindings.json',data)
    # A non-target slide must be visually unchanged even after a later append.
    pages=[]
    for j,(meta,m) in enumerate(zip(report['slides'],mapping,strict=True),1):
        prior=before[j-1] if j<=len(before) else None
        entry=dict(page=j,action='added' if not prior else ('edited' if m['changes'] else 'kept'),
                   source=m['sources'],seconds=m['seconds'],changes=m['changes'],
                   layout=meta['layout'],master=meta['master'],theme=meta['theme'],
                   rendered_fonts=meta['fonts'],pixel_sha256=meta['raster_sha256'],
                   preview=f'proof/page-{j:03d}.png',warnings=meta['review'])
        if prior:
            entry.update(previous_pixel_sha256=prior['raster_sha256'],
                         previous_source=w['starting'],
                         visible_change=prior['raster_sha256']!=meta['raster_sha256'],
                         notes_changed=prior['notes']!=meta['notes'],
                         previous_fonts=prior['fonts'])
            need(all(prior[key]==meta[key] for key in ('master','layout','theme','slide_id')),
                 'page identity or theme changed')
            if any(c.get('kind')!='notes' for c in m['changes']) and not entry['visible_change']:
                issues.append(dict(page=j,review='edited objects but unchanged render'))
        pages.append(entry)
    save(o/'page-diff.json',pages)
    pair=deck.pair(tmp,O/'proof/presentation.pdf')
    src=O/'presentation.pptx';pdf=O/'presentation.pdf'
    shutil.copy2(tmp,src);shutil.copy2(O/'proof/presentation.pdf',pdf)
    need(digest(src)==pair['source'] and digest(pdf)==pair['export'],'delivery differs from paired sources')
    need(inputs=={str(f.relative_to(I)):digest(f) for f in I.rglob('*') if f.is_file()},'inputs changed')
    checks=dict(source_sha256=digest(src),pdf_sha256=digest(pdf),paired=pair,added=added,seconds=sum(times),input_sha256=inputs,page_history='evidence/page-diff.json')
    if start is not None:
        checks.update(native_parts_changed=audit['parts'],
                      original_sha256=audit['before'],patched_sha256=audit['after'],
                      patch_audit='evidence/patch-audit.json',
                      preserved_pages=[p['page'] for p in pages if p['action']=='kept'])
    checks['chart_workbook_readback']=dict(record='evidence/bindings.json',verified=list(data))
    save(O/'result.json',dict(case_id=spec['case_id'],status='partial' if issues else 'complete',editable_source=src.name,export_artifact=pdf.name,content_map=mapping,compliance_checks=checks,exceptions=issues))
if __name__=='__main__':
    run(*[Path(v).resolve() for v in (sys.argv[1:] or ['/input','/app/output'])])
