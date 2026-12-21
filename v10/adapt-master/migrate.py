"""One command reads an adaptation work order and writes editable files and a trace."""
import argparse,contextlib,json,shutil,sys,traceback
from pathlib import Path
import guardrails as safe
import subprocess
from pptx import Presentation
from contract import parse,digest,destinations
from deck import review,pair
from slots import compose,require
from planner import rank,reduce_or_change
from evidence import check_print,trace,inside,inset_permission

def store(p,obj):
    p.write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding="utf-8")
    return p

def number_clearance(task, order, page=None):
    """Only a scoped, affirmative instruction may enable an empty layout slot."""
    if order.get("page_numbers") is not True:
        return None
    import re
    empty = (r"(?:(?:the )?layout has an empty (?:slide )?number (?:slot|placeholder)|"
             r"(?:the )?(?:layout )?(?:slide )?number (?:slot|placeholder)(?: on (?:the )?(?:assigned |target )?layout)? is (?:completely |entirely )?(?:blank|empty))")
    take = (r"(?:you (?:may|can|must|should) )?(?:inherit|use) (?:the )?(?:sole|only|unique) "
            r"(?:(?:live|dynamic) )?(?:slide )?number field from (?:the |that |its )?"
            r"(?:own |target |corresponding |parent )?(?:slide )?master")
    english = rf"(?:{take} (?:when|if) {empty}|(?:only )?(?:when|if) {empty},? {take})"
    from evidence import whole_order, limited
    if not whole_order(order):
        return None
    vacant=r"(?:当|若|如果|仅当|只有)?版式(?:的)?页码(?:占位符|槽位?)(?:完全|全部)?(?:为空|空白)(?:时)?"
    approval=r"(?:才)?(?:明确)?(?:允许|可|可以|授权|应|必须|要求)(?:(?:并|且)要求)?"
    master=r"(?:该版式|其|它|该页)?(?:所属|对应|目标)?(?:的)?母[板版]"
    field=r"唯一(?:的)?(?:原生)?(?:动态)?页码字段"
    action=r"(?:继承|使用|取用|沿用|借用)"
    chinese=(rf"{vacant}[，,]?{approval}(?:从{master}{action}|{action}(?:自|从)?{master}的?)"
             rf"{field}(?:[，,](?:仍用|保持|沿用|保留)原(?:有)?(?:槽位|位置)(?:不变)?)?")
    # Optional single-page form binds a literal page AND the exact assigned layout.
    names=order.get('layouts') or []
    single=None
    if type(page) is int and 1<=page<=len(names) and names[page-1].strip():
        label=re.escape(names[page-1])
        single=(rf"第\s*{page}\s*页(?:的)?“{label}”版式(?:若|当|如果)页码(?:槽位?|占位符)"
                rf"(?:完全)?(?:为空|空白)(?:时)?[，,]?{approval}(?:从{master}{action}|{action}{master}的?){field}。?")
    direct=re.compile(r"第\s*(\d{1,4})\s*(?:至|到|–|-)\s*(\d{1,4})\s*页(?:须|必须|应)(?:直接)?"
                      r"(?:沿用|使用)各自版式的(?:动态)?页码字段。?")
    safe_note=re.compile(
        r"(?:(?:this )?inheritance is (?:expressly |explicitly )?(?:permitted|authorized)|"
        r"(?:if (?:any requirement|this) cannot be met, )(?:stop|halt)(?: before final delivery)?"
        r"(?: and (?:identify|report) the (?:page|slide), layout and (?:conflict|reason))?|"
        r"(?:never|do not) (?:insert|add|use) static (?:slide )?numbers?"
        r"(?:, use another slot or change protected content)?|"
        r"(?:禁止|不得)(?:用|使用|插入)静态数字(?:、改用其他位置或覆盖现有内容)?)"
        r"[。.]?",re.I)
    # Only exempt fully recognized protections against overwriting or faking labels.
    protection=re.compile(
        r"(?:(?:固定|已有|原有)?(?:审核)?文字(?:不可|不得)覆盖|"
        r"(?:不得|不可|禁止)覆盖(?:已有|原有|固定)?(?:文字|文本)(?:或其他字段)?|"
        r"(?:也)?(?:不得|不可|禁止)(?:(?:另加|另设)(?:静态数字|静态页码|页码)|添加静态(?:数字|页码))(?:或改成静态数字)?|"
        r"(?:never|do not) replace it or add a second number elsewhere)",re.I)
    def locate(raw):
        if not isinstance(raw,str):
            return None
        clauses = [s.strip() for s in re.split(r"(?<=[。！？])|(?<=[.!?])\s+|\n+",raw) if s.strip()]
        matches = [s for s in clauses if re.fullmatch("(?:"+english+"|"+chinese+")[。.]?",s,re.I)]
        local=[s for s in clauses if single and re.fullmatch(single,s)]
        if len(matches)+len(local)!=1:
            return None
        quote=(local or matches)[0]
        # Check the original paragraph before sentence splitting destroys abbreviations.
        if re.search(r"(?i)\b(?:pp?\.|pages?|slides?)\s*(?:#\s*)?\d|[:：?？]",raw):
            return None
        for clause in clauses:
            # Independent data locks do not restrict a separate number-field grant.
            if re.fullmatch(r"(?:do not|never) (?:correct|change|modify|edit|replace) (?:the )?(?:original |source |chart |table )?(?:measurements|data|readings|workbook values)\.?",clause,re.I):
                continue
            if clause==quote or safe_note.fullmatch(clause):
                continue
            span=direct.fullmatch(clause)
            if local and span and 1<=int(span[1])<=int(span[2])<=len(names) and not int(span[1])<=page<=int(span[2]):
                continue
            if re.fullmatch(r"For split measurements only, allow up to \d+ pt extra right inset in body placeholders\.",clause):
                continue
            parts=re.split(r"[，,]",clause.rstrip("。.!！"))
            scope=" ".join(x for x in parts if not protection.fullmatch(x.strip()))
            if limited(scope) or re.search(r"\binherit\w*|继承|母[版板]页码|不使用|不显示|禁止|锁定|撤销|不添加|不设|勿|别加|不加|不填|不补|不予|保留空白|保持空白",scope,re.I):
                return None
        return quote
    quote=locate(task)
    if not quote or ("instruction" in order and locate(order["instruction"])!=quote):
        return None
    return quote


