"""Read and preflight in memory. Materialize a deck only for authorized export."""
import io, json, shutil, subprocess, sys, tempfile
from pathlib import Path
import fitz
from pptx import Presentation
from sync import prepare,sync,must
from proof import inputs,digest,layout_check,render_proof,inventory
from slide_scope import check_fields,check_text
from source_check import corroborate
from unchanged import plan_outputs,publish,complete_fields

def read(p):
    return json.loads(p.read_text(encoding='utf-8-sig'))
def encoded(obj):
    return json.dumps(obj,ensure_ascii=False,indent=2).encode('utf-8')
def save(p,obj):
    p.write_bytes(encoded(obj))

def export(work,data,doc,plan,checks):
    """Called only after validating all permissions, destinations and native data."""
    exe=shutil.which('soffice') or shutil.which('libreoffice')
    must(exe,'未安装 LibreOffice')
    work.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=work) as folder:
        d=Path(folder)
        ppt=d/'presentation.pptx'
        ppt.write_bytes(data)
        must(digest(ppt.read_bytes())==digest(data),'导出前文件摘要不符')
        checks.update(conversion_inputs=[digest(data)],baseline_rendered=False)
        proc=subprocess.run([exe,'-env:UserInstallation='+(d/'profile').resolve().as_uri(),
            '--headless','--convert-to','pdf:impress_pdf_Export','--outdir',str(d),str(ppt)],
            cwd=d,capture_output=True,timeout=120)
        pdf=ppt.with_suffix('.pdf')
        must(proc.returncode==0 and pdf.is_file(),'PDF 导出失败 '+proc.stderr.decode(errors='replace')[-350:])
        with fitz.open(pdf) as f:
            must(len(f)==len(plan),'PDF 页数不符，检查隐藏页')
            render_proof(doc,plan,f,None)
        payload=pdf.read_bytes()
        must(payload.startswith(b'%PDF-'),'预览导出格式错误')
        checks.update(rendered=True,pdf_pages=len(plan),visual_review='须直接检查交付 PDF，仅核对现稿，未渲染对照稿或另存预览图')
        return payload

