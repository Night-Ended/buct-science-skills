"""Make an English, three-slide briefing after the author checks the source blocks."""
from pathlib import Path
import shutil, subprocess, sys
import fitz
import reconcile
import migrate
import claims
import facts
from pptx import Presentation
import compact, contract, deck, frames, paper, ranked

def need(ok, msg):
    if not ok:
        raise ValueError(msg)

def binding(base, manifest):
    listed = {}
    for record in manifest['input_files']:
        name = record['path']
        path = base / name
        need(name not in listed and not Path(name).is_absolute() and
             '..' not in Path(name).parts and base in path.resolve().parents,
             'Check each relative, unique input name')
        actual = contract.digest(path)
        need(actual == record['sha256'] and path.stat().st_size == record.get('bytes', path.stat().st_size),
             'Input has changed. Check '+name)
        listed[name] = actual
    return listed

def verbal(selection, unit):
    """Mention every row at the cutoff without using raw precision to break a tie."""
    lines, notes = [], []
    for group in selection['levels']:
        keys, readings = [], []
        for entry in group['rows']:
            name = ' / '.join(entry['key'])
            keys.append(name)
            value = entry['printed']
            readings.append(name+' at '+value+('' if value.endswith(unit) else ' '+unit))
        label = 'First' if group['position'] == 1 else 'Second'
        lines.append(label+'   '+', '.join(keys))
        verb = ' share '+label.lower()+' place' if len(keys)>1 else ' takes '+label.lower()+' place'
        notes.append(' and '.join(readings)+verb+'.')
    return lines, ' '.join(notes)

