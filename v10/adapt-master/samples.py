"""Require fresh evidence of a reviewed, whole-template instruction."""
import re
from contract import digest, parse


def inventory(theme):
    return [dict(page=i, text=[s.text for s in page.shapes if s.has_text_frame and s.text.strip()])
            for i,page in enumerate(theme.slides,1)]


def assess(task, order, proof=None):
    # Never infer authority from an example or an isolated sentence in the task.
    if not proof or type(proof) is not dict or proof.get('reviewed_all_as_samples') is not True:
        return None
    if any(k in order for k in ('replace_samples','replace_template_demo')):
        return None
    if not task.strip() or task.strip()!=str(order.get('instruction','')).strip():
        return None
    from evidence import whole_order
    if not whole_order({k:v for k,v in order.items() if k!='audience'}):
        return None
    action=proof.get('quote')
    if not isinstance(action,str) or not action or task.count(action)!=1:
        return None
    pattern=(r'(?:目标)?模板(?:仅有|只有|仅包含)(?:示意|示例|样例)页[，,](?:必须|须|请)(?:全部)?替换|'
             r'(?:请|必须|须)?(?:全部)?替换(?:目标)?模板(?:中|内|的)?(?:全部|所有)?(?:示意|示例|样例)页|'
             r'(?:The )?(?:target )?template (?:contains|has) only (?:demo|sample|example) slides[.,] '
             r'(?:please )?replace (?:all of them|them all|all sample slides)|'
             r'(?:Please )?replace all (?:template )?(?:demo|sample|example) slides')
    if not re.fullmatch(pattern,action,re.I):
        return None
    left,right=task.split(action)
    if left.strip() and left.rstrip()[-1] not in '.!。！':
        return None
    if right.strip() and right.lstrip()[0] not in '.,!。！，':
        return None
    rest=left+' '+right+' '+str(order.get('audience',''))
    # A veto can only disqualify a review. Absence of these words cannot grant permission.
    if re.search(r'样页|示意|示例|首页|尾页|末页|封面|封底|保留模板|不要替换|保护|撤销|取消|冻结|'
                 r'不得删|不得移|不得改|禁止替换|忽略|作废|第\s*[\d一二三四五六七八九十]+\s*页|'
                 r'\b(?:except\w*|unless|ignore|preserve|override|replace\w*|not|never|protected|'
                 r'retain|cancel|keep|revoke\w*|exclude\w*|condition\w*)\b',rest,re.I):
        return None
    return action


def confirm(path, order, theme, template, instruction):
    record=parse(path)
    text=instruction.read_text(encoding='utf-8-sig')
    if not assess(text,order,record):
        raise ValueError('no valid review of all template pages')
    expected=inventory(theme)
    if (record.get('task_sha256')!=digest(instruction) or record.get('template_sha256')!=digest(template)
            or not expected or any(not p['text'] for p in expected) or record.get('pages')!=expected):
        raise ValueError('wrong template, review, or task digest')
    return record