def run(src=Path('/input'),work=Path('/app/work'),out=Path('/app/output'),manual=()):
    def source(name):
        p=(src/name).resolve()
        must(p.is_relative_to(src.resolve()) and p.is_file(),'输入缺失或越界 '+str(name))
        return p
    failure=dict(case_id=None,status='partial',content_map=[],compliance_checks={},exceptions=[])
    try:
        case=read(source('case.json'))
        failure['case_id']=case['case_id']
        result=dict(failure)
        contract=case.get('output_contract',{})
        w=read(source('artifacts/slide-workorder.json'))
        must(not manual,'外部改稿未经逐对象授权，不可进入自动交付流程')
        check_fields(w)
        check_text(case,'case')
        task=source('task.md').read_text(encoding='utf-8-sig') if (src/'task.md').exists() else ''
        check_text({'task':task},'task.md')
        mat=read(source('material.json'))
        check_text(mat,'material')
        raw,versions=inputs(w,source,mat)
        # No temporary directory, file write, presentation serialization or
        # subprocess is needed to distinguish verification from real revision.
        verify_only=False
        if not manual:
            must('template' in raw,'缺少指定模板')
            prepared=prepare(raw['starting'],w,raw['corrections'])
            verify_only=not any(e['changed'] for e in prepared[3])
            from scope import consistent
            must(consistent(prepared[3]),'正文、表、图、底表与备注原值不一致，核实签发行与页级原值 '+str([(e['page'],e['kind'],e['before'],e['line']) for e in prepared[3]]))
        pending=[] if manual else prepared[3]
        if pending:
            failure['compliance_checks']=dict(
                preflight_only=True,verified_locations=len(pending),change_count=0,
                locations=[{k:e[k] for k in ('page','kind','location','condition','metric','unit','before','new','source')} for e in pending])
        try:
            names,paths,direct=plan_outputs(contract,w,case,task,out,editing=not verify_only,log=pending)
        finally:
            locks_checked=list({(e['page'],e['shape_id']):e['scope_check']
                                for e in pending if 'scope_check' in e}.values())
            if locks_checked: failure['compliance_checks']['object_scope']=locks_checked

        proof_source=corroborate(mat,raw,source)
        if manual:
            draft,record=map(Path,manual)
            meta=read(record)
            plan=meta['content_map']
            log=meta['changes']
            checks=meta['compliance_checks']
            must(not meta.get('exceptions'),str(meta.get('exceptions')))
            for k,v in meta.items():
                if k not in result: result[k]=v
            data=draft.read_bytes()
        else:
            data,plan,log,parts,leaf_count,locks=sync(raw['starting'],w,raw['corrections'],prepared)
            must(verify_only==(not log),'预检与变更结果不一致')
            if verify_only:
                must(not parts and not leaf_count and data==raw['starting'],'零变更核验失败，原件字节存在差异')
            observed=[e for page in plan for e in page['claims']]
            sources=sorted({e['source'] for e in observed})
            mirrors=sum(bool(e.get('linked_change')) for e in observed)
            checks=dict(checked_xml_leaves=leaf_count,replayed=True,unchanged_outside_parts=True,edited_parts=parts,
                        protected_objects=locks,verified_locations=len(observed),sources=sources,
                        unchanged_count=len(observed)-len(log)-mirrors,linked_views=mirrors,change_count=len(log),
                        evidence=mat['corrections'],starting=w['starting'],frozen=w['frozen'],
                        template_policy='原稿母版与布局原样保留')
        if not manual:
            from book_review import verify_book
            checks['cell_review']=verify_book(raw['starting'],data,log)
        if 'authorized_shapes' in w:
            checks['authorized_shapes']=w['authorized_shapes']
            checks['verified_scope']=[dict(page=e['page'],kind=e['kind'],shape_id=e['shape_id'],
                                         permission=e['authority']) for e in observed
                                      if e['changed'] or e.get('linked_change')]
        doc=Presentation(io.BytesIO(data))
        if 'template' in raw: checks['template']=layout_check(raw,doc)
        if locks_checked: checks['object_scope']=locks_checked
        checks['versions']=versions
        count=len(doc.slides)
        must(count==len(plan)==w['count'],'计划与实页数不一致')
        times=[p['seconds'] for p in plan]
        must(times==w['durations'] and [p['page'] for p in plan]==list(range(1,count+1)),'页码或时间不符')
        checks.update(pptx_pages=count,seconds=sum(times),source_review=proof_source,
                      delivery_review=dict(request=direct,paths=paths,scope='task.md and work order',verify_only=verify_only))
        result.update(names)
        result.update(content_map=plan,compliance_checks=checks,changes=log,
                      page_plan='page-plan.json',change_log='changes.json')
        if not manual:
            notice=''
            if verify_only:
                notice='全部读数已符合批准值。'
                if 'editable_source' in paths: notice+='交付与原稿逐字节相同的副本。'
                if 'export_artifact' in paths: notice+='已由原稿导出 PDF 预览。'
                if not paths: notice+='仅交核对记录和空变更清单。'
                if 'export_artifact' not in paths: notice+='未导出或检查渲染画面。'
            result.update(change_count=len(log),no_changes=verify_only,
                          summary=(f"核对 {mat['corrections']}（{'、'.join(sources)}）与原稿 "
                                   f"{len(observed)} 处，实际 {len(log)} 处变更。"+notice))
        complete_fields(contract,dict(result,status='complete'))

        media={}
        if 'editable_source' in paths: media['editable_source']=data
        if 'export_artifact' in paths:
            media['export_artifact']=export(work,data,doc,plan,checks)
        else:
            must(verify_only or 'editable_source' in paths,'未获准交付演示稿')
            inventory(doc,plan)
            checks.update(rendered=False,visual_review='未导出 PDF 或预览，未进行画面与像素核对')
        versions['outputs']={names[k]:digest(media[k]) for k in paths}
        result['status']='complete'
        complete_fields(contract,result)
        publish(out,[(path,media[k]) for k,path in paths.items()]+
                [('page-plan.json',encoded(plan)),('changes.json',encoded(log)),('result.json',encoded(result))])
    except Exception as e:
        failure['exceptions'].append(f'{type(e).__name__} {e}')
        result=failure
        # The sole failure artifact is the prescribed conflict report.
        if not out.is_symlink() and not ((out/'result.json').exists() or (out/'result.json').is_symlink()):
            publish(out,[('result.json',encoded(failure))])
    print(result['status'],*result['exceptions'])
    return result

if __name__=='__main__':
    if len(sys.argv)!=1:raise SystemExit('Use the single root entry, no alternate draft')
    run()