def make(plan):
    src, tmp, dest = Path('/input'), Path('/app/work'), Path('/app/output')
    need(not any(dest.iterdir()),'Use an empty destination')
    case = contract.parse(src/'case.json')
    evidence = dest/'evidence'
    evidence.mkdir()
    try:
        listed = binding(src,case)
        req = 'artifacts/slide-workorder.json'
        need({'task.md',req,'material.json'}<=set(listed),'Missing work order or material')
        w = contract.parse(src/req)
        from mandate import preflight,validate
        preflight(src,case,w,'rank',plan=plan)
        need(plan['order_sha256']==listed[req],'Recheck the table, timing and ranking specification')
        article = contract.parse(src/'material.json')['primary']
        need(article in listed and w['template'] in listed,'Source or template not declared')
        need(plan['source_sha256']==listed[article] and plan['request_sha256']==listed['task.md'],
             'Reconfirm the source and speaking plan after changes')
        need(w['instruction'].strip()==(src/'task.md').read_text().strip(),'Different presentation requests')
        need(type(w['places'])is int and type(w['count'])is int and w['mode']=='create' and w['count']==len(plan['slides'])==len(w['durations'])==len(w['layouts'])==3 and
             w['places']==2 and all(type(s)is int and s>0 for s in w['durations']) and
             sum(w['durations'])==w['seconds'] and w['words_per_minute']>0,
             'Review page count, two distinct levels and timing')
        t = w['table']
        need(w['order'] in ('highest','lowest') and t['unit'] and t['column'] in t['headers'][1:],
             'Confirm ranking direction and printed units')
        source, template = src/article, src/w['template']
        blocks = paper.extract(source,evidence/'blocks.json')
        with fitz.open(source) as doc:
            table = ranked.select(doc,t,order=w['order'],places=2,same_unit=t['headers'][1:])
        need(table['key_length']==1 and table['unit']==t['unit'],'Single label and shared printed unit required')
        compact.dump(evidence/'table.json',table)
        verification = {}
        try:
            protocol = migrate.recover(src, listed, w, table, blocks, plan, verification)
            reconcile.check(src, listed, w, table, blocks, protocol, verification)
            if 'review' not in plan:
                verification['basis']='Explicit task instruction plus recovered paper and CSV evidence. Exact rational calculation; final half-up rounding. Review citations manually.'
            ledger=facts.ledger(src,protocol,verification,table)
            compact.dump(evidence/'facts.json',ledger)
            verification['record_ledger']='evidence/facts.json'
            facts.reviewed(plan,contract.digest(src/'case.json'),verification)
            assessment = {}
            try:
                claims.inspect(plan, blocks, table, protocol, assessment, ledger)
            finally:
                compact.dump(evidence/'claims.json',assessment)
                verification['author_text']='evidence/claims.json'
        except (ValueError, TypeError, KeyError, OSError, IndexError, ArithmeticError, reconcile.csv.Error) as exc:
            reason = str(exc) if isinstance(exc, reconcile.Hold) else 'Review missing or unsupported protocol or data: '+str(exc)
            verification.update(status='hold',reason=reason)
            compact.dump(evidence/'draft.json',dict(status='DRAFT - NOT CLEARED FOR PRESENTATION',
                        case_id=case['case_id'],reason=reason,slides=plan['slides']))
            verification['withheld_draft']='evidence/draft.json'
            if 'review' not in plan:
                verification['basis']='Legacy plan under review. Do not deliver.'
                verification['located']={role:[dict(block=k,page=blocks[k]['page'],quote=blocks[k]['text'].strip()) for k in refs]
                                         for role,refs in verification.get('anchors',{}).items()}
            compact.dump(evidence/'reconciliation.json',verification)
            compact.dump(dest/'result.json',dict(case_id=case['case_id'],status='partial',content_map=[],
                compliance_checks=dict(input_sha256=listed,table='evidence/table.json',
                                       source_review='evidence/reconciliation.json'),exceptions=[reason]))
            subprocess.run([sys.executable,'-B',str(Path(__file__).with_name('contract.py')),'check'],check=True)
            return
        compact.dump(evidence/'reconciliation.json',verification)
        rows,spoken = verbal(table['selection'],t['unit'])
        book = Presentation(template)
        layout = plan['layout']
        need(layout in list(compact.layouts(book)) and
             all(book.slide_layouts[layout[0]].name==label for label in w['layouts']),
             'Check the approved shared layout and placeholder IDs')
        slides, records, entries = [], [], []
        for i,(item,sec) in enumerate(zip(plan['slides'],w['durations']),1):
            refs = item['refs']
            need(refs and all(blocks[k]['text'].strip() for k in refs),'Missing paper reference')
            witnesses = [dict(block=k,page=blocks[k]['page'],quote=blocks[k]['text'].strip()) for k in refs]
            page = t['page'] if i==2 else witnesses[0]['page']
            cite = f'{Path(article).name}   /   p. {page}'
            row = dict(slide=i,citation=cite)
            title,body,note = item['title'],item['body'],item['notes']
            if i==2:
                need(not body and any(x['page']==page for x in witnesses),
                     'Reserve slide two for calculated rankings and verify the table source')
                row.update(citation=cite+'   /   Table '+str(t['number']),table=table)
                title = t['column']+(' ranked from highest' if w['order']=='highest' else ' ranked from lowest')
                body = rows
                note = note.strip()+' '+spoken
            need(title.strip() and body and note.strip() and all(x.strip()for x in body),'Incomplete outline')
            need(len(note.split())*60<=sec*w['words_per_minute'],f'Review speaking time on slide {i}')
            slides.append(dict(title=title,body=body,notes=note))
            records.append((row,None))
            entries.append(dict(page=i,claim=title,notes=note+'\n'+row['citation'],seconds=sec,
                sources=[row['citation']]+[f"{article} p. {b['page']} block {b['block']}" for b in witnesses],
                supporting_blocks=witnesses,changes=['New slide on '+w['layouts'][i-1]],
                uncertainty='Order applies to printed values only.'))
        recipe = dict(slides=slides,count=3,seconds=w['seconds'],words_per_minute=w['words_per_minute'],
                      layout=layout,title_pt=28,body_pt=20)
        compact.dump(evidence/'plan.json',recipe)
        compact.compose(book,recipe,records)
        frames.audit_body(book,editable=False)
        original = tmp/'talk.pptx'
        book.save(original)
        compact.inspect(original,book,recipe,records,tmp)
        need(not frames.check(original,tmp/'talk.pdf'),'Review clipped body text')
        proof = tmp/'review'
        release = tmp/"presentation.pptx"
        shutil.copyfile(original,release)
        report = deck.review(release,proof)
        deck.verify_template(template,report)
        need(not any(s['review'] or s['edge_words']for s in report['slides']),'Check page edges and overflow')
        pair = deck.pair(original,proof/'presentation.pdf')
        need(binding(src,case)==listed,'Inputs changed before export')
        result = dict(case_id=case['case_id'],status='complete',content_map=entries,exceptions=[],
            editable_source='presentation.pptx',export_artifact='presentation.pdf',
            compliance_checks=dict(pair=pair,source_sha256=contract.digest(original),input_sha256=listed,
                                   template=True,author_text='evidence/claims.json',source_review='evidence/reconciliation.json',table='evidence/table.json'))
        validate(case,'rank',result)
        shutil.copytree(proof,dest/'proof')
        shutil.copyfile(original,dest/'presentation.pptx')
        shutil.copyfile(proof/'presentation.pdf',dest/'presentation.pdf')
        compact.dump(dest/'result.json',result)
        subprocess.run([sys.executable,'-B',str(Path(__file__).with_name('contract.py')),'check'],check=True)
    except Exception as exc:
        compact.dump(dest/'result.json',dict(case_id=case['case_id'],status='partial',content_map=[],
                     compliance_checks={},exceptions=[str(exc)]))
        raise
