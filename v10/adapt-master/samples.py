"""Resolve a whole-template replacement without touching the template on disk."""
import re


def grant(task, order):
    from evidence import whole_order
    if not isinstance(task, str) or task.strip()!=str(order.get('instruction','')).strip():
        return None
    if 'replace_samples' in order or 'replace_template_demo' in order:
        return None
    if 'audience' in order and not isinstance(order['audience'],str):return None
    if 'audience' in order and not re.fullmatch(r"[\w -]{1,90}",order['audience']):
        return None
    if not whole_order({k:v for k,v in order.items() if k!='audience'}):
        return None
    # Only whole affirmative sentences, mirrored verbatim in the work order.
    forms = re.compile(
        r'(?:目标)?模板(?:仅有|只有|仅包含)(?:示意|示例|样例)页[，,](?:必须|须|请)(?:全部)?替换[。！]|'
        r'(?:The )?(?:target )?template (?:contains|has) only (?:demo|sample|example) slides[.,] '
        r'(?:please )?replace (?:all of them|them all|all sample slides)\.', re.I)
    candidates=[m for m in forms.finditer(task)
                if not task[:m.start()].strip() or task[:m.start()].rstrip()[-1] in '。.!！']
    if len(candidates)!=1:
        return None
    hit=candidates[0]
    rest=task[:hit.start()]+' '+task[hit.end():]+' '+str(order.get('audience',''))
    if re.search(r'样张|示范|特例|第\s*[一二三四五六七八九十百\d]+\s*页|上文|相反|尚未|无效|未授权|例外(?![与和及]不确定性)|取消|冻结|锁定|保护|样页|示例|示意|样例|模板页|保留样|保留原版|保留第|保留所有|保留全部|保留首|保留末|不动|不可删|原样|封面|首页|尾页|例外页|替换|保留模板|删除|除外|除非|上述|上句|作废|撤销|'
                 r'不适用|忽略|条件|以下为|不得删|不得移|不要删|(?:第|原)一页|仅限|'
                 r'\b(?:demo|sample|example|template|except\w*|unless|ignore|override|replace\w*|'
                 r'not|never|only|first|last|protected|retain|cancel|keep|delete|discard|remove|exclude\w*|cancel|condition\w*|cover|intro)\b',rest,re.I):
        return None
    return hit[0]
