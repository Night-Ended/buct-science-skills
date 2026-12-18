"""Read a checked work order, package evidence and replay from the same original files."""
from pathlib import Path
import argparse,csv,json,platform,sys,tempfile
from contract import parse,digest

def save(path,data):
    path.write_text(json.dumps(data,ensure_ascii=False,allow_nan=False,indent=2)+'\n',encoding='utf8')

def csvout(path,names,records):
    with path.open('w',encoding='utf8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=names)
        w.writeheader()
        w.writerows(records)

def resolve(folder,name):
    path=(folder/name).resolve()
    if folder.resolve() not in path.parents or not path.is_file():
        raise ValueError('missing input or invalid path: '+name)
    return path

def inputs(folder):
    return [dict(path=str(p.relative_to(folder)),sha256=digest(p)) for p in sorted(folder.rglob('*')) if p.is_file()]

def envelope(case,body,out,aliases):
    spec=case['output_contract']
    if not spec or 'case_id' not in spec or 'status' not in spec:
        raise ValueError('read contract and map required fields')
    if not isinstance(aliases,dict) or any(aliases.get(k,k)!=k for k in ('case_id','status')):
        raise ValueError('do not remap case identity or status')
    obj={};missing=[]
    for key in spec:
        field=spec[key] if isinstance(spec,dict) and isinstance(spec[key],dict) else {}
        target=aliases.get(key,key)
        artifact=target in ('usable.csv','clean.csv','qc.json','report.md','changes.json','cells.jsonl','origins.jsonl')
        if field.get('type')=='path' or (artifact and key in aliases):
            target=field.get('value',target) if field.get('type')=='path' else target
            if not isinstance(target,str) or not target or Path(target).is_absolute() or '..' in Path(target).parts:
                raise ValueError('invalid attachment path: '+key)
            path=(out/target).resolve()
            if out.resolve() not in path.parents or path==out.resolve()/'result.json':
                raise ValueError('invalid attachment path: '+key)
            if not path.is_file() or not path.stat().st_size:
                if not field.get('required',True):continue
                if body['status']!='partial':raise ValueError('missing attachment: '+key)
                missing.append(key)
                continue
            obj[key]=target
        elif target in body:
            obj[key]=body[target]
        elif field.get('required',True):
            raise ValueError('unmapped field: '+key)
        else:continue
        kind=field.get('type')
        kinds=dict(object=dict,array=list,string=str,integer=int,boolean=bool,number=(int,float))
        if kind in kinds and (not isinstance(obj[key],kinds[kind]) or kind in ('number','integer') and type(obj[key])==bool):
            raise ValueError('field type: '+key)
        if 'enum' in field and obj[key] not in field['enum']:raise ValueError('enum: '+key)
    if body['status']=='partial':
        if missing:
            failure=parse(out/'failure.json')
            failure['missing_required']=missing
            save(out/'failure.json',failure)
            with (out/'report.md').open('a',encoding='utf8') as f:
                f.write('\n仍缺 '+str(len(missing))+' 项必需附件，缺项清单见失败记录。\n')
        return obj
    if not any(aliases.get(k,k)=='result' for k in obj) and not any(isinstance(x,str) and (out/x).is_file() for x in obj.values() if x in ('report.md','analysis.json','clean.csv','usable.csv')):
        raise ValueError('no deliverable mapped')
    return obj

def build(src,out,plan_file,analyse):
    case=parse(src/'case.json')
    if not (src/'task.md').read_text(encoding='utf-8-sig').strip():raise ValueError('empty task')
    sources=inputs(src)
    for item in case.get('input_files',[]):
        d={'path':item} if isinstance(item,str) else item
        p=resolve(src,d['path'].removeprefix('/input/'))
        if d.get('bytes',p.stat().st_size)!=p.stat().st_size or d.get('sha256',digest(p))!=digest(p):
            raise ValueError('input changed: '+d['path'])
    cfg=parse(plan_file)
    save(out/'plan.json',cfg)
    summary,limits,issues,changes,status,versions=analyse(src,out,cfg)
    if sources!=inputs(src):raise ValueError('input drift')
    scripts=Path(__file__).resolve().parent
    code=out/'replay';code.mkdir()
    for f in sorted(scripts.glob('*.py')):(code/f.name).write_bytes(f.read_bytes())
    replay='python3 -B replay/deliver.py --input /input --plan plan.json --output /app/work/fresh'
    (out/'replay.txt').write_text(replay+'\n'+replay+' --verify\n')
    body=dict(case_id=case['case_id'],result=summary,status=status,sources=sources,uncertainty=limits,exceptions=issues,change_log=changes)
    def provenance():
        artifacts=[x for x in inputs(out) if x['path'] not in ('tools.log','provenance.json','result.json')
                   and not x['path'].startswith('replay/')]
        save(out/'provenance.json',dict(sources=sources,plan=digest(out/'plan.json'),python=platform.python_version(),
             packages=versions,command=replay,code=inputs(code),artifacts=artifacts))
    provenance()
    result=envelope(case,body,out,cfg.get('aliases',{}))
    if status=='partial':provenance()
    save(out/'result.json',result)

def run(analyse):
    parser=argparse.ArgumentParser()
    parser.add_argument('--input',type=Path,default=Path('/input'))
    parser.add_argument('--output',type=Path,default=Path('/app/output'))
    parser.add_argument('--plan',type=Path)
    parser.add_argument('--verify',action='store_true')
    args=parser.parse_args()
    src=args.input.resolve();out=args.output.resolve()
    plan=args.plan or src/'order.json'
    if src==out or src in out.parents or out in src.parents:raise ValueError('separate input and output')
    if not args.verify:
        out.mkdir(parents=True,exist_ok=True)
        if any(p.name!='tools.log' for p in out.iterdir()):raise FileExistsError(out)
        try:
            build(src,out,plan,analyse)
        except Exception as exc:
            reason=dict(status='failed',error=type(exc).__name__,reason=str(exc))
            if (out/'failure.json').exists():reason['initial']=parse(out/'failure.json')
            save(out/'failure.json',reason)
            raise
    else:
        with tempfile.TemporaryDirectory() as temp:
            ref=Path(temp);build(src,ref,plan,analyse)
            expected=inputs(ref)
            actual=[x for x in inputs(out) if x['path']!='tools.log']
            if actual!=expected:raise ValueError('replay mismatch: input, plan, engine or deliverables')
    print('verified' if args.verify else 'saved',out,digest(out/'result.json'))
