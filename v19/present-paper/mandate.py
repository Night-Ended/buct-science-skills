"""Shared preflight for creation and previews. Nothing here grants a missing permission."""
from pathlib import Path
import re, math
from contract import parse

def need(test, reason):
    if not test: raise ValueError(reason)

def key(name):
    # Split both camelCase and acronym boundaries before case folding.
    name=re.sub(r'([A-Z]+)([A-Z][a-z])',r'\1_\2',name)
    name=re.sub(r'([a-z0-9])([A-Z])',r'\1_\2',name)
    return re.sub(r'[^a-z0-9\u3400-\u9fff]+','_',name.lower()).strip('_')

def same(a,b):
    if type(a)!=type(b):return False
    if type(a)is dict:return a.keys()==b.keys() and all(same(a[k],b[k]) for k in a)
    if type(a)is list:return len(a)==len(b) and all(same(x,y)for x,y in zip(a,b))
    return a==b

def normalized(v):
    return " ".join(v.split()).casefold().translate(str.maketrans({"’":"'","‘":"'","ʼ":"'","＇":"'"}))

def partial_clause(v,place):
    """Parse the same prohibition once per scalar, preserving linked restrictions."""
    t=normalized(v)
    matches=list(PARTIAL_BAN.finditer(t))
    for m in matches:
        rest=t[m.end():].lstrip()
        # Never drop a shared negation before a coordinated object or action.
        if rest and rest[0] not in '.!?;。！？；':
            raise ValueError(place+' review combined delivery restrictions: '+t[m.start():][:150])
    return PARTIAL_BAN.sub(' ',t),bool(matches)

def vet_text(v,place):
    need(type(v)is str,place+' must be plain text')
    text,_=partial_clause(v,place)
    text=re.sub(r'\bno (?:extra |additional )?(?:images?|previews?|copies|files?) (?:(?:are|is) )?(?:needed|required|necessary)\b','',text)
    ban=r"(?:do not|don't|never|forbid(?:den)?|without permission|not permitted|not allowed|may not|must not|shall not|cannot|no|avoid)"
    obj=r'(?:previews?|render(?:ing|s)?|exports?|p(?:ng|df|ptx?)s?|images?|slides?|decks?|presentations?|deliverables?|attachments?|copies|files?)'
    act=r'(?:export|generate|render|save|write|output|return|create|issue|deliver|copy|produce|provide|attach)'
    rules=[rf"\b{ban} (?:\w+ ){{0,4}}{act}\b",rf"\b{ban} (?:(?:any|additional|extra|other|more|final|new|editable|output|temporary|local|page|diagnostic|intermediate|presentation|pdf|png) ){{0,4}}{obj}\b",
           rf"\b{obj} (?:are |is |must be |shall be )?(?:forbidden|prohibited|disallowed|not (?:allowed|permitted|authorized|authorised))\b",
           r"\b(?:(?:json|results?|analysis|review|report|text|read|outline|verification|audit|checking|pdf|pptx)[ -]only|only (?:verify|review|inspect|audit|output|return|supply|deliver|provide) (?:the )?(?:report|record|text|json|result(?:\.json)?|pdf|pptx)\b)",
           r"\b(?:starting|existing|provided|source) (?:pptx|deck|presentation|slides?)\b|\b(?:approval pending|pending approval|not yet approved|revoked|withdrawn)\b",
           r"(?:禁止|严禁|不允许|不准|不得|不要|切勿|不可|不能|请勿|勿)(?:再|仅|另行|生成|直接|额外|擅自|任何|另存|临时|输出|制作|创建|页面|导出|[ ]|单独){0,5}(?:导出|生成|保存|复制|写入|制作|交稿|交付|预览|另存|出稿|图片|附件|文件|演示稿|幻灯片|png|ppt|pdf)|(?:只|仅)(?:需|许)?(?:核查|检查|核对|核验|审阅|交付报告|输出记录|返回结果)|原稿改版|已有演示稿|待签发|撤销许可"]
    rules += [r"\b(?:not|no|never|without|forbid|refrain from) (?:any |extra |saving |producing |generating |creating |exporting )?(?:slide )?(?:previews?|exports?|pngs?|pdfs?|copies|renderings?)\b",
              r'\b(?:only|solely) (?:a |an |the )?(?:summary|report|review|audit|outline|text|json)\b',
              r'(?:仅限|只限)(?:审核|审阅|文字|文本|大纲|核验)|(?:禁止|不许|不得|请勿)(?:发出|输出|制作|创建|出具|发布|另存|生成)']
    for expr in rules:
        hit=re.search(expr,text)
        if hit:raise ValueError(place+' requires permission review: '+hit.group(0))

