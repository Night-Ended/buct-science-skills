"""Stage work separately so a rejected atomic edit leaves no modified deck."""
from pathlib import Path
import json, shutil, sys, tempfile
from contract import parse, digest, validate
from bindings import need


def perform(src, output):
    src, output = src.resolve(), output.resolve()
    need(src != output and src not in output.parents and output not in src.parents,
         'use an independent output directory')
    output.mkdir(parents=True, exist_ok=True)
    need(not list(output.iterdir()), 'fresh output directory required')
    case = parse(src / 'case.json')
    tag = case['case_id']
    try:
        order = parse(src / 'artifacts/slide-workorder.json')
        count = order['count']
        need(type(count) is int and count > 0, 'expected a positive slide count')
        need(not any(p.is_symlink() for p in src.rglob('*')), 'symlink in input')
        for field in case.get('input_files', []):
            file = (src / field['path']).resolve()
            need(src in file.parents and file.is_file(), 'invalid input reference')
            need(field.get('bytes', file.stat().st_size) == file.stat().st_size and
                 field.get('sha256', digest(file)) == digest(file), 'changed material')
        with tempfile.TemporaryDirectory() as folder:
            stage = Path(folder)/'build'
            stage.mkdir()
            delivery = Path(folder)/'delivery'
            delivery.mkdir()
            if order['mode'] == 'create' and count >= 4:
                from briefing import make
                need(order.get('order') in (None, list(range(1, count + 1))),
                     'confirm order against document sequence')
                make(src, stage)
            else:
                from produce import run
                run(src, stage)
            result = parse(stage / 'result.json')
            need(result['case_id'] == tag and len(result['content_map']) == count,
                 'incorrect case or incomplete mapping')
            need(all((stage / name).is_file() for name in
                     ['presentation.pptx', 'presentation.pdf'] +
                     [f'proof/page-{p:03}.png' for p in range(1, count+1)]),
                 'missing presentation, export or preview')
            need(result['editable_source']=='presentation.pptx' and
                 result['export_artifact']=='presentation.pdf','review primary delivery paths')
            validate(case,stage)
            # Only materialize the delivery set. A proof of an earlier trial
            # can be mistaken for a final slide, even when the filename matches.
            allowed = {'presentation.pptx','presentation.pdf'}
            allowed.update(f'proof/page-{i:03}.png' for i in range(1,count+1))
            skipped={}
            for item in sorted(stage.rglob('*')):
                if not item.is_file():
                    continue
                key=item.relative_to(stage).as_posix()
                if key not in allowed and item.suffix.lower() in {'.png','.pptx','.pdf'}:
                    skipped[key]=dict(sha256=digest(item),bytes=item.stat().st_size)
                    continue
                target=delivery/key
                target.parent.mkdir(parents=True,exist_ok=True)
                shutil.copyfile(item,target)
            if skipped:
                with (delivery/'staging-digests.json').open('x',encoding='utf-8') as f:
                    json.dump(skipped,f,indent=2)
            validate(case,delivery)
            for entry in sorted(delivery.iterdir(),key=lambda t:t.name=='result.json'):
                shutil.move(str(entry),str(output/entry.name))
    except Exception as exc:
        # Diagnostics do not count as evidence of delivery.
        report = dict(case_id=tag, status='partial', editable_source='', export_artifact='',
                      content_map=[], compliance_checks=dict(delivery=False),
                      exceptions=[f'{type(exc).__name__}: {exc}'])
        contract=case.get('output_contract',{})
        if isinstance(contract, dict):
            for field in ('editable_source','export_artifact'):
                spec=contract.get(field)
                if isinstance(spec,dict) and spec.get('required') is False:
                    report.pop(field)
        if hasattr(exc, 'evidence'):
            report['content_map']=[exc.evidence]
            report['compliance_checks']['source_review']=exc.evidence
        with (output / 'result.json').open('x', encoding='utf-8') as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
        if hasattr(exc, 'evidence') and 'editable_source' not in report and 'export_artifact' not in report:
            validate(case,output)
            return
        raise


if __name__ == '__main__':
    perform(*map(Path, sys.argv[1:] or ['/input', '/app/output']))
