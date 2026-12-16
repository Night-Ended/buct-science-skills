"""One command reads an adaptation work order and writes editable files and a trace."""
import argparse,contextlib,json,shutil,sys,traceback
from pathlib import Path
from pptx import Presentation
from contract import parse,digest
from deck import review,pair
from slots import compose,require
from planner import rank,reduce_or_change
from evidence import check_print,trace,inside

def store(p,obj):
    p.write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding="utf-8")
    return p

def run(root,output,adapter=None,citations=None):
    for name in ['result.json','presentation.pptx','presentation.pdf','proof','evidence']:
        require(not (output/name).exists(),"select an unused destination")
    ev=output/'evidence'
    ev.mkdir(parents=True)
    case=parse(root/'case.json')
    manifest=root/'material.json'
    material=parse(manifest) if manifest.is_file() else {}
    original=root/'artifacts/slide-workorder.json'
    order=parse(original) if original.is_file() else {}
    require(isinstance(order,dict) and isinstance(material,dict),"expected object metadata")
    require(original.is_file() or adapter,"supply reviewed --order based on the task")
    if adapter:
        additions=parse(adapter)
        require(isinstance(additions,dict),"adapter must contain an object")
        allowed={'starting','template','seconds','durations','count','replace_samples','replace_template_demo',
                 'brand','page_numbers','footer','title_steps','body_steps','table_steps','master',
                 'allowed_layouts','layouts','title_ids','audience'}
        require(set(additions)<=allowed,"unknown adapter key")
        for k,v in additions.items():
            require(k not in order or (type(v)==type(order[k]) and v==order[k]),f"cannot override {k}")
        order.update(additions)
    for k in ('page_numbers','replace_samples','replace_template_demo'):
        require(k not in order or type(order[k]) is bool,f"expected boolean for {k}")
    if 'replace_samples' in order and 'replace_template_demo' in order:
        require(order['replace_samples']==order['replace_template_demo'],"conflicting sample permissions")
    for k in ('layouts','allowed_layouts'):
        if k in order:
            require(isinstance(order[k],list) and order[k] and all(isinstance(v,str) and v.strip() for v in order[k]),f"expected names in {k}")
    store(ev/'effective-order.json',order)
    require(order.get("mode","adapt") in ("adapt","migrate","adaptation"),"review work order mode")
    src=inside(root,order.get('starting','artifacts/starting-deck.pptx'))
    target=inside(root,order.get('template','artifacts/target-template.pptx'))
    files={str(f.relative_to(root)):digest(f) for f in sorted(root.rglob('*')) if f.is_file()}
    for entry in case.get("input_files",[]):
        if isinstance(entry,dict) and "sha256" in entry:
            require(digest(inside(root,entry['path']))==entry['sha256'],"input digest mismatch")
    old=Presentation(str(src))
    theme=Presentation(str(target))
    count=len(old.slides)
    require(count==order.get('count',count)>0,"page count conflict")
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
    times=order.get('durations')
    warnings=[]
    if not manifest.is_file():
        warnings.append("No material.json. Check evidence coverage against the actual inputs.")
    if adapter:
        warnings.append("Adapted work order. Compare effective-order.json against the original instructions before sign-off.")
    if times is None:
        require(type(cap) is int and cap>=count,"supply speaking budget")
        times=[cap//count+int(i<cap%count) for i in range(count)]
        warnings.append("Estimated equal time allocation; review before delivery")
    require(len(times)==count and all(type(s) in (int,float) and s>0 for s in times) and sum(times)<=order.get("seconds",sum(times)),"speaking budget")
    original_review=review(src,ev/'original')
    if len(theme.slides):
        review(target,ev/'template')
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
    config.update(source=str(src),replace_samples=order.get('replace_samples',order.get('replace_template_demo',False)))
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
    for slide in report['slides']:
        for code in slide['review']:
            if code[-1] in ("outside slide","inspect overlap"):
                raise ValueError(f"inspect geometry on p.{slide['number']}: {code}")
        if slide['review'] or slide['edge_words']:
            warnings.append(f"p.{slide['number']}: inspect rendered text and edges in proof/review.json")
    reviews=parse(citations) if citations else None
    rows,problems,todo=trace(root,material,src,audit,times,reviews)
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
    store(ev/'render-comparison.json',[dict(page=r['page'],**r['render']) for r in rows])
    warnings.extend(problems)
    store(ev/'migration.json',audit)
    paired=pair(source,pdf)
    store(ev/'pair.json',paired)
    require(files=={str(f.relative_to(root)):digest(f) for f in root.rglob('*') if f.is_file()},"input changed")
    dest=output/source.name
    export=output/pdf.name
    shutil.copyfile(source,dest)
    shutil.copyfile(pdf,export)
    shutil.copytree(area/'proof',output/'proof')
    require(digest(dest)==paired["source"] and digest(export)==paired["export"],"final copy mismatch")
    result=dict(case_id=case['case_id'],status='partial' if warnings else 'complete',
                editable_source=dest.name,export_artifact=export.name,content_map=rows,
                compliance_checks=dict(input_sha256=files,source_sha256=digest(dest),pdf_sha256=digest(export),
                count=count,seconds=sum(times),rounds=attempt,template_sha256=digest(target),paired_pages=len(paired['pages']),
                review="Check scientific meaning, brand, font substitution and visual clutter on rendered pages."),
                exceptions=warnings)
    store(output/'result.json',result)
    print(result['status'],count,"pages,",attempt,"round(s)",warnings)

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument('--input',type=Path,default=Path('/input'))
    parser.add_argument('--output',type=Path,default=Path('/app/output'))
    parser.add_argument('--order',type=Path,help="reviewed JSON additions, no overrides")
    parser.add_argument('--citations',type=Path,help="completed evidence records in original order")
    args=parser.parse_args()
    run(args.input.resolve(),args.output.resolve(),args.order,args.citations)