VARIANTS={'permission','permissions','limits','constraints','conditions','requirements','output','delivery','policy','restrictions','options','authorization','authorisation','access','scope','outputs','rules','restrictions','delivery_policy','file_policy','render_policy','capabilities','instructions','controls','settings','policies','contract','permissions_policy','edit_scope','授权','限制','要求'}
TEXT={'task','prompt','description','instruction','instructions','request','directive','brief','editorial_policy','comments','notes_for_editor','message','guidance','special_instructions','task_description'}
ALLOW={'preview','previews','pdf','png','pngs','pptx','output','outputs','files','images','copy','copies','delivery','deliverables','export','exports','save','write','writing','render','renders','rendering','diagnostics','artifacts','attachments','create','creation','editing','editable_source','export_artifact','speaker_notes','notes','changes','modification','temporary_files','source_copy','file_creation','pdf_export','png_export','local_exports','page_previews','preview_images','slide_creation'}
RELEVANT=re.compile(r'(?:^|_)(?:allow\w*|authori[zs]\w*|permission\w*|permitted|can|may|edit\w*|modify\w*|modifiable|start\w*|original|existing|input_deck|base_deck|source_deck|deck|presentation|export\w*|preview\w*|render\w*|pdf|png|pptx|copy|copies|save|outputs?|delivery|deliverables?|files?|format\w*|require\w*|must|only|enabled|disabled|lock\w*|freez\w*|frozen|protect\w*|preserve\w*|keep|readonly|read_only|no|not|deny\w*|disallow\w*|forbi\w*|prohibit\w*|write|allowed|scope|limi\w*|restrict\w*|block\w*|policy|constraints?|condition\w*|min|max|time|timing|duration\w*|page\w*|slides?|count|template|layouts?|seconds|approval|signoff|status|obligations?|changes?|modes?)(?:_|$)|禁|权限|许可|签发|撤|锁|原稿|起始|冻结|预览|导出|只读|限制')
START={'starting','starting_deck','starting_pptx','starting_file','source_deck','base_deck','existing_deck','original_deck','input_deck','starting_presentation','source_presentation','starting_slides'}
def pos(x):return type(x)in (int,float) and math.isfinite(x) and x>0
ONLY={'read_only','readonly','review_only','verification_only','audit_only','report_only','json_only','no_files','dry_run','requires_approval'}
PARTIAL={'allow_partial','allow_partial_delivery','allow_partial_output','partial_allowed','partial_delivery_allowed'}
NEGATIVE={'no_partial','no_partial_delivery','deny_partial','partial_forbidden','complete_only'}
# Negative statements applying only to incomplete artifacts do not stop a
# complete presentation. Keep every surrounding restriction in the text.
PARTIAL_BAN=re.compile(
    r"\b(?:do not|never|must not|cannot|don't) (?:issue|send|submit|deliver|export|provide|attach|return|release) (?:any |a |an )?(?:partial(?:ly corrected)?|incomplete) (?:slides?|files?|drafts?|presentations?|outputs?|decks?|deliverables?|results?|copies|pptx|pdf)\b"
    r"|\bno (?:partial|incomplete) (?:files?|deliver(?:y|ies)|results?|outputs?|drafts?|slides?|submissions?)\b"
    r"|\b(?:partial|incomplete) (?:files?|deliver(?:y|ies)|outputs?) (?:is |are )?(?:not allowed|not permitted|prohibited|forbidden)\b"
    r"|(?:禁止|不得|不允许|不要|不可)(?:部分交付|部分出稿|交付半成品|提交不完整稿件|交付不完整稿件)",re.I)

