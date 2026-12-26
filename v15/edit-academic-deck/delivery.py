"""Interpret a narrowly scoped local file request, independently of the data."""
import re
from hashlib import sha256
from pathlib import Path

FILES={'editable_source':'presentation.pptx','export_artifact':'presentation.pdf'}
def need(ok,why):
    if not ok: raise ValueError(why)

def check_manifest(src,case):
    tracked=set()
    for entry in case.get('input_files',[]):
        name=entry['path'];f=(src/name).resolve()
        need(f.is_relative_to(src) and f.is_file() and f not in tracked,'Ambiguous file '+name)
        tracked.add(f)
        need(entry.get('bytes',f.stat().st_size)==f.stat().st_size,'Input size changed: '+name)
        if 'sha256'in entry:
            need(sha256(f.read_bytes()).hexdigest()==entry['sha256'],'Input digest mismatch: '+name)
    need(not any(p.is_symlink() for p in src.rglob('*')),'Symlink in material')
    need(not Path('/app/output').is_symlink() and not list(Path('/app/output').iterdir()),
         'Use an empty output directory')

def documents(contract):
    for field,path in FILES.items():
        f=contract.get(field)
        need(isinstance(f,dict) and f.get('type')=='path' and f.get('value')==path and
             f.get('required') is False and f.get('required_if')=='status=complete',
             'Verify completion contract for '+field)

def review_limits(text):
    # An imperative is never extracted from a quote, condition, example or
    # description. Independent withdrawal beats an earlier instruction.
    if re.search(r'\b(?:withdrawn?|revoked?|cancelled|canceled|pending|withheld|'
                 r'prohibited|not (?:yet )?(?:approved|authori[sz]ed|permitted|allowed)|'
                 r'audit only|for (?:review|reference|verification) only|not for release|'
                 r'only (?:verify|audit|inspect)|subject to (?:approval|clearance)|'
                 r'(?:after|before|until|awaiting|requires?) (?:\w+ ){0,3}(?:approval|consent|sign.off|clearance))\b|'
                 r'暂缓|撤销|撤回|未获批|未签发|仅供参考|只核验|待.{0,6}(?:签|批准|许可)|不予放行',text,re.I):
        raise ValueError('交付待核，存在保留、撤回或未满足的批准条件')
    if re.search(r'(?:\b(?:if|unless|provided that)\b|若|如果|除非)[^。!;\n]{0,90}'
                 r'(?:signs? off|approv|authori[sz]|许可|批准|签字|签发)',text,re.I):
        raise ValueError('交付有未核实的外部条件')

def directives(text,paths,mandatory=False):
    """Return direct requests, requiring both file names on one bounded clause."""
    clauses=re.split(r'[。！!\n]|(?<=\.)\s+',text.strip())
    chosen=[]
    for raw in clauses:
        s=' '.join(raw.strip().rstrip('.').split()).casefold()
        if not s: continue
        pair=[re.escape(p.casefold()) for p in paths]
        for seq in (pair,pair[::-1]):
            obj=r'\s*(?:,?\s+and\s+|和|与|及|、|[+&])\s*(?:(?:real|editable|final|the|actual) )?'.join(seq)
            en=(r'(?:please )?(?:return|deliver|supply|provide|issue|submit|save|output) '
                r'(?:(?:the|both|local|edited|editable|corrected|revised|final|updated|files) )*'+
                obj+r'(?: in /app/output/?)?(?: (?:only )?after (?:the )?(?:checks|verification|validation))?')
            zh=(r'(?:请)?(?:在本地|本地)?(?:交付|交|提供|给出|返回|提交|输出)'
                r'(?:经核验的|本地|更新后|校正后|修改后|修订后|完成后|最终|可编辑|的)*\s*'+obj)
            # "Use A and B" alone may describe format. For mandatory files
            # require separate, explicit local proof permission as well.
            if (re.fullmatch(en,s) or re.fullmatch(zh,s) or
                (mandatory and re.fullmatch(r'use '+obj,s) and
                 re.search(r'\bpermits (?:one|a) pdf of the (?:edited|revised|corrected) (?:candidate|deck|copy)\b',text,re.I))):
                chosen.append(raw.strip());break
    need(len(chosen)==1,'需要唯一明确的交件指令，文件名、格式清单、模板或数据签发均不构成交付授权')
    return chosen[0]

