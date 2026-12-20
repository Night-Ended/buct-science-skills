"""Guard bounded, single-point edits. Ambiguous orders need review by the caller."""
import re
from bindings import need

# Treat the editable object, the backing cell and the native label separately.
ROLES = {
    'heading':r'\b(?:heading|title)\b|标题|题头',
    'plot':r'\b(?:chart|graph|plot|point|bar)\b|图表|数据点|图中|原生图|该点|图上|图的|原图|图里',
    'sheet':r'\b(?:cell|worksheet|workbook|spreadsheet|embedded data)\b|工作簿|工作表|单元格|嵌入表|内嵌表|底表',
    'legend value':r'\blabels?\b|标签|柱顶',
    'grid':r'\btable\b|表格|数据表|原生表|表中|表内',
    'caption':r'\b(?:caption|figure legend)\b|图注|图说|图题|题注',
    'notes':r'\b(?:notes?|script|narration)\b|讲稿|备注|讲解词|演讲稿',
}
ACTION = r'\b(?:amend|apply|adjust|change|correct|edit|link|propagate|reflect|replace|revise|synchroni[sz]e|sync|update|write|carry|align|fix|set|modify|refresh)\b|修订|更正|改动|改为|修改|只改|仅改|更新|校订|校正|修正|联动|同步|写入|替换|调整|改写|变更|纠正'
NEGATIVE = r"\b(?:not|never|no|do[n’']t|mustn['’]t|without|avoid|forbid\w*|except|exclude\w*|protect\w*|preserve|unchanged|unmodified|locked|forbidden|untouched|leave|skip|omit|disallow\w*|off.limits|restricted|read.only)\b|禁止|不许|不准|请勿|不得|不予|不能|不可|不要|不含|不再|不动|不改|勿改|勿动|只读|除外|锁定|冻结|不变|保留|未授权|待授权|无权|无授权|不能动|维持原样"


def require_roles(task):
    normalized=re.sub(r'\bFig\.', 'Fig', task,flags=re.I)
    lines=re.split(r'[\r\n]+',normalized)
    granted=set()
    for line in lines:
        active=False
        for part in re.split(r'[。；;]|[.](?=\s+|$)',line):
            if not part.strip():
                continue
            # A prohibition on redrawing a chart is compatible with
            # updating its linked value. Do not waive other prohibitions.
            part=re.sub(r'(?:请勿|不得|不要|禁止)(?:覆盖原件或)?(?:重新绘制|重绘|重画)(?:原生)?图表(?=$|[，、])','',part)
            part=re.sub(r'\bdo not (?:redraw|rebuild) (?:the )?(?:native )?chart(?=$|,)', '',part,flags=re.I)
            names={role for role,pattern in ROLES.items() if re.search(pattern,part,re.I)}
            if re.search(NEGATIVE,part,re.I):
                need(not names,'review protected or qualified object: '+','.join(sorted(names)))
                active=False
                continue
            if re.search(r'\b(?:keep|retain)\b',part,re.I) and names:
                need(False,'object preservation instruction needs review')
            if re.search(ACTION,part,re.I):
                active=True
            if active:
                granted.update(names)
    missing=set(ROLES)-granted
    need(not missing,'missing affirmative object permission: '+', '.join(sorted(missing)))


def locate_page(text,name):
    refs=re.findall(re.escape(name)+r'\s*(?:[,，:：(（]?\s*)(?:(?:on\s+)?p(?:age)?[.]?\s*|第\s*)([1-9]\d*)',text,re.I)
    refs+=re.findall(r'(?:\bpage\s*|第\s*)([1-9]\d*)\s*(?:页|of|in)\s*(?:the\s+)?'+re.escape(name),text,re.I)
    need(len(set(refs))==1,'identify physical register page')
    return int(refs[0])


def page_scope(text, page):
    """Veto conflicting negative instructions before considering positive clauses."""
    flag = r"\b(?:do not|not|no|never|don't|cannot|can't|mustn't|mayn't|without|except|deny|forbid\w*|prohibit\w*|disallow\w*|unable|refuse\w*|refrain|avoid|unchanged|untouched|intact|unmodified|as.is|read.only|locked|frozen|immutable|protected|uneditable|unavailable|restricted|cancel\w*|revoke\w*|unapproved|exclude\w*)\b|禁止|不能|不准|不得|不再|不许|不可|不应|请勿|不要|不改|勿动|不动|勿改|原样|锁定|保护|不变|冻结|未经允许|未获授权|只读"
    whole = r'\b(?:slides?|pages?|presentation|deck|file|document|anywhere|anything|nothing|changes?|modifications?|edits?|revisions?|editing|corrections?|updates?|authorization|permission)\b|本页|该页|整页|页面|[一二三四五六七八九十\d]+\s*页|所有页|全稿|整稿|文稿|演示稿|修改|改动|编辑|更改|更正|修订|授权'
    for clause in re.split(r'[\r\n。？！；;]|[.](?=\s|$)',text.replace('’',"'")):
        low=clause.strip().lower()
        if not low:
            continue
        # Existing authorizations never cancel a later page or deck lock.
        target=re.search(r'\b(?:slide|page)\s*#?\s*'+str(page)+r'\b|第?\s*'+str(page)+r'\s*页',low)
        if re.fullmatch(r'(?:do not|never) (?:change|edit|alter) (?:the )?(?:axis|axes|scales?|template|original files?)',low):
            continue
        neg=re.search(flag,low)
        if target and (neg or re.search(r'\b(?:keep|preserve|retain|lock|protect|freeze|skip|leave)\b|保留|维持|跳过',low)):
            raise ValueError('review explicit restriction on target page')
        if re.search(r'\b(?:lock|freeze|protect|preserve|skip|leave)\s+(?:the |all |every |this |current )?(?:slides?|pages?|deck|presentation)\b|(?:保留|锁定|冻结|跳过)(?:整稿|所有页|本页|该页|目标页)',low):
            raise ValueError('review general page restriction')
        if not neg:
            continue
        # Only omit well-scoped protections of OTHER objects from this veto.
        if re.search(r'\b(?:other|non.target|remaining)\s+(?:slides?|pages?|values?|readings?|objects?)\b|(?:其他|其它|其余|非目标)(?:页|数|对|文|值)',low):
            if not re.search(r'\b(?:but|except|also|or this|and this|any edits?|all changes?)\b|但|包括本页|所有修改',low):
                continue
        if re.search(whole,low) or re.search(r'\b(?:do not|never|cannot|must not|no)\s+(?:make|modify|touch|alter|correct|revise|apply|edit|update|amend|proceed)\b', low):
            raise ValueError('review negative scope before changing the deck: '+low[:120])