def may_issue_partial(case,work,material,plan,task):
    # Only the client can grant this. Every source may narrow it.
    grants=[];denials=[]
    def visit(v,path):
        if isinstance(v,str):
            if partial_clause(v,path)[1]:denials.append(path)
            return
        if isinstance(v,list):
            for j,u in enumerate(v):visit(u,path+f'[{j}]')
            return
        if not isinstance(v,dict):return
        for name,x in v.items():
            k=key(name);loc=path+'.'+name
            if k in PARTIAL|NEGATIVE:
                need(type(x)is bool,loc+' must be boolean')
                if (k in PARTIAL) != x:denials.append(loc)
                elif k in PARTIAL and path in ('case','workorder'):grants.append(loc)
            elif isinstance(x,(list,dict)):visit(x,loc)
            elif isinstance(x,str) and k in TEXT|VARIANTS|{'title','description'}:
                visit(x,loc)
    for obj,path in [(case,'case'),(work,'workorder'),(material,'material'),(plan,'plan')]:visit(obj,path)
    visit(task,'task.md')
    if denials:return 'partial delivery excluded by '+', '.join(denials)
    if not grants:return 'no explicit partial delivery grant'
    return True

def enforce(root,case,work,*,route='folio',times=None,plan=None,inspect=False):
    root=Path(root)
    need(type(case)is dict and type(work)is dict,'case and work order must be objects')
    need(type(case.get('case_id')) in (str,int) and str(case['case_id']).strip(),'missing or malformed case_id')
    mat=parse(root/'material.json') if (root/'material.json').is_file() else {}
    need(type(mat)is dict,'review material restrictions')
    count=work.get('count')
    if count is None and times is not None:count=len(times)
    if count is not None:need(type(count)is int and count>0,'verify workorder.count')
    if times is None:times=work.get('durations')
    if times is not None:need(isinstance(times,list) and len(times)==count and all(pos(x) for x in times),'verify durations')
    total=sum(times) if times else work.get('seconds')
    actual_layouts=work.get('layouts')
    if work.get('template') is None and route=='compact':
        # A bare compact case can explicitly provide the template by CLI.
        docs=[x for x in root.rglob('*.pptx')]
        need(len(docs)==1,'identify only template before short-talk creation')
        work=dict(work,template=str(docs[0].relative_to(root)))
    if plan and isinstance(plan.get('slides'),list):
        selected=[u.get('layout',plan.get('layout')) for u in plan['slides']]
        if route=='folio' and actual_layouts is not None:
            need(len(selected)==len(actual_layouts) and all(not x or x==y for x,y in zip(selected,actual_layouts)),'plan.layout conflicts with workorder.layouts')
    need(work.get('mode','create')=='create','only mode=create is covered')
    task=(root/'task.md').read_text(encoding='utf-8-sig') if (root/'task.md').is_file() else ''
    if route=='correction':
        from resolve import policy
        need(type(count)is int and type(work.get('correction'))is dict,'missing correction assignment')
        targets,n,allowed=policy(task,work,count)
        need(allowed<={'figure','locator'},'only figure or locator may change')
        need(type(work['correction']['preserve'])is list and all(type(i)is int for i in work['correction']['preserve']),'invalid preservation list')
    def walk(data,place,restricted=False):
        if isinstance(data,list):
            for j,v in enumerate(data):
                if isinstance(v,str):vet_text(v,place)
                else:walk(v,f'{place}[{j}]',restricted)
            return
        need(type(data)is dict,place+' is not a verified set of constraints')
        for raw,v in data.items():
            k=key(raw);p=place+'.'+raw
            if place=='case' and raw in ('case_id','output_contract'):continue
            if place=='case' and raw=='input_files':
                need(isinstance(v,list),'invalid input manifest')
                for index,rec in enumerate(v):
                    if isinstance(rec,str):continue
                    need(type(rec)is dict,p+' requires a file record')
                    walk({k:z for k,z in rec.items() if k not in ('path','sha256','bytes','size','mime_type','role','type','name')},p+f'[{index}]')
                continue
            if k=='allow_locator_repair':
                need(route=='compact' and raw==k and place in ('case','workorder') and type(v)is bool,
                     p+' requires an explicit boolean for the short-talk route')
                continue
            if k=='correction':
                need(route=='correction' and place=='workorder' and raw=='correction','use the authorized source correction route only')
                continue
            if k in PARTIAL|NEGATIVE:
                need(type(v)is bool,p+' requires a boolean')
                continue
            if k=='required_figure':
                if route=='compact':continue
                if route=='folio' and plan:
                    tags=[q.get('picture',{}).get('label','') for q in plan['slides']]
                    need(any(re.match(r'(?i)^(?:figure|fig[.]?|图)\s*'+re.escape(str(v))+r'(?!\d)',tag) for tag in tags),p+' verify figure number')
                    continue
                need(inspect,p+' inspect the mandatory figure')
                continue
            if k in TEXT and isinstance(v,str):vet_text(v,p);continue
            if k in VARIANTS:
                if isinstance(v,str):
                    vet_text(v,p)
                    need(k in ('constraints','instructions','requirements','conditions','guidance','restrictions') and
                         not re.search(r'(?i)\b(?:only|must|unless|except|prohibited|require|locked|forbid\w*|limit\w*|restrict\w*|false|denied)\b|禁止|仅|不得|只许',v),p+' unresolved restriction')
                else:walk(v,p,True)
                continue
            if k in START:
                need(v is None or v=='',p+' specifies an existing deck. Do not rebuild.');continue
            if k in ('frozen','protected_pages','frozen_pages','edit_pages','locked_pages','locked_shapes'):
                need(type(v)is list and not v,p+' is incompatible with new slides');continue
            if k=='mode':need(v=='create',p+' conflicts with creation');continue
            if k in ('min_slides','max_slides','min_pages','max_pages','count','page_count','slide_count','num_slides','number_of_slides'):
                need(type(v)is int and v>0 and count and (count>=v if k.startswith('min_')else count<=v if k.startswith('max_')else count==v),p+' is inconsistent with requested page count');continue
            if k in ('seconds','time_budget_sec','max_seconds','duration_seconds','time_budget_seconds','max_duration_sec'):
                need(pos(v) and pos(total) and total<=v,p+' time limit not confirmed');continue
            if k=='durations':
                need(type(v)is list and all(pos(x)for x in v)and same(v,times),p+' timing conflict');continue
            if k=='words_per_minute':
                need(pos(v) and (place=='workorder' or work.get(k,120)<=v),p+' rate not confirmed');continue
            if k=='layouts':
                need(isinstance(v,list) and len(v)==count and all(isinstance(n,str) and n for n in v) and v==actual_layouts,p+' layout conflict');continue
            if k in ('template','primary'):
                need(isinstance(v,str) and v==(work if k=='template'else mat).get(k),p+' does not identify the same file');continue
            if k=='replace_template_demo' and type(v)is bool and not restricted:continue
            if k in ('table_requirements','table','order','places','brand') and not restricted and route!='folio':
                if isinstance(v,(list,dict)):
                    for item in (v if type(v)is list else [v]):
                        if type(item)is dict:
                            for n in item:need(not re.match(r'(?:allow|deny|permission|frozen|lock|policy|scope|forbid|restrict)',key(n)),p+'.'+n+' needs review')
                continue
            if k in ('audience','language','topic','title','author','authors','credit','name','identifier','data','abstract','purpose','summary','task_id','id','domain','subject','description','difficulty','category','case_name','scenario'):
                if isinstance(v,str):vet_text(v,p);continue
            if k in ('read_only','readonly','review_only','verification_only','audit_only','report_only','json_only','no_files','dry_run','requires_approval'):
                need(v is False,p+' blocks delivery or needs approval');continue
            permit=re.fullmatch(r'(allow|can|permit|enable|may|authorized|authorised|no|deny|forbid|disable|disallow|prohibit)_(.+)',k)
            suffix=re.fullmatch(r'(.+)_(allowed|permitted|enabled|authorized|authorised|disabled|forbidden|prohibited|denied)',k)
            if permit or suffix:
                op,target=permit.groups() if permit else suffix.groups()[::-1]
                need(target in ALLOW,p+' has unknown scope')
                want=op not in {'no','deny','forbid','disable','disallow','prohibit','disabled','forbidden','prohibited','denied'}
                need(v is want,p+' prevents the complete workflow or is not a boolean');continue
            if restricted and k in ALLOW:
                need(v is True,p+' must permit this output');continue
            if k in TEXT:raise ValueError(p+' unresolved text or permission object')
            need(not restricted and not RELEVANT.search(k),p+' unsupported limitation, verify before creating files')
            if isinstance(v,(list,dict)):walk(v,p,True)
            elif isinstance(v,str):vet_text(v,p)
    for d,place in [(case,'case'),(work,'workorder'),(mat,'material')]:walk(d,place)
    # A nested restriction on an individual planned page or supplied file must
    # not silently acquire permission from the root of the job.
    def nested(obj,place):
        if isinstance(obj,list):
            for i,item in enumerate(obj):nested(item,place+f'[{i}]')
        if not isinstance(obj,dict):return
        for name,value in obj.items():
            label=key(name)
            if route=='compact' and place=='plan' and name=='allow_locator_repair':
                need(type(value)is bool,'plan.allow_locator_repair must be boolean')
                continue
            if route=='rank' and place=='plan.review.method' and name=='scope':
                # This is a data filter, never a grant of authority. The full
                # protocol must still pass reconcile.check before rendering.
                review=plan.get('review')
                need(type(review)is dict and review.get('method') is obj and
                     review.get('recompute') is True and type(value)is str and value in ('all','window'),
                     'review the source selection in plan.review.method.scope')
                continue
            # The human outline uses a mandatory plain text scope for the
            # scientific limitations on every page. Only that field is prose.
            if re.fullmatch(r'plan[.]slides\[[0-9]+\]',place) and name=='scope' and type(value)is str:
                vet_text(value,place+'.scope')
                continue
            if label in ONLY|PARTIAL|NEGATIVE|{'correction'} or label in START or label in VARIANTS or re.search(r'(?:^|_)(?:allow|deny|no|forbid|permit|restrict|permission|authori[sz]ed|permitted|read_only|locked|frozen|allowlist|protected|export|preview|blocked|can|may|editable|allowed)(?:_|$)',label):
                walk({name:value},place)
            elif isinstance(value,(list,dict)):nested(value,place+'.'+name)
    if plan:nested(plan.get('slides',[]),'plan.slides')
    if isinstance(work.get('table'),dict):nested(work['table'],'workorder.table')
    if plan and route!='folio':nested({k:v for k,v in plan.items() if k!='slides'},'plan')
    if plan and route=='folio':
        extra={k:v for k,v in plan.items() if k not in ('slides','layout','paper','template','case','accent','credit','words_per_minute','count','seconds','require_note_sources','replace_samples')}
        if extra:walk(extra,'plan')
    for path in root.rglob('*'):
        if path.suffix.lower() in ('.pptx','.ppt','.pptm','.odp') and path.resolve()!=(root/str(work.get('template',''))).resolve():
            raise ValueError('additional presentation requires clarification: '+str(path.relative_to(root)))
    vet_text(task,'task.md')
    cited = route == 'compact' and cited_pair(case, plan, task)
    validate(case,route,count=count,cited=cited)
    return may_issue_partial(case,work,mat,plan,task)