def release(task,order,paths,mandatory=False):
    instruction=order.get('instruction','')
    need(isinstance(instruction,str) and instruction.strip(),'缺编辑委托')
    # A full, terminated instruction may be followed by additional audit and
    # delivery clauses. These must still pass every lock, condition and ban.
    if task.strip()!=instruction.strip():
        first=instruction.strip()
        tail=task.strip()[len(first):]
        need(order.get('mode')=='edit' and task.strip().startswith(first)
             and first.endswith(('.','。','!','！')) and tail[:1].isspace(),
             '任务正文与编辑委托不一致，核准交付范围后再操作')
        proof=directives(tail,paths,mandatory)
        need(not re.search(r"(?i)\b(?:if|when|once|before|after|provided|until|unless)\b[^.\n]{0,80}"
                           r"\b(?:permission|authori[sz]ation|approv\w*|reviewed|sign(?:ed|ature)|confirm\w*)\b",tail),
             '交付补充条款存在未确认条件')
        need(not re.search(r"(?i)\b(?:do not|never|cannot|must not|may not|no)\s+"
                           r"(?:edit|alter|amend|modify|change|update|correct|touch)\b(?!\s+(?:other|unrelated|frozen))",tail),
             '后置条款限制编辑对象，需人工确认')
        for clause in re.split(r'[。！!\n]|(?<=\.)\s+',tail.strip()):
            sentence=clause.strip().rstrip('.')
            if not sentence or sentence==proof.rstrip('.'):continue
            need(re.match(r'(?i)^(?:see |use |strictly check |check |verify |report |record |require |'
                          r'if |otherwise |missing |an unrelated |retain |keep |preserve |do not |never )',sentence)
                 and not re.search(r'(?i)\b(?:instead|override|replace|ignore|except|unless|waive|defer|'
                                   r'cancel|additional changes|change slide|edit slide|exclude|reopen|skip|wait|'
                                   r'amend|substitute|unauthori[sz]ed|suspended|no longer)\b',sentence),
                 '补充条款需人工核对 '+sentence)
    review_limits(task)
    return directives(task,paths,mandatory)

def creation(task,case,order,material):
    need(not set(order)-{'count','mode','seconds','durations','order','template','brand',
         'replace_template_demo','language','audience','layouts','max_words_per_minute','instruction'},
         'Unsupported creation constraint or mixed edit')
    need(set(case)<={'case_id','output_contract','input_files'} and
         set(material)<={'primary','data','units','credit','identifier'} and
         all(material.get(k) for k in ('primary','data')), 'Confirm creation inputs and restrictions')
    need(order.get('language')=='English' and type(order.get('count')) is int and order['count']>=4,
         'This route requires an English structured report of at least four pages')
    documents(case['output_contract'])
    direct=release(task,order,list(FILES.values()))
    need(re.search(r'(?im)(?:^|[.!]\s+)(?:please )?(?:prepare|make|build|create|generate|produce|design)\b',task),
         'Need a direct creation request')
    need(not re.search(r"\b(?:no|without|never|cannot|only return|(?:do|must|may|shall) not|don't)\s+"
           r"(?:(?:any|a|the|local|temporary|separate|additional|extra|also|create|make|produce|issue|attach|return|provide|generate|"
           r"deliver|export|save|submit|render|write|use|convert|copy|send|output)\s+){0,5}"
           r"(?:pptx|pdf|copies|copy|files?|decks?|slides?|outputs?|drafts?|previews?|presentations?|artifacts?|exports?|"
           r"presentation[.]\w+|reports?|result[.]json|json)\b|"
           r"(?:不得|勿|禁止|不准|不能|请勿|无需|不要|仅限|仅交|只交|不许|不允许)",task,re.I),
         'Confirm permission for editable source, working copies, PDF and page proofs')
    need(re.search(r'\b(?:drafts?|copies)\b',task,re.I) and
         re.search(r'\bpreviews?\b',task,re.I) and re.search(r'\b(?:allowed|permitted|authorized)\b',task,re.I),
         'Verify local draft and preview permissions')
    return direct
