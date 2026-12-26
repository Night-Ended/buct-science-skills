"""Resolve delivery restrictions before any temporary file or export."""
from pathlib import PurePosixPath
import re
from sync import must
from scope import restrictions
from slide_scope import DELIVERY
from delivery import release, review_limits

FILES={'editable_source':'presentation.pptx','export_artifact':'presentation.pdf'}
REPORTS=('page-plan.json','changes.json','result.json')

def specifications(contract):
    """Return every root obligation. A field map is not an empty required list."""
    result={}
    def add(name,spec,default=True):
        must(isinstance(name,str) and name.strip()==name and name and name not in result,
             '重名或缺失的合同字段 '+str(name))
        if spec is None or spec is True:spec={}
        elif isinstance(spec,str):
            spec={'value':spec} if name in FILES and spec.lower().endswith(('.pptx','.pdf')) else {'type':spec}
        must(type(spec) is dict,'未知合同字段说明 '+name)
        spec=dict(spec)
        must(type(spec.get('required',True)) is bool,name+' 的 required 必须为布尔值')
        must(spec.get('required_if') in (None,'status=complete'),'无法核准交付条件 '+name)
        if not default:spec.setdefault('required',False)
        result[name]=spec
    def add_set(fields,default=True):
        if isinstance(fields,list):
            for item in fields:
                if isinstance(item,str):add(item,{})
                else:
                    must(isinstance(item,dict) and 'name'in item,'字段清单缺少 name')
                    add(item['name'],{k:v for k,v in item.items() if k!='name'})
        else:
            must(isinstance(fields,dict),'交付字段需要字典或列表')
            for key,spec in fields.items():add(key,spec,default)
    if isinstance(contract,list):add_set(contract)
    else:
        must(isinstance(contract,dict),'交付合同需要字段字典或列表')
        named={'required','required_fields','properties','fields'}
        if 'properties' in contract:
            must(contract.get('type','object')=='object','需对象型根合同')
            named.update(('type','description','title'))
        for name,spec in contract.items():
            if name not in named:add(name,spec)
        for key in ('properties','fields'):
            if key in contract:
                # JSON Schema properties without an explicit required list
                # need confirmation instead of assuming all obligations away.
                add_set(contract[key],key=='fields' or not any(k in contract for k in ('required','required_fields')))
        for key in ('required','required_fields'):
            if key not in contract:continue
            required=contract[key]
            must(isinstance(required,list),key+' 须为字段列表')
            seen=set()
            for item in required:
                if isinstance(item,str):name=item;spec={}
                else:
                    must(isinstance(item,dict) and 'name' in item,key+' 缺少 name')
                    name=item['name'];spec={k:v for k,v in item.items() if k!='name'}
                must(isinstance(name,str) and name not in seen,key+' 重复或无效字段')
                seen.add(name)
                if name not in result:add(name,spec)
                f=result[name]
                must(f.get('required') is not False and spec.get('required',True) is True and
                     all(k not in f or (type(f[k]) is type(v) and f[k]==v) for k,v in spec.items()),
                     '清单必填与可选或字段声明冲突 '+name)
                f.update(spec);f['required']=True
    return result

def same(a,b):
    if type(a) is not type(b):return False
    if isinstance(a,list):return len(a)==len(b) and all(same(x,y) for x,y in zip(a,b))
    if isinstance(a,dict):return a.keys()==b.keys() and all(same(a[k],b[k]) for k in a)
    return a==b

def complete_fields(contract,result):
    """Validate the proposed final status before any rendering. Reject unsupported rules."""
    types={'array':(list,),'object':(dict,),'string':(str,),'str':(str,),'integer':(int,),
           'number':(int,float),'boolean':(bool,),'null':(type(None),),'path':(str,),'file':(str,)}
    for name,spec in specifications(contract).items():
        if name not in result:
            must(not spec.get('required',True) and spec.get('required_if') is None,
                 '无法完整提供合同字段 '+name+'，暂停交付')
            continue
        unknown=set(spec)-{'type','required','required_if','description','title','enum','value','const'}
        must(not unknown,'合同字段 '+name+' 含未核定要求 '+str(sorted(unknown)))
        value=result[name]
        if 'type'in spec:
            kind=spec['type']
            must(kind in types and type(value) in types[kind],name+' 交付类型不符')
            if kind in ('path','file'):
                must(name in FILES or (name=='page_plan' and value==REPORTS[0]) or
                     (name=='change_log' and value==REPORTS[1]),name+' 交付文件未经核实')
        if 'enum' in spec:
            must(isinstance(spec['enum'],list) and any(same(value,v) for v in spec['enum']),name+' 不在允许值内')
        for key in ('const','value'):
            if key in spec:must(same(value,spec[key]),name+' 与合同规定值不符')


    if isinstance(contract,dict):
        ambiguous=set(contract).intersection(('required','required_fields','properties','fields'))
        must(not ambiguous,'合同容器与逐字段要求冲突，需确认根级交付字段 '+str(sorted(ambiguous)))

