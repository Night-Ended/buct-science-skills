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