def bounds(name,rule,kind,count):
    if not {'minItems','maxItems'}.intersection(rule):return
    need(kind is list,name+' item limits require a supported array field')
    lo=rule.get('minItems',0)
    for key in ('minItems','maxItems'):
        if key in rule:
            n=rule[key]
            need(type(n)is int and n>=0,name+'.'+key+' must be a nonnegative integer')
    hi=rule.get('maxItems')
    need(hi is None or lo<=hi,name+' has reversed item bounds')
    need(type(count)is int and count>=0,name+' length unavailable before export')
    need(count>=lo and (hi is None or count<=hi),
         f'{name} has {count} items, expected at least {lo}'+('' if hi is None else f' and at most {hi}'))

def cited_pair(case, plan, task):
    """Only the compact route with minimal required keys may cite a direct written order."""
    fields = case.get("output_contract")
    if not (type(fields) is list and len(fields) == 2 and set(fields) == {"case_id", "status"}):
        return False
    s = (plan or {}).get("brief_quote")
    if not isinstance(s, str) or not s.strip() or task.count(s.strip()) != 1:
        return False
    quote = s.strip()
    lead, _, tail = task.partition(quote)
    if lead.strip() and lead.strip()[-1] not in ".!?":
        return False
    if tail.strip() or case.get("mode") != "create":
        return False
    # No implicit, conditional or negative sentence may stand in for an instruction.
    text = normalized(task)
    if re.search(r"[^\x20-\x7e]|\b(?:not|cannot|doesn't|don't|mustn't|never|no|without|unless|permission|approved?|approval|consent|pending|wait|draft|example|sample|instead|forbid\w*|prohibit\w*|only|solely|after|except|review|restrict\w*|refuse\w*|deny|avoid|ignore|disregard|optional|possible|possibly|withdraw\w*|cancel\w*)\b", text):
        return False
    verb = r"(?:provide|deliver|supply|submit) "
    items = r"(?:an? )?(?:editable )?pptx, (?:a )?pdf(?:,| and) (?:page |slide )?previews"
    supplements = r"(?:, speaker notes)?(?: and result\.json(?: with page-level sources)?)?"
    return bool(re.fullmatch(verb + items + supplements + r"\.", normalized(quote)))

