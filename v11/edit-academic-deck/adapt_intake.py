"""Parse only explicitly supported instructions. Report unconsumed clauses."""
import re
from bindings import need

def require_task(text):
    # Roles may be separate sentences, or supplied as comma-separated clauses.
    # Do not use substring hits as evidence of permission.
    tokens=[re.sub(r'\s+','',p)for p in re.split(r'[。，,；;\n]',text)if p.strip()]
    flags=set()
    def add(role):
        need(role not in flags,'repeated directive: '+role)
        flags.add(role)
    order=r'(?:依|按|保持|保留)(?:原|原稿)?(?:页序|顺序)(?:逐页)?'
    scope={
        'order':order,
        'target':r'(?:使用|套用|换用|采用)(?:指定的?|所附的?)?(?:目标)?模板',
        'demo':r'按工单授权处理样页',
        'terms':r'(?:(?:正文[与和]指标|指标[与和]正文)?(?:采用|使用)(?:所附的?|提供的)?审定译文|以审定译文为准)',
        'notes':r'(?:逐页)?重写(?:全部|所有|每页的?)?(?:备注|讲稿)',
        'sources':r'(?:以|数据与)?(?:报告[与和]原始记录|原始记录[与和]报告)核对|核对(?:报告[与和]原始记录|原始记录[与和]报告)',
        'round':r'均值四舍五入(?:到|至|保留)(?:两位小数|小数点后两位)',
        'hold':r'(?:遇到|出现|如有)(?:冲突|矛盾)(?:则)?(?:暂停|停止|停稿)'}
    groups=[
        ('保留',{'组名':'group','单位':'unit','表号':'table','(?:可编辑|原生)柱(?:状)?图':'chart','(?:原生|可编辑)?表格':'grid'}),
        ('逐页(?:列出|给(?:出(?!处))?|标明)',{'出处|来源':'source','时长':'time','限制':'limit','变更':'changes'}),
        ('交付',{'PPTX':'deck','PDF':'pdf','预览':'proof','结果记录':'report'})]
    for raw in tokens:
        t=raw.removeprefix('请')
        m=re.fullmatch(r'(?:将|把)(?:原稿|起始稿)('+order+r')?(?:改编|改写|改)(?:成|为)中文组会(?:报告|汇报)',t)
        if m:
            add('adapt')
            if m[1]:add('order')
            continue
        hit=[k for k,v in scope.items()if re.fullmatch(v,t)]
        if hit:
            add(hit[0]);continue
        for prefix,fields in groups:
            lead=re.match(prefix,t)
            if not lead:continue
            for token in re.split('[和及与、]',t[lead.end():]):
                match=[k for pattern,k in fields.items() if re.fullmatch(pattern,token)]
                need(len(match)==1,'verify list item: '+token[:80])
                add(match[0])
            break
        else:
            need(False,'unresolved instruction: '+t[:100])
    required=set(scope)|{'adapt'}|{v for _,d in groups for v in d.values()}
    need(flags==required,'missing explicit requirements: '+str(sorted(required-flags)))
    return sorted(flags)