def run(root,output,adapter=None,citations=None,samples=None):
    for name in ['result.json','presentation.pptx','presentation.pdf','proof','evidence']:
        require(not (output/name).exists(),"select an unused destination")
    ev=output/'evidence'
    ev.mkdir(parents=True)
    case=parse(root/'case.json')
    dest,export=destinations(case,output)
    manifest=root/'material.json'
    material=parse(manifest) if manifest.is_file() else {}
    task=(root/'task.md').read_text(encoding='utf-8-sig') if (root/'task.md').is_file() else ''
    original=root/'artifacts/slide-workorder.json'
    order=parse(original) if original.is_file() else {}
    require(isinstance(order,dict) and isinstance(material,dict),"expected object metadata")
    require(original.is_file() or adapter,"supply reviewed --order based on the task")
    if adapter:
        additions=parse(adapter)
        require(isinstance(additions,dict),"adapter must contain an object")
        require(task.strip(),"cannot transcribe missing task")
        basis=additions.pop('_basis',{})
        require(isinstance(basis,dict) and set(basis)==set(additions) and additions,
                'supply a verbatim task.md excerpt in _basis for every transcribed field')
        for key,quote in basis.items():
            require(type(quote) is str and quote.strip() and quote in task,'task excerpt missing for '+key)
        store(ev/'transcription.json',dict(task_sha256=digest(root/'task.md'),file_sha256=digest(adapter),quotes=basis))
        allowed={'mode','paper','sections','starting','template','seconds','durations','count','replace_samples','replace_template_demo',
                 'brand','page_numbers','footer','title_steps','body_steps','table_steps','master',
                 'allowed_layouts','layouts','title_ids','audience'}
        require(set(additions)<=allowed,"unknown adapter key")
        for k,v in additions.items():
            if k in ('replace_samples','replace_template_demo'):
                require(v is False,'sample deletion requires original structured permission')
            require(k not in order or (type(v)==type(order[k]) and v==order[k]),f"cannot override {k}")
        order.update(additions)
    for k in ('page_numbers','replace_samples','replace_template_demo','strict_contrast'):
        require(k not in order or type(order[k]) is bool,f"expected boolean for {k}")
    if 'replace_samples' in order and 'replace_template_demo' in order:
        require(order['replace_samples']==order['replace_template_demo'],"conflicting sample permissions")
    for k in ('layouts','allowed_layouts'):
        if k in order:
            require(isinstance(order[k],list) and order[k] and all(isinstance(v,str) and v.strip() for v in order[k]),f"expected names in {k}")
    inset_permission(task,order)
    store(ev/'effective-order.json',order)
    require(order.get("mode","adapt") in ("article","adapt","migrate","adaptation"),"review work order mode")
    target=inside(root,order.get('template','artifacts/target-template.pptx'))
    files={str(f.relative_to(root)):digest(f) for f in sorted(root.rglob('*')) if f.is_file()}
    for entry in case.get("input_files",[]):
        if isinstance(entry,dict) and "sha256" in entry:
            require(digest(inside(root,entry['path']))==entry['sha256'],"input digest mismatch")
    selections=None
    if order.get('mode')=='article':
        from article import draft
        src,selections=draft(root,order,material,ev)
        store(ev/'article.json',selections)
    else:
        src=inside(root,order.get('starting','artifacts/starting-deck.pptx'))
    old=Presentation(str(src))
    theme=Presentation(str(target))
    count=len(old.slides)
    require(type(order.get('count',count)) is int and count==order.get('count',count)>0,"page count conflict")
    require(not old._element.xpath(".//p:custShowLst|.//*[local-name()='sectionLst']"),"review sections and custom shows")
    require(all(s.element.get('show','1') not in ('false','0') for s in old.slides),"review hidden pages")
    require(not (order.get('page_numbers') and theme._element.get('firstSlideNum','1')!='1'),"review slide numbering")
    if 'title_ids' in order:
        ids=order['title_ids']
        require(isinstance(ids,list) and len(ids)==count and all(type(k) is int and k>0 for k in ids),"expected one positive title id per slide")
    if 'master' in order:
        require(type(order['master']) is int and order['master']>=0,"invalid master index")
    if order.get('layouts'):
        require(len(order['layouts'])==count,"layout list length")
    for key in ['body_steps','title_steps','table_steps']:
        if key in order:
            steps=order[key]
            require(steps and steps==sorted(set(steps),reverse=True) and all(type(v) in (float,int) and v>0 for v in steps),"descending approved sizes required")
    cap=order.get('seconds')
    require(cap is None or (type(cap) in (int,float) and cap>0),'invalid seconds')
    times=order.get('durations')
    warnings=[]
    if any(k in order for k in ('contrast','font','fonts','min_contrast','required_fonts','min_font','font_size')):
        warnings.append('Inspect additional font/contrast requirements against evidence/legibility.json.')
    if not task.strip():warnings.append('Missing task.md. Verify scope and permissions.')
    if not manifest.is_file():
        warnings.append("No material.json. Check evidence coverage against the actual inputs.")
    if not ('seconds' in order or 'durations' in order):
        warnings.append('No speaking budget in the task. No duration has been assigned.')
        times=[None]*count
    if adapter:
        warnings.append("Adapted work order. Compare effective-order.json against the original instructions before sign-off.")
    if "durations" not in order and cap is not None:
        require(type(cap) is int and cap>=count,"supply speaking budget")
        times=[cap//count+int(i<cap%count) for i in range(count)]
        warnings.append("Estimated equal time allocation; review before delivery")
    if "durations" in order or cap is not None:
        require(type(times) is list,"durations must be a list")
        require(len(times)==count and all(type(s) in (int,float) and s>0 for s in times) and sum(times)<=order.get("seconds",sum(times)),"speaking budget")
    before=store(ev/'input-inventory.json',safe.inventory(old))
    deferred=[]
    try:
        original_review=review(src,ev/'original')
    except (FileNotFoundError, subprocess.SubprocessError) as error:
        deferred.append(f'original export: {error}')
        store(ev/'original-failure.json',dict(error=str(error),traceback=traceback.format_exc()))
    else:
        store(ev/'original-visual.json',safe.visual(old,ev/'original'/(src.stem+'.pdf')))
    for page in parse(before):
        require(not page['conflicts'],' | '.join(page['conflicts']))
    if len(theme.slides):
        try:
            review(target,ev/'template')
        except (FileNotFoundError, subprocess.SubprocessError) as error:
            deferred.append(f'template export: {error}')
            store(ev/'template-failure.json',dict(error=str(error),traceback=traceback.format_exc()))
    else:
        from deck import inventory
        store(ev/'template.json',inventory(target))
    choices=[]
    for i,slide in enumerate(old.slides):
        try:
            choices.append(rank(slide,old,theme,order,i))
        except Exception as e:
            raise ValueError(f"source page {i+1}: {e}") from e
    store(ev/'options.json',choices)
    chosen=[0]*count
    config={k:order[k] for k in ('title_steps','body_steps','table_steps','footer','page_numbers') if k in order}
    # Pass only the indexed authorizations into the composition step.
    config['number_grants']={}
    if order.get("page_numbers"):
        for idx in range(1,count+1):
            basis=number_clearance(task,order,idx)
            if basis:
                config['number_grants'][str(idx)]=dict(basis=basis,
                    layout=order['layouts'][idx-1] if order.get('layouts') else None)
    config.update(source=str(src),replace_samples=order.get('replace_samples',order.get('replace_template_demo',False)))
    if samples:
        from samples import confirm
        require(not adapter and original.is_file() and not selections,'use the original migration order')
        record=confirm(samples,order,theme,target,root/'task.md')
        store(ev/'template-permission.json',record)
        config['replace_samples']=True
        warnings.append('Reviewed sample-page removal. Confirm the scope in evidence/template-permission.json.')
    if len(theme.slides) and not config['replace_samples']:
        from samples import inventory
        store(ev/'template-pages.json',dict(pages=inventory(theme),template_sha256=digest(target),
              task_sha256=digest(root/'task.md') if (root/'task.md').is_file() else None))
        raise ValueError('template contains slides. Review evidence/template-pages.json and GUIDE.md before using --samples')
    if 'body_inset_limit_pt' in order:
        config['body_inset_limit_pt']=order['body_inset_limit_pt']
    for attempt in range(1,6):
        area=ev/f"round-{attempt}"
        area.mkdir()
        config['pages']=[c[n] for c,n in zip(choices,chosen)]
        plan=store(area/'plan.json',config)
        source=area/'presentation.pptx'
        with (area/'compose.log').open('w') as log,contextlib.redirect_stdout(log):
            audit=compose(target,plan,source)
        store(area/'migration.json',audit)
        report=review(source,area/'proof')
        pdf=area/'proof/presentation.pdf'
        bad=check_print(pdf,Presentation(str(source)),config,order)
        store(area/'issues.json',bad)
        if not bad:
            break
        for i,notices in bad.items():
            chosen[i]=reduce_or_change(choices[i],chosen[i],order,notices)
    else:
        raise ValueError("no valid export within five attempts")
    require(not deferred,' | '.join(deferred))
    plots=safe.visual(Presentation(str(source)),pdf)
    from axis_review import trial
    source,area,audit,report,plots,notes=trial(source,area,audit,report,plots,order,task,config,ev)
    pdf=area/'proof/presentation.pdf'
    if order.get('page_numbers'):
        from evidence import printed_number
        import fitz
        reopened=Presentation(str(source))
        observed=[]
        with fitz.open(pdf) as pages:
            for j,(slide,page,record) in enumerate(zip(reopened.slides,pages,audit['pages'],strict=True)):
                note=printed_number(slide,page,j)
                where=record['numbering']
                require(where in ('master','layout','visible-master'),'no provenance for page number')
                observed.append(dict(page=j+1,layout=slide.slide_layout.name,field_source=where,
                    basis=config['number_grants'][str(j+1)]['basis'] if where=='master' else None,**note))
        store(ev/'page-fields.json',observed)
    require(audit['output']==digest(source),'chosen chart version does not match migration record')
    warnings.extend(notes)
    store(ev/'visual.json',plots)
    warnings.extend(w for p in plots for w in p['warnings'])
    for slide in report['slides']:
        for code in slide['review']:
            if code[-1] in ("outside slide","inspect overlap"):
                raise ValueError(f"inspect geometry on p.{slide['number']}: {code}")
        if slide['review'] or slide['edge_words']:
            warnings.append(f"p.{slide['number']}: inspect rendered text and edges in proof/review.json")
    reviews=parse(citations) if citations else None
    rows,problems,todo=trace(root,material,src,audit,times,reviews,selections)
    from legibility import inspect
    styles,alerts=inspect(source,pdf,report,order)
    store(ev/'legibility.json',styles)
    warnings.extend(alerts)
    for i,row in enumerate(rows):
        if order.get('page_numbers'):
            row['page_number']=observed[i]
        row['contrast_alerts']=styles[i]['low_contrast']
        row['unobserved_theme_fonts']=styles[i]['not_observed']
        if selections:
            row['selection']=selections[i]
            row['uncertainty']='Verbatim selection from the supplied outline. Check context and interpretation.'
            if 'data' in order['sections'][i]:
                row['sources'].append(order['sections'][i]['data']['csv']+' (source for chart and table)')
    if todo:
        store(ev/'citation-review.json',todo)
    if citations:
        store(ev/'citation-record.json',reviews)
    for row,before,after in zip(rows,original_review['slides'],report['slides'],strict=True):
        row["render"]=dict(preview=f"proof/page-{row['page']:03d}.png",
                           layout_before=before['layout'],layout_after=after['layout'],
                           original_fonts=before['fonts'],rendered_fonts=after['fonts'],
                           pdf_min_pt=after['min_pt'],review=after['review'],
                           edge_words=after['edge_words'],final_round=attempt)
    original_plots=parse(ev/'original-visual.json')
    for row,prior,checked,m in zip(rows,original_plots,plots,audit['pages'],strict=True):
        row['render'].update(findings=checked['warnings'],source_findings=prior['warnings'],
            authorized_changes=[o['label_change'] for o in m['slots'] if o.get('label_change')])
    store(ev/'render-comparison.json',[dict(page=r['page'],**r['render']) for r in rows])
    warnings.extend(problems)
    if not selections:
        from bindings import check
        inventory_matrix,alerts=check(root,source,rows)
        store(ev/'matrix-check.json',inventory_matrix)
        warnings.extend(alerts)
    decision=parse(ev/'chart-decision.json')
    store(ev/'migration.json',audit)
    paired=pair(source,pdf)
    store(ev/'pair.json',paired)
    require(files=={str(f.relative_to(root)):digest(f) for f in root.rglob('*') if f.is_file()},"input changed")
    for original_file,final_file in [(source,dest),(pdf,export)]:
        final_file.parent.mkdir(parents=True,exist_ok=True)
        with original_file.open('rb') as src_file,final_file.open('xb') as dst_file:
            shutil.copyfileobj(src_file,dst_file)
    shutil.copytree(area/'proof',output/'proof')
    require(digest(dest)==paired["source"] and digest(export)==paired["export"],"final copy mismatch")
    result=dict(case_id=case['case_id'],status='partial' if warnings else 'complete',
                editable_source=dest.relative_to(output).as_posix(),export_artifact=export.relative_to(output).as_posix(),content_map=rows,
                compliance_checks=dict(input_sha256=files,source_sha256=digest(dest),pdf_sha256=digest(export),
                count=count,seconds=sum(times) if None not in times else None,rounds=attempt,chart_decision=decision['decision'],template_sha256=digest(target),paired_pages=len(paired['pages']),
                slide_number_contrast_advisory=[r['page'] for r in styles if r['number_advisory']],
                review="Check scientific meaning, brand, font substitution and visual clutter on rendered pages."),
                exceptions=warnings)
    store(output/'result.json',result)
    print(result['status'],count,"pages,",attempt,"round(s)",warnings)

def partial(root,dest,error):
    """Never label the source deck, a stale preview or a failed attempt as final."""
    ev=dest/'evidence'
    book=ev/'input-inventory.json'
    data=parse(book) if book.exists() else []
    try:
        identity=parse(root/'case.json')['case_id']
    except Exception:
        identity=None
    files={str(f.relative_to(dest)):digest(f) for f in ev.rglob('*') if f.is_file()}
    drafts=sorted(ev.glob('round-*/presentation.pptx'))
    draft=str(drafts[-1].relative_to(dest)) if drafts else None
    errors=[f"{type(error).__name__}: {error}"]
    for path in sorted(ev.glob('*-failure.json')):
        errors.append(path.name+': '+parse(path)['error'])
    store(ev/'failure.json',dict(errors=errors,traceback=traceback.format_exc(),evidence=files,unapproved_draft=draft))
    rows=[dict(page=p['page'],claim=p['title'],notes=p['notes'],sources=[f"evidence/input-inventory.json page {p['page']}"],
            changes=[],seconds=None,uncertainty="Source inventory only. No verified final export.") for p in data]
    store(dest/'result.json',dict(case_id=identity,status='partial',editable_source=draft,export_artifact=None,content_map=rows,
          compliance_checks=dict(delivered=False,diagnostic='evidence/failure.json',input_sha256={
              str(f.relative_to(root)):digest(f) for f in root.rglob('*') if f.is_file()}),exceptions=errors))
    print("partial evidence only",errors,file=sys.stderr)

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument('--input',type=Path,default=Path('/input'))
    parser.add_argument('--output',type=Path,default=Path('/app/output'))
    parser.add_argument('--order',type=Path,help="reviewed JSON additions, no overrides")
    parser.add_argument('--citations',type=Path,help="completed evidence records in original order")
    parser.add_argument('--samples',type=Path,help="separate review of explicitly replaceable template examples")
    args=parser.parse_args()
    root,dest=args.input.resolve(),args.output.resolve()
    occupied=any((dest/name).exists() for name in ['result.json','presentation.pptx','presentation.pdf','proof','evidence'])
    try:
        run(root,dest,args.order,args.citations,args.samples)
    except Exception as error:
        if not occupied and (dest/'evidence').is_dir() and not (dest/'result.json').exists():
            partial(root,dest,error)
        raise
