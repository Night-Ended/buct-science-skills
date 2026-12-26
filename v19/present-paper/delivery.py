"""Bind a new talk to explicit input restrictions and declared output paths."""
from pathlib import Path, PurePosixPath
import unicodedata
from contract import parse, digest


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def local(name, prefix):
    need(isinstance(name, str) and name, 'empty path')
    s = name.removeprefix(prefix + '/')
    rel = PurePosixPath(s)
    need(rel.parts and not rel.is_absolute() and s == rel.as_posix() and
         '..' not in rel.parts and chr(92) not in s and all(ord(c) >= 32 for c in s),
         'invalid path: ' + name)
    return s


def inputs(casefile, case, paper, template):
    root = casefile.resolve().parent
    listed = set()

    def locate(name):
        rel = local(name, '/input')
        p = (root / rel).resolve()
        need(root in p.parents and p.is_file(), 'missing input ' + rel)
        return p

    for obj in case.get('input_files', []):
        row = {'path': obj} if isinstance(obj, str) else obj
        p = locate(row['path'])
        need(p not in listed, 'repeated input: ' + p.name)
        if 'bytes' in row:
            need(row['bytes'] == p.stat().st_size, 'input size: ' + p.name)
        if 'sha256' in row:
            need(row['sha256'] == digest(p), 'input digest: ' + p.name)
        listed.add(p)
    article, theme = Path(paper).resolve(), Path(template).resolve()
    need(not listed or {article, theme} <= listed, 'use listed source and template')
    need(all(root in f.parents for f in (article, theme)), 'use original files from input')
    work = {}
    for name, key, actual in [('material.json', 'primary', article),
                              ('artifacts/slide-workorder.json', 'template', theme)]:
        if not (root/name).exists():
            continue
        obj = parse(locate(name))
        need(isinstance(obj, dict), 'read manually: ' + name)
        if key in obj:
            need(locate(obj[key]) == actual, name + ': different ' + key)
        if key == 'template':
            work = obj
    need(work.get('mode', 'create') == 'create', 'work order mode requires another workflow')
    return work


def constraints(work, prs, data, plan, evidence):
    def check(field, actual, limit=False):
        if field not in work:
            return
        target = work[field]
        if field == 'layouts':
            ok = isinstance(target, list) and target == actual
        elif field == 'durations':
            ok = (isinstance(target, list) and len(target) == len(actual)
                  and all(type(n) in (int, float) and n > 0 for n in target)
                  and target == actual)
        elif field == 'count':
            ok = type(target) is int and target == actual
        else:
            ok = (type(target) in (int, float) and target > 0
                  and (actual <= target if limit else actual == target))
        need(ok, f'work order {field}: requested {target}, got {actual}')
        evidence.setdefault('constraints', []).append(
            dict(origin='slide-workorder.json', field=field, expected=target, actual=actual))

    check('count', len(prs.slides))
    check('seconds', evidence['speech_seconds'], True)
    check('words_per_minute', plan.get('rate', 130), True)
    check('durations', [rec['seconds'] for rec, _ in data])
    check('layouts', [s.slide_layout.name for s in prs.slides])


def specification(spec):
    if isinstance(spec, list):
        need(all(type(x) is str for x in spec) and len(set(spec)) == len(spec), 'invalid fields')
        return {x: {} for x in spec}
    need(isinstance(spec, dict), 'unknown output contract')
    return {k: v if isinstance(v, dict) else {} for k,v in spec.items()}


def bindings(spec, pages):
    rules = specification(spec)
    paths = {'editable_source': 'talk.pptx', 'export_artifact': 'talk.pdf',
             'evidence': 'evidence.json'}
    if rules.get('content_map', {}).get('type') == 'path':
        paths['content_map'] = 'pages.json'
    for k, default in paths.items():
        name = rules.get(k, {}).get('value', default)
        rel = local(name, '/app/output')
        need(PurePosixPath(rel).suffix.lower() == Path(default).suffix, 'wrong extension: ' + k)
        paths[k] = name
    seen = set()
    for f in [*paths.values(), *pages, 'result.json']:
        p = PurePosixPath(unicodedata.normalize('NFC', local(f, '/app/output')).casefold())
        need(all(q != p and p not in q.parents and q not in p.parents for q in seen),
             'overlapping delivery names: ' + f)
        seen.add(p)
    return paths


def filename(out, value):
    p = out / local(value, '/app/output')
    need(out.resolve() in p.resolve().parents and not p.is_symlink(), 'unexpected output link')
    return p


def validate(result):
    types = dict(array=(list,), object=(dict,), string=(str,), path=(str,), boolean=(bool,),
                 number=(float,int), integer=(int,), null=(type(None),))
    for key, rule in specification(result['output_contract']).items():
        if key not in result:
            need(rule.get('required') is False, 'unfilled field ' + key)
            continue
        val = result[key]
        if 'type' in rule:
            need(type(val) in types.get(rule['type'], ()), 'check type of ' + key)
        if rule.get('type') == 'path':
            need(key in {'editable_source','export_artifact','evidence','content_map','deck'},
                 'no verified attachment for ' + key)
        if 'value' in rule:
            need(type(rule['value']) is type(val) and rule['value'] == val, 'expected value: ' + key)
        if 'enum' in rule:
            need(any(type(i) is type(val) and i == val for i in rule['enum']), 'enum: ' + key)