def requested_path(k,spec,*,completing=False):
    if isinstance(spec,dict):
        flag=spec.get('required',True)
        must(type(flag) is bool,k+' 的 required 必须是布尔值')
        condition=spec.get('required_if')
        must(condition in (None,'status=complete'),'未知交付条件 '+k)
        if not flag and not (completing and condition=='status=complete'): return None
        must(spec.get('type','path') in ('path','str','string','file'),k+' 路径类型不明确')
        value=spec.get('value',FILES[k])
    elif spec in ('path','file','str','string',None,True):
        value=FILES[k]
    else: value=spec
    must(isinstance(value,str) and value and value.strip()==value,k+' 路径无效')
    path=value.removeprefix('/app/output/').removeprefix('./')
    must(not any(ord(c)<32 or c in '\\:' for c in path)
         and all(p not in ('','.','..') for p in path.split('/')),k+' 路径越界或含歧义 '+value)
    must(path.lower().endswith(PurePosixPath(FILES[k]).suffix),k+' 文件类型错误 '+value)
    return value,path

def bans(text,editing=False):
    excluded=set()
    for part in re.split(r'[。；;！!\n]|(?<=\.)\s+',text.lower()):
        line=' '.join(part.split())
        # Ordinary waivers ("no files are necessary") are not prohibitions.
        line=re.sub(r'\bno (?:deliverable |output )?(?:copies|previews?|files?|artifacts?|deliverables?|'
                    r'(?:pptx|deck|presentation|pdf)(?: (?:or|and) (?:pdf|pptx))?(?: files?)?) '
                    r'(?:(?:is|are) )?(?:necessary|needed|required|mandatory)\b','',line)
        if not line: continue
        # Never drop a whole clause merely because it mentions a lock
        # or a future error. Only resolved preconditions may remove a ban.
        line=re.sub(r'(?:do not|never|must not) (?:provide|create|submit|deliver|return|output) '
                    r'(?:any )?(?:empty|fake|placeholder|broken|invalid|blank) (?:files?|artifacts?|pdf|pptx)\b','',line)
        only=re.search(r'(?:only (?:return|provide|submit|deliver)|(?:return|provide|submit|deliver) only) '
                       r'(?:the |a )?(?:json|result\.json|audit|report|verification|summary)|'
                       r'(?:result\.json|json|report) only|(?:仅|只)(?:需)?(?:返回|交付|提交|输出)(?:核对|核验|记录|结果|报告|json|result\.json)',line)
        if only:
            excluded.update(FILES)
            continue
        prohibited=re.search(
            r"(?:do not|don't|must not|mustn't|never|may not|cannot|can not|shall not|forbidden to|"
            r"not allowed to|not permitted to|avoid) (?:deliver|send|submit|produce|provide|generate|"
            r"create|return|export|attach|issue|output|copy|publish|write|save|emit|include|give)\b|"
            r'(?:no (?:temporary |deliverable |output )?(?:copies|copy|previews?|files?|documents?|deliverables?|artifacts?|pptx|pdf|deck|slides?|presentation)\b)|'
            r'(?:prohibited|forbidden|not allowed|not permitted|must not be|may not be|shall not be)|'
            r'(?:禁止|严禁|不允许|不准|不可|不能|不得|请勿|不要|勿|不)(?:再|另|另外|向外|对外|直接|自行)?'
            r'(?:交付|交稿|提交|输出|发送|提供|生成|附带|交|导出|返回|写入|创建|复制|另存|给出|出具|出稿)',line)
        if not prohibited: continue
        target=line if prohibited[0] in ('prohibited','forbidden','not allowed','not permitted',
                                        'must not be','may not be','shall not be') else line[prohibited.start():]
        ppt=re.search(r'pptx?|powerpoint|presentation|slide deck|\bdeck\b|editable_source|cop(?:y|ies)|幻灯片|演示稿|源文件|原稿|副本',target)
        pdf=re.search(r'pdf|preview|预览|export_artifact',target)
        if ppt: excluded.add('editable_source')
        if pdf: excluded.add('export_artifact')
        if not (ppt or pdf) and re.search(r'files?|documents?|deliverables?|artifacts?|outputs?|cop(?:y|ies)|slides?|'
                                         r'文件|附件|材料|成稿|交稿|副本|出稿|交付|提交|导出',target):
            excluded.update(FILES)
    return excluded

