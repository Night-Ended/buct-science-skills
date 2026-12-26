"""Select a single briefing or editing protocol before running its own checks. Never retry."""
import csv, json, sys, runpy, re
from delivery import check_manifest, creation, documents, review_limits
from pathlib import Path

HERE=Path(__file__).resolve().parent
SRC=Path('/input')
def unique(entries):
    if len(entries)!=len(dict(entries)):
        raise ValueError('Duplicate field in work order')
    return dict(entries)
def read(path):
    return json.loads((SRC/path).read_text(encoding='utf-8-sig'),object_pairs_hook=unique)
def select(case,order,material):
    if len(sys.argv)!=1: raise ValueError('Call the root entry without extra arguments')
    check_manifest(SRC,case)
    task=(SRC/'task.md').read_text(encoding='utf-8-sig')
    if type(order.get('count')) is not int or order['count']<1 or not isinstance(order.get('durations'),list) or len(order['durations'])!=order['count'] or not all(type(x) is int and x>0 for x in order['durations']):
        raise ValueError('Confirm page count and durations')
    if 'seconds' in order and (type(order['seconds']) is not int or sum(order['durations'])>order['seconds']):
        raise ValueError('Requested time exceeds the session')
    if 'corrections' not in material:
        review_limits(task)
        if re.search(r"(?i)\b(?:only verify|verify only|no files|report only|no previews?|do not (?:create|export|render|deliver|copy|issue)|never (?:export|deliver)|no copies)\b|仅核对|不得导出|禁止导出|切勿导出|只交记录|不要交付",task):
            raise ValueError('Verify permission for legacy baseline and final exports')
    if ('register' in material or order['mode']=='mixed' or
        (order['mode']=='create' and order['count']==3) or
        ('errata' in material and 'corrections' not in material)):
        if 'corrections' in material or 'changes' in order:
            raise ValueError('Overlapping identification or editing procedures')
        if 'register' in material and (order['mode']!='edit' or set(material)!={'primary','errata','register'}):
            raise ValueError('Verify original matrix register and signed record')
        if 'register' in material and material['primary']!=material['errata']:
            raise ValueError('Review competing signed sources')
        if set(case)-{'case_id','input_files','output_contract','editorial_policy'} or set(order)-{
           'mode','count','seconds','durations','order','template','brand','language','audience',
           'instruction','allow_partial','replace_template_demo','starting','source_sha256','allow_notes',
           'protect_notes','edit_pages','frozen','authorized_shapes','protected_shapes','layouts'}:
            raise ValueError('Unrecognized legacy scope. Review before export')
        if task.strip()!=order.get('instruction','').strip() and order['mode']=='create':
            raise ValueError('Verify the complete briefing instruction')
        if 'editorial_policy' in case:review_limits(case['editorial_policy'])
        if order['mode']=='create' and set(material)-{'primary','data','units','credit','identifier'}:
            raise ValueError('Review additional instructions for the three-page report')
        if order['mode']!='create' and ('source_sha256' not in order or order.get('allow_notes') is not True):
            raise ValueError('Check input digest and authorization')
        spec=case['output_contract']
        for k in ('editable_source','export_artifact'):
            if k not in spec:raise ValueError('Both outputs must be requested')
            if isinstance(spec,dict) and isinstance(spec[k],dict):
                field=spec[k]
                if field.get('required') is False and field.get('required_if')!='status=complete':
                    raise ValueError('Confirm both final outputs')
        return 'legacy'
    if order['mode']=='create':
        creation(task,case,order,material)
        return 'legacy'
    if order['mode']!='edit': raise ValueError('Review mixed or unspecified order')
    explicit='changes' in order
    if 'corrections' in material:
        if explicit or 'register' in material or 'errata' in material:
            raise ValueError('Competing correction sources. Confirm the requested procedure.')
        if set(material)-{'primary','data','description','corrections','credit','units'}:
            raise ValueError('Verify additional material restrictions: '+str(sorted(set(material)-{'primary','data','description','corrections','credit','units'})))
        if set(case)-{'case_id','input_files','output_contract','instruction','task','description','constraints',
                      'instructions','allow_delivery','allow_export','allow_copy','allow_files','forbid_delivery','no_files'}:
            raise ValueError('Verify additional case restrictions: '+str(sorted(set(case)-{'case_id','input_files','output_contract','instruction','task','description','constraints','instructions','allow_delivery','allow_export','allow_copy','allow_files','forbid_delivery','no_files'})))
        return 'sync_path'
    # Only use the older, multi-render path for the documented editable + PDF
    # contract. The operator must check permission for original and final proofs.
    fields={'mode','count','seconds','durations','edit_pages','frozen','starting','template',
            'source_sha256','instruction','language','audience','order','layouts','brand',
            'allow_notes','protect_notes','authorized_shapes','protected_shapes','changes','conditions'}
    unknown=set(order)-fields
    if unknown or set(case)-{'case_id','input_files','output_contract','editorial_policy'}:
        raise ValueError('Check unsupported scope or delivery fields: '+str(sorted(unknown)))
    documents(case['output_contract'])
    # For these legacy orders an actionable command, signed data or exact
    # replacement and explicit completion contract are jointly required.
    editorial=case.get('editorial_policy','')
    review_limits(task+'\n'+editorial)
    if re.search(r'\b(?:no files|json only|no copies|do not export|only return|never export|do not deliver|do not render)\b|禁止导出|仅核对|禁止交付',task+'\n'+editorial,re.I):
        raise ValueError('The legacy path requires authorized baseline and edited proofs')
    if explicit:
        if not order['changes'] or task.strip()!=order['instruction'].strip():
            raise ValueError('Require matching explicit replacement requests')
    elif not re.match(r'(?:please\s+)?(?:correct|update|revise|edit|amend|change|apply)\s+',task.strip(),re.I):
        raise ValueError('Require a signed, actionable edit instruction')
    if not isinstance(order.get('source_sha256'),str):
        raise ValueError('Verify bound starting file')
    if type(order.get('allow_notes'))!=bool or type(order.get('protect_notes'))!=bool or order['protect_notes']==order['allow_notes']:
        raise ValueError('Unclear speaker notes permission')
    if explicit:
        if set(material)-{'primary','research','identifier','data','units','credit'}:
            raise ValueError('Verify extra editorial restrictions')
        for c in order['changes']:
            if c.get('kind','text')=='notes' and order['protect_notes']:
                raise ValueError(f"Page {c['page']}: speaker notes locked. Withhold the entire request.")
    else:
        if set(material)!={'primary'}:
            raise ValueError('Verify correction source')
        f=(SRC/material['primary']).resolve()
        if not f.is_relative_to(SRC) or f.suffix.lower()!='.csv':
            raise ValueError('Expected a single signed correction file')
        with f.open(encoding='utf-8-sig',newline='') as handle:
            header=next(csv.reader(handle))
        if sorted(header)!=sorted('log series setting old new unit authority'.split()):
            raise ValueError('Unknown correction schema')
    return 'legacy'
def main():
    case={}
    # Refuse before creating even result.json, including on the exception path.
    target=Path('/app/output')
    if target.is_symlink() or not target.is_dir() or any(target.iterdir()):
        raise SystemExit('Choose an empty output directory. No files written.')
    try:
        case=read('case.json')
        pick=select(case,read('artifacts/slide-workorder.json'),read('material.json'))
    except Exception as exc:
        r=dict(case_id=case.get('case_id'),status='partial',content_map=[],compliance_checks={'route':'withheld'},exceptions=[str(exc)])
        with Path('/app/output/result.json').open('x') as f:json.dump(r,f,ensure_ascii=False)
        return
    path=HERE/pick
    sys.path.insert(0,str(path))
    try:
        runpy.run_path(str(path/'run.py'),run_name='__main__')
    except Exception:
        # Propagate a real crash. A validated evidence-only stop is different.
        report=target/'result.json'
        if not report.is_file() or set(q.name for q in target.iterdir())!={'result.json'}: raise
        rejected=json.loads(report.read_text())
        if rejected.get('status')!='partial' or not rejected.get('exceptions'):raise
        print('partial',rejected['exceptions'],file=sys.stderr)
if __name__=='__main__':main()
