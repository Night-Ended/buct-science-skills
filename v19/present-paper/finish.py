"""Finish a reviewed custom outline without fabricating missing references."""
from pathlib import Path
import sys,shutil,json
import notes,deck,talk,paper
from contract import digest,parse
from reading import require
from brief import store,flat

def expand(cfg,pdf,working):
    """Only copy a complete, explicitly selected block of an inspected document."""
    if 'paper_sha256' not in cfg:
        return
    require(cfg['paper_sha256']==digest(pdf),'plan for another PDF')
    rows=paper.extract(pdf,working/'selected-blocks.json')
    def exact(ref,visible=False):
        if 'verbatim_block' not in ref:
            return
        key=ref.pop('verbatim_block')
        require(key in rows and not {'block','quote','claim','page'}.intersection(ref),'ambiguous block selector')
        raw=rows[key]['text'].strip()
        require(raw,'empty source block')
        ref.update(block=key,quote=raw)
        if visible:ref['claim']=raw
        else:ref['page']=rows[key]['page']
    for slide in cfg['slides']:
        for claim in slide['claims']:exact(claim,True)
        for item in slide.get('note_sources',[]):
            for ref in item['refs']:exact(ref)
    return store(working/'expanded-plan.json',cfg)


def finish(plan,I,O,decision=None):
    from mandate import stage
    stage(I,O,lambda work:_finish(plan,I,work,decision))

def _finish(plan,I,O,decision):
    def inside(name):
        f=(I/name).resolve()
        require(I in f.parents and f.is_file(),'missing input')
        return f
    spec=parse(inside('case.json'));w=parse(inside('artifacts/slide-workorder.json'))
    require(not spec.get("table_requirements"), "use compact.py for native tables")
    meta=parse(inside('material.json'));pdf=inside(meta['primary']);template=inside(w['template'])
    for f in spec.get('input_files',[]):
        require('sha256' not in f or digest(inside(f['path']))==f['sha256'],'stale inputs')
    deck.check_destination(O)
    cfg=parse(plan);pages=cfg['slides'];times=[r['seconds'] for r in pages]
    from mandate import preflight,validate
    route='finish'
    if decision is not None:
        require(decision['status'] in ('kept','corrected') and decision['selected']==digest(plan)
                and decision['plan']==digest(I/'plan.json') and decision['order']==digest(I/'artifacts/slide-workorder.json')
                and decision['task']==digest(I/'task.md') and decision['paper']==digest(pdf),'unverified correction decision')
        # A caller-supplied digest list alone does not prove a scoped change.
        # Independently reconstruct and bind the only authorized corrected plan.
        from photo import prepare
        import tempfile
        with tempfile.TemporaryDirectory() as scratch:
            selected=prepare(I,Path(scratch))
            require(parse(selected)==cfg and parse(Path(scratch)/'source-decision.json')==decision,
                    'changed correction or source record')
        route='correction'
    try:partial=preflight(I,spec,w,route,times,cfg)
    except ValueError as err:
        if O.is_dir() and not any(O.iterdir()) and not O.is_symlink():
            store(O/'result.json',dict(case_id=spec['case_id'],status='partial',content_map=[],exceptions=[str(err)],compliance_checks=dict(issued=False)))
        raise
    require(w['mode']=='create' and cfg['count']==w['count'] and sum(times)<=w['seconds'],'verify page count and time')
    require(times==w.get('durations',times),'unapproved time assignments')
    require(not cfg.get('replace_samples') or w.get('replace_template_demo') is True,'sample removal')
    if 'words_per_minute' in w:require(0<cfg.get('words_per_minute',0)<=w['words_per_minute'],'delivery speed')
    if 'layouts' in w:require([s['layout_name'] for s in pages]==w['layouts'],'layout policy')
    from tempfile import TemporaryDirectory
    submitted=plan
    d=O/'evidence'
    with TemporaryDirectory() as td:
        effective=expand(cfg,pdf,Path(td)) or submitted
        z=talk.build(pdf,template,effective,d)
        plan=d/'expanded-plan.json'
        shutil.copy2(effective,plan)
    report=parse(d/'proof/review.json');issues=[];mapping=[]
    template_check=deck.check_template(template,report)
    if z['unread_pages']:issues.append(dict(unread=z['unread_pages']))
    if z['missing_note_pages']:issues.append(dict(missing_notes=z['missing_note_pages']))
    if not cfg.get('words_per_minute'):issues.append('Check speaking rate.')
    for i,(m,s,r) in enumerate(zip(z['content_map'],pages,report['slides'],strict=True),1):
        refs=[f"{pdf.name} {c['source']} block {c['block']}" for c in m['claims']]
        if m['figure']:refs.append(f"{pdf.name} {m['figure']['label']} p. {m['figure']['page']}")
        require(flat(w.get('brand','')) in flat(r['pdf_text']),'template brand')
        if r['review'] or r['edge_words']:issues.append(dict(page=i,review=r['review'],edge=r['edge_words']))
        mapping.append(dict(page=i,claim=m['title'],notes=m['notes'],sources=refs+m['note_labels'],seconds=m['seconds'],
                       changes=[dict(layout=s['layout_name'],origin='reviewed plan')],uncertainty='Review interpretation and any paraphrase against the quotes.'))
    src=d/'presentation.pptx';out=d/'proof/presentation.pdf'
    checks=dict(seconds=sum(times),template=template_check,source_sha256=digest(src),pdf_sha256=digest(out),input_sha256={pdf.name:digest(pdf),template.name:digest(template)},outline_sha256=digest(submitted),plan_sha256=digest(plan),pair=deck.pair(src,out))
    if decision is not None:
        checks['source_decision']='source-decision.json'
        for entry in decision['pages']:
            page=mapping[entry['slide']-1]
            page['changes'].append({'source_fields':entry['changes'],'scope':entry['allowed']})
    result=store(d/'result.json',dict(case_id=spec['case_id'],status='partial' if issues else 'complete',editable_source=src.name,export_artifact=out.name,content_map=mapping,compliance_checks=checks,exceptions=issues))
    validate(spec,route,parse(result),partial=partial)
    store(d/'notes-audit.json',notes.audit(pdf,plan,src,result,allow_missing=True))
    shutil.copytree(d/'proof',O/'proof')
    for f in [src,out,submitted,result]:
        target=O/f.name if f!=submitted else d/'reviewed-plan.json'
        shutil.copy2(f,target)
if __name__=='__main__':
    args=sys.argv[1:];finish(Path(args[0]),*[Path(v).resolve() for v in (args[1:] or ['/input','/app/output'])])