def plan_outputs(contract,w,case,task,out,editing=False,log=()):
    wanted=specifications(contract)
    must(not out.is_symlink(),'交付目录不可为符号链接')
    from word_lock import resolve
    sources=[(name+'.'+k,str(obj.get(k,''))) for name,obj in (('workorder',w),('case',case))
             for k in ('task','instruction','instructions','constraints','description')]
    sources.append(('task.md',task))
    text='\n'.join(s for _,s in sources)
    effective=resolve(sources,w,log)
    prohibited=bans(restrictions(text,effective,editing),editing)
    for obj in (case,w):
        for key in DELIVERY.intersection(obj):
            must(type(obj[key]) is bool,key+' 必须为明确布尔许可')
        if (obj.get('allow_delivery') is False or obj.get('allow_files') is False or
            obj.get('no_files') is True or obj.get('forbid_delivery') is True):
            prohibited.update(FILES)
        if obj.get('allow_export') is False: prohibited.add('export_artifact')
        if obj.get('allow_copy') is False: prohibited.add('editable_source')
    fields={}
    paths={}
    for name in FILES:
        if name not in wanted: continue
        path=requested_path(name,wanted[name],completing=editing)
        if path is None: continue
        must(name not in prohibited,'交付冲突，指令禁止生成或提交 '+name+'，停止制作副本和导出')
        fields[name],paths[name]=path
    must('export_artifact' not in paths or 'editable_source' not in prohibited,
         '交付冲突，预览导出需要临时演示稿副本，指令禁止复制')
    if editing:
        must('editable_source' in paths,'未指定可交付的编辑稿或未授权交稿')
    if paths:
        review_limits(text)
        required=all(isinstance(wanted[k],dict) and wanted[k].get('required') is True for k in paths)
        direct=release(task,w,[fields[k] for k in paths],required)
        if editing:
            must(bool(log) and any(e.get('changed') for e in log),'无已复核更正，不能按改稿签发')
            # A directive to preserve the frozen set is local to that set.
            # Remove only a complete matching clause, after checking the set.
            clauses=re.split(r'[。！!\n]|(?<=\.)\s+',text)
            remaining=[]
            for clause in clauses:
                if re.fullmatch(r'(?i)(?:do not|never|must not) (?:edit|revise|change|modify) (?:the )?(?:frozen|locked) (?:slides|pages)\.?',
                                ' '.join(clause.split())):
                    frozen=set(w.get('frozen',[]))
                    must(frozen and not frozen.intersection(w['edit_pages']) and
                         not any(e['page'] in frozen for e in log if e.get('changed') or e.get('linked_change')),
                         '需确认冻结页清单')
                    continue
                remaining.append(clause)
            must(not re.search(r'(?i)\b(?:only verify|do not edit|do not revise|no changes|read.only review)\b|仅核验|只核对|不得修订',
                               '\n'.join(remaining)),'仅核验或另有限制，不允许自动改稿')
    else:
        direct=None
        must(not any(isinstance(wanted.get(k),dict) and wanted[k].get('required_if')=='status=complete' for k in FILES),
             '仅核对和完成时必交存在冲突，请核对合同与原稿交件许可')
    names=[*paths.values(),*REPORTS]
    for p in names:
        must(not any(q.casefold().startswith(p.casefold()+'/') for q in names),'交付路径冲突 '+p)
        dest=out
        for segment in p.split('/'):
            dest=dest/segment
            must(not dest.is_symlink(),'交付路径含链接 '+p)
            must(not dest.exists() or (dest!=out/p and dest.is_dir()),'交付路径已存在或冲突 '+p)
    return fields,paths,direct

def publish(out,items):
    # All paths were preflighted. Exclusive creation cannot replace earlier work.
    created=[]
    try:
        for path,data in items:
            must(data,'交付内容为空 '+path)
            dest=out/path
            dest.parent.mkdir(parents=True,exist_ok=True)
            must(dest.parent.resolve().is_relative_to(out.resolve()),'目标目录越界 '+path)
            with dest.open('xb') as f:
                created.append(dest)
                f.write(data)
            must(dest.read_bytes()==data,'交付后字节复核失败 '+path)
    except Exception:
        for f in reversed(created): f.unlink(missing_ok=True)
        raise