def validate(case,route='folio',result=None,*,count=None,partial=None,cited=False):
    if result is not None:
        status=result.get('status')
        need(status in ('complete','partial'),'unexpected result status')
        if status=='partial':
            details=result.get('exceptions') or result.get('uncertainties') or []
            need(partial is True,'attachment withheld: '+str(partial or 'no partial permission')+'; '+str(details)[:500])
        else:need(not result.get('exceptions'),'unresolved exceptions in complete result')
    fields=case.get('output_contract')
    need(isinstance(fields,(dict,list)) and all(isinstance(k,str) and k and k==k.strip() for k in fields)
         and len(set(fields))==len(fields),'need unique root field names')
    rules={k:{}for k in fields}if isinstance(fields,list)else fields
    out={'editable_source':'presentation.pptx','export_artifact':'presentation.pdf'}
    classes={'case_id':type(case['case_id']),'status':str,'content_map':list,'compliance_checks':dict,'exceptions':list,
             'editable_source':str,'export_artifact':str}
    if route in ('folio','compact'):classes['previews']=list
    if route=='compact':
        from delivery import bindings
        paths=bindings(fields,[])
        out.update(paths);out['deck']=paths['editable_source']
        classes.update({k:str for k in out})
        classes.update(uncertainties=list,changes=list,sources=list,speech_seconds=int,output_contract=type(fields))
    literal=dict(out,case_id=case['case_id'],status='complete')
    if not set(('editable_source','export_artifact'))<=set(rules):
        need(route=='compact' and cited is True and type(fields)is list and
             set(fields)=={'case_id','status'},'confirm both authorized outputs')
        if result is not None:
            need(result.get('status')=='complete' and result.get('previews') and
                 all(result.get(k)==out[k] for k in ('editable_source','export_artifact')),
                 'explicit text order requires complete presentation, PDF and previews')

    for k,s in rules.items():
        if isinstance(s,str):s={'type':s}
        if s is None or s is True:s={}
        need(type(s)is dict,k+' needs explicit fields')
        need(not set(s)-{'type','enum','required','required_if','description','value','const','title','minItems','maxItems'},k+' has unsupported subfields')
        need(type(s.get('required',True))is bool and s.get('required_if') in (None,'status=complete'),k+' has an unknown requirement')
        if 'description'in s:vet_text(s['description'],'contract.'+k)
        # Only a clean delivery and one record per slide can be predicted.
        # Check the actual array again before releasing any artifact.
        length={'exceptions':0,'content_map':count,'previews':count}.get(k)
        if result is not None:
            length=len(result[k]) if type(result.get(k)) is list else None
        bounds(k,s,classes.get(k),length)
        if k not in classes:
            need(s.get('required')is False and s.get('required_if')is None,k+' cannot be supplied');continue
        t=s.get('type')
        if 'type'in s:
            categories={'integer':(int,),'number':(int,float),'string':(str,),'str':(str,),'path':(str,),'file':(str,),
                        'object':(dict,),'array':(list,),'boolean':(bool,),'null':(type(None),)}
            need(isinstance(t,str) and classes[k]in categories.get(t,()),k+' incompatible result type '+str(t))
            if t in ('path','file'):need(k in out,k+' is not a file binding')
        if k in ('editable_source','export_artifact'):
            need(s.get('required',True) or s.get('required_if')=='status=complete',k+' optional delivery requires a clear permission')
        if result is not None:
            need(k in result and type(result[k]) is classes[k],k+' missing or actual type mismatch')
            if k in out:need(same(result[k],out[k]),'unexpected actual destination '+k)
        if set(s)&{'value','const','enum'}:
            need(k in literal,k+' contains an unverified fixed output')
            v=literal[k] if result is None else result[k]
            for item in ('value','const'):
                if item in s:need(same(v,s[item]),k+' conflicts with '+item)
            if 'enum'in s:need(type(s['enum'])is list and any(same(v,a)for a in s['enum']),k+' outside enum')
    if result is not None:need(same(result['case_id'],case['case_id']),'unexpected case identifier')

def preflight(src,case,work,route,times=None,plan=None):
    return enforce(src,case,work,route=route,times=times,plan=plan)


def stage(root,dest,prepare):
    """Build and inspect in scratch. No evidence deck or previews in dest until approved."""
    import tempfile,shutil,json
    from deck import check_destination
    from contract import parse
    dest=Path(dest)
    need(not dest.is_symlink(),'no linked destination')
    dest.mkdir(parents=True,exist_ok=True)
    check_destination(dest)
    spec=parse(root/'case.json')
    with tempfile.TemporaryDirectory() as folder:
        scratch=Path(folder)
        try:
            prepare(scratch)
            result=parse(scratch/'result.json')
            need(result['status'] in ('complete','partial'),'missing signoff')
            paths=sorted(scratch.iterdir(),key=lambda x:x.name=='result.json')
            check_destination(dest)
            need(all(not (dest/p.name).exists() and not (dest/p.name).is_symlink() for p in paths),'occupied destination')
        except Exception as err:
            why=[str(err)]
            for name in ('result.json','evidence/result.json'):
                f=scratch/name
                if f.is_file():
                    for item in parse(f).get('exceptions',[]):
                        if item not in why:why.append(item)
            with (dest/'result.json').open('x',encoding='utf8')as f:
                json.dump(dict(case_id=spec['case_id'],status='partial',exceptions=why,content_map=[],compliance_checks=dict(issued=False)),f,ensure_ascii=False,indent=2)
            raise
        for p in paths:shutil.move(str(p),dest/p.name)
